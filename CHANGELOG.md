# Changelog

Versions of the Atlas tectonics package, newest first. Versions with a published tag link to it. Tags dev0 to dev41 mark the first commit that carried that version. Passing tests,
review and scientific acceptance are separate outcomes. No entry claims acceptance.

## 0.1.0.dev888 - 2027-01-02

### Changes

One supervisor runs the guarded fresh reader and publishes its verdict and adoption. New runs no longer use split launches, manual review or reader tree profiling. Full proofs and stack sampling remain available.

Fresh readers run sequentially. The chain stops before reading a failed producer and on reader or publication failure, including when recording failed steps. Reader-only package changes and new overlap requests are retired.

## 0.1.0.dev887 - 2027-01-02

### Bugfixes

- Report the original SQLite error when a compact restart write fills the disk and SQLite rolls back the transaction. (#138)

## 0.1.0.dev886 - 2027-01-02

### Bugfixes

- Use one native numerical thread for the collar field solve with or without helpers so that helper availability does not change the reduction order. The helper process and thread budgets are unchanged. (#138)

## 0.1.0.dev885 - 2027-01-02

### Interval restart

- The optional `commit_interval` route supports full reader proofs and stack sampling on sequential runs. It stays off by default. Overlap, failed-step recording, reader-files-only changes and tree profiling retain separate launches.
- New verdicts record which reader ran. A full-proof restart requires a saved full-proof command for reuse or a full verdict for interrupted publication. (#138)

## 0.1.0.dev884 - 2027-01-02

### Source distribution and developer tools

- Source archives and portable desktop builds omit qualification tools. Use the direct scripts in a Git clone in place of the four retired `atlas.py check` targets `verify`, `tests`, `candidate` and `before-commit`. The public dispatcher keeps environment, path and lint checks.
- The static precursor example reports the sampling plan ID in result schema v2. It no longer inventories the source tree or reports a source digest. Saved sample data are unchanged.
- Public development tests and scientific fixtures share the same Windows link helper.

## 0.1.0.dev883 - 2027-01-02

### Bugfixes

- The profiling test's receipt writer now accepts the `durable` keyword so the test can compare debug and release results.

## 0.1.0.dev882 - 2027-01-02

### Interval restart

- The optional `commit_interval` setting keeps a guarded records reader and publishes its verdict and adoption after successful exit. It defaults to false. The journal retains four steps per interval and records synthetic finalisation and adoption separately. Full proofs still require an independent reader.
- Durable interval records now use a flushed temporary file and a durable rename on both routes.

## 0.1.0.dev881 - 2027-01-02

### Optimisations

- Use atlas-shared 0.1.64 to skip repeated SHA-256 checks of compressed checkpoint groups during scans. Reads still verify the stored digest by default. (#138)

## 0.1.0.dev880 - 2027-01-02

### Optimisations

- The chain driver skips the CPU sample before launching a step or overlapping pair. Existing configurations can keep `cores_sample_seconds`. New journal entries omit `free_cores_at_launch`. Memory gates and worker selection rules are unchanged. (#138)

## 0.1.0.dev879 - 2027-01-02

### Heat restart

- Issued direct heat calls can save exact LOW data and the final signed high-order transfers before conservative finishing. A restart can skip both solves. Readers trust the producer within each known heat format.

## 0.1.0.dev878 - 2027-01-02

### Optimisations

- Share interval launch and pressure selection, reuse published root and head records, and skip capture preparation when diagnostics are off. (#138)

## 0.1.0.dev877 - 2027-01-02

### Optimisations

- Share pressure and driving preparation across initial and later intervals. Resolve the current plate boundary and angular basis once per setup. (#138)

## 0.1.0.dev876 - 2027-01-02

### Optimisations

- Size routing diagnostics directly from compact v2 partition tables. Keep streaming for tight budgets and long escaped tokens. (#138)

## 0.1.0.dev875 - 2027-01-02

### Moving contact heat

- Separate heat from ridges sharing a plate and assign opposite meridians on one plate pair to their own contacts. (#138)
- Group faces and transfers when the working budget allows. Preserve direct calculation when room is tight. (#138)

## 0.1.0.dev874 - 2027-01-02

### Optimisations

- Restore saved differential intervals without hashing the trajectory and its prefix again or repeating endpoint comparisons. (#138)
- Remove the unused inverse rotation option from the internal forward pose calculation. (#138)

## 0.1.0.dev873 - 2027-01-02

### Tectonics

- Assign each new crustal volume to its supplying ridge on plates with several ridges. Refuse unresolved sweeps and recompute affected saved partition rows. (#138)

## 0.1.0.dev872 - 2027-01-02

### Documentation

- Explain when Atlas calculates regional forces and what an accepted interval establishes about its endpoint.
- Describe how separate spreading ridges draw on their own material stocks.
- Clarify how moving contacts retain heat history and how far the basal error calculation extends.
- Show when moving geometry rules out transfer throughout an interval.
- Distinguish routine reads from full checks of saved results.
- Explain what a restart preview can establish and which unfinished calculations an upgrade can invalidate.

## 0.1.0.dev871 - 2027-01-02

### Tectonics

- Prove zero swept volume for more moving faces when the cutting plane or its two rays rotate about a common axis. Upgrading during an interval repeats enclosure and solution work even for one ridge. Matching endpoint volume saves remain reusable. (#138)

## 0.1.0.dev870 - 2027-01-02

### Optimisations

- Reuse sealed interval handles and prepared checkpoint identities without testing for later edits. Keep cancellation, writer lifetime, exclusive access and unfinished-write checks. (#138)
- Reuse the published workflow head and its transaction token without reading back the saved metadata. (#138)

### Bugfixes

- Read exported interval summaries with more than 64 plates, with a 512 KiB input limit. (#138)

## 0.1.0.dev869 - 2027-01-02

### Optimisations

- Atlas no longer repeats checksums and other checks on its own saved data when it reads, restores or seals an interval, and shares the reader's width-gate dispatch and mode folder naming. Results, saved state and existing saves are unchanged. (#138)

## 0.1.0.dev868 - 2027-01-02

### Optimisations

- Scratch cleanup remembers surviving end-carry files on unbroken chains and skips cleanly retired intervals in set-aside folders. After a gap it reads the preceding checkpoint once if available. It reuses ancestor journals after successful loading and retries unreadable history and locked set-aside files at the next adoption. (#138)
- Recycled set-aside folders follow their latest allocation across successive reopens. Cleanup now retires trailing scratch parked after a collision, and continuation bookings include its guards once per distinct attempt path. (#138)

## 0.1.0.dev867 - 2027-01-02

### Optimisations

- Rolling back adopted intervals after a package change now moves saved stores and attempt files without hashing them again. The driver reuses journal lookups and consumes each pending selection of trailing files once, including after interruption. Earlier interrupted rollbacks can still resume. (#138)

### Bugfixes

- Restarting an imported save now refuses to trim a hard-linked query log or cache, protecting the other copy. (#138)

## 0.1.0.dev866 - 2027-01-02

- In-place restarts on the owner's runtime or a named configuration now trust finished steps in the journal unless the configuration sets data_only. Later damage to those files can go undetected. Moved, copied and `data_only` restarts (including default journal-only imports) verify event logs, in-save history and recorded outputs at admission. Missing or damaged outputs stop the restart and identify the file that needs a good copy. A second stop keeps a finished overlap producer. Discarded tails are trimmed from legacy shared query logs. (#138)
- Final receipts and guard records request durable publication, including terminal updates to the main receipt and the guard save after sample collection. Final reader receipts remain exclusive. Atlas-shared 0.1.63 flushes compressed frame contents before publication. (#138)

## 0.1.0.dev865 - 2027-01-02

- Interval stores now signal cancellation with `CancelledError` and refuse to seal a failed writer. Fresh intervals that start from saved state omit the unused initial admission worker count, width and decision from launch records. (#138)
- Pressure calculations reuse the reservoir cells and decode fixed pressure values once per cut calculation. Regional publication, trace restoration and interval setup also do less repeated work. (#138)

## 0.1.0.dev864 - 2027-01-02

- Interval writers can reuse a sorted index beside the store to find previously saved blocks and records. They rebuild missing portions from sealed intervals and search the files directly when the index cannot fit. (#138)

## 0.1.0.dev863 - 2027-01-02

- Opening someone else's world or bundle checks that its parts belong together, declare a supported format and support law, and fit real size, resource, horizon, attempt and summary limits. Atlas no longer re-checks files it saved, and saving, inspecting or loading a bundle no longer rebuilds the world inside. (#138)

## 0.1.0.dev862 - 2027-01-02

- New World tools label saved work with the code they loaded and no longer re-read their own files while running. Results are unchanged. (#138)

## 0.1.0.dev861 - 2027-01-02

- Starting or resuming a chain no longer runs each remaining producer once as a rehearsal. A booking or option that a later interval refuses is now reported when that interval launches. Finished intervals are kept, but a run resumed after such a refusal can be marked not scientifically permissible. (#138)

## 0.1.0.dev860 - 2027-01-02

- Compact run statistics no longer open earlier files to count snapshots or sum file sizes. Removed the unused `snapshots` and `database_bytes` totals and the `snapshot_keys`, `_intervals` and `borrow_handle` helpers. (#138)
- The balance report, summary exporter and fresh readers use catalogue references for known endpoints, including older saves. The balance report uses the saved key for migrated compact roots. Producers still search for the parent when totals are missing so the next file records its dependencies. (#138)
- Plain compact workflow and cold-parent reads build one array index. Mesh and native reads release it before using their own readers. (#138)
- Opening a catalogue opens the newest file. Missing earlier files surface on first use. (#138)
- Migrated readers no longer repeat the producer’s original-file hash or recheck saved history and write tokens. Ordinary copies lose the final pair of reader hashes. Producer verification and separate copy checks remain. Readers accept older receipts listing the former checks. (#138)

## 0.1.0.dev859 - 2027-01-02

### Optimisations

- W12 now runs both graph stages over the native store on every call. It no longer uses `w12_store.py` or `graph_cache_root`. Legacy `g` and `graph-cache` folders remain untouched. Unfinished managed resumes still count entries under `run/` and check paths. (#138)
- Removed redundant snapshot checks, the formerly enforced internal caps of 128 stages and 8 MiB per encoded snapshot, duplicate graph ordering and the cache-only worker fallback. Managed jobs record sources at start or resume without a second `SOURCE_MISMATCH` scan after execution. Scientific calculations are unchanged. (#138)

## 0.1.0.dev858 - 2027-01-02

### Optimisations

- Resuming a W12 column run loads only the last saved step, and none when the run is complete. Each output is written once instead of twice, and the source workflow is saved with the first output only. Scientific results are unchanged. (#138)
- W12 trusts its own plans, steps and outputs. `PreparedColumnAssembly.verify` and `verify_product` are removed, with the checks for checkpoint gaps, W06 owner reloads, multiple frames and repeated graph registration verification, and the recalculations on loading a column state. (#138)

## 0.1.0.dev857 - 2027-01-02

### Changes

- Pressure and trace face queries share one geometry read per scope instead of re-reading it for every face, plate and boundary, and the memory it needs is booked before use. Contact, ridge, trench and port lookups go straight to the matching entry. Results and saved files are unchanged. (#138)

## 0.1.0.dev856 - 2027-01-02

### Changes

- Eligible worker batches now send a suffix covering surviving boundary poses placed since that worker's previous send (new workers also start from a session snapshot, and older rows may be included). A full worker store replaces its oldest poses on import instead of ignoring file imports while full. Per-pose results and work sums are unchanged. (#138)

## 0.1.0.dev855 - 2027-01-02

### Changes

- Non-diagnostic runs and new overlap configurations without explicit full proof now use sequential records-only reads by default. Request independent workflow proof with `--full-core` or set `full_core` to true. Review still requires full proof. Older intervals without widths reopen with proofs disabled and record `reader_core: widths`. (#138)
- Close the retained balance before sealing new joined intervals. An accounted imbalance leaves the interval unsealed and records the bytes held for the failure report in `retained_balance_failure_retained_bytes`. Ordinary readers carry the result from the runner record.

## 0.1.0.dev854 - 2027-01-02

### Changes

- Save exact exterior component masses and enthalpy, two ledger energies and the accepted volume audit in the interval runner record. The records-only reader skips exterior cells and the exchange and heat references when these inputs are present. Full readers and the offline report still recalculate independently. (#138)
- Check accounted closure once before marking the reader core. Finalisation refuses a missing core marker and no longer repeats closure. Remove the internal balance status check.

## 0.1.0.dev853 - 2027-01-01

### Fixes

- Give each ridge its own finite stocks by side and layer, even when supply names coincide. A single ridge keeps its stock IDs, physical values and save format. Profiles still support only two or three plates. (#138)
- Saved starts skip the initial finite rows, trench exports, basal appends and material quadrature copies. They keep the collar state for first-interval pressure and actuated successor workloads. Plan-only preparation defaults to `initial_finite_rows=False`.
- Build `finite_birth_stocks` from the registry append order and one funding descriptor. Carry trench boundaries into exports. Share `declared_areal_heat` with lazy weights and replace `ComponentRegistry.field_names` with `field_names`, skipping names when there are no supplies or sinks. Release birth scratch before exports and field names before basal rows and quadrature copies.
- The spatial owner reuses the exterior remainder and component registry from the funding descriptor. It reads tracer names without loading arrays or rebuilding the registry. The remaining `ComponentRegistry.from_record` round trip uses issued component IDs directly.

## 0.1.0.dev852 - 2027-01-01

### Fixes

- The far-wall heat error bound now accounts for plate velocity changes over the full continuation depth at the base edge. The local error allowance can increase. This accuracy correction carries no speed credit. Reusing the depth term and the square root of diffusivity preserves the corrected calculation exactly (0 ULP). (#138)

## 0.1.0.dev851 - 2027-01-01

### Optimisations

- The far-wall heat error bound now shares the first-order term and its homogeneous Volterra solve between the interior and rim. This reduces four solves to three per successful split pair. (#138)

## 0.1.0.dev850 - 2027-01-01

### Documentation

- The shared engineering index now links regional mechanics, workflow exports, saved states and New World tools to their implementations and describes when to use them. (#138)

## 0.1.0.dev849 - 2027-01-01

### Optimisations

- Intervals no longer repeat the regional force solve after moving material and heat. The next interval solves the carried state with its own updated driving. An interval that fails under the old loads can now adopt. The next interval tests the updated loads only if the run continues, and a terminal interval receives no endpoint force test. (#138)

## 0.1.0.dev848 - 2027-01-01

### Optimisations

- Scoring a moving contact continues from the accurate solution saved in the interval before, instead of repeating it from the contact's birth. Saved contact records gain that solution. (#138)

## 0.1.0.dev847 - 2027-01-01

### Optimisations

- Interval 1 and full readers restore the saved grid and materials. Each process restores only its starting state. Later producers and full readers open the head named by the lineage directly (#138).
- Remove cross-process copying of initial measurements, its options and repeated comparisons of saved records. An interrupted root can still resume its own measurements (#138).

### Tools

- Successor producers now check the previous run outcome once when choosing workers. The producer no longer accepts `--record-failed-prior`. Readers and finalisers keep the option for their own inputs. An earlier parent profile alone no longer blocks a later producer.
- A reader or finaliser opening an old interval 2 made with the manual producer override no longer repeats the interval 1 refusal.
- Use the chain driver and package from the same release. Eligible finished intervals with older journal commands remain reusable.

## 0.1.0.dev846 - 2027-01-01

- Reuse compiled JSON scans, owner hashes, radial material data and transport storage widths across repeated work (#138). Keep cancellation ahead of compilation and preserve migration and projection checks.
- Collar heat adoption requests eight fewer bytes per thermal row. Discarded field reads no longer reserve native and grid scratch. Radial refresh avoids a duplicate binding reservation of 65,536 bytes plus four times the record length and 512 bytes per node. Some calls may now fit under the same memory limit. Identical scientific results are expected for common admitted inputs, pending qualification.


## 0.1.0.dev845 - 2027-01-01

- Far-wall drift integrals skip stages outside the displacement window, retaining neighbours where rounding can cross a boundary. Jump integrals share forward and backward displacements at each quadrature node while keeping the summation order, cache keys and fill policy unchanged (#138).

## 0.1.0.dev844 - 2027-01-01

- Convection reports compare saved fields from the last save at or before the steady window's start through the endpoint and report the span. An earlier save can make the comparison stricter.
- Guarded prepared and fresh launches now share thread and Python settings. They set MKL to one thread and strip inherited `PYTHONPATH`, so the launched interpreter must find `atlas_shared` independently.
- Both restart readers release retained data after reader frames unwind. The prepared reader also closes its guard when a final child or resource check fails.
- Joined interval diagnostics preserve the original error and attempt remaining captures when a dump fails.
- When --config-template is named, a restart past the root producer clears its spent step limit. A root rerun still refuses that limit.
- Document concurrent advisory sample loss and which diagnostic tools need tests from a git clone.

## 0.1.0.dev843 - 2027-01-01

- In interval two, the parent can evaluate contact heat between wall worker polls once all walls are assigned and scratch memory fits. Eligible late workers start before far-wall booking. Trials that need to release field memory to grow the profile still book first and skip prefetch.
- Restore the GMP greatest common divisor used when updating exact circulation flows. Its removal in dev840 caused geometry selection to fail. (#138)

## 0.1.0.dev842 - 2027-01-01

- Saving a newly built compact thermal mesh no longer measures the record's size twice. Memory reservations and saved files are unchanged. (#138)

## 0.1.0.dev841 - 2027-01-01

- Optional stage profiles now show how time is spent building a thermal mesh, including face matching and cell joining where applicable. A restored mesh skips these stages. (#138)

## 0.1.0.dev840 - 2027-01-01

- Thermal mesh assembly now relies on exact face cancellation when joining cells, avoiding a second calculation of closure and first moments. It still checks for a strict kernel point and rejects same-side coplanar overlaps. The compact heat reader checks signed incidence, and the JSON reader still checks both identities. (#138)

## 0.1.0.dev839 - 2027-01-01

- The end thermal mesh can bound component volumes from the spherical shell once the witness point is settled. It measures volumes in the parent process and continues subdividing if the range is too wide.
- A save interrupted during this mesh build remeasures volumes saved without the new marker, while only diagnostic runs can reuse a finished mesh with its earlier ranges and identity.

## 0.1.0.dev838 - 2027-01-01

### Documentation

- Explain how Atlas chooses a regional solver and which iterate it retains.
- Show why motion uses elapsed time when calendar rounding can change the apparent duration.
- Describe heat solver warm starts, contact transport and the limits of wall comparisons.
- Clarify how component exchange, boundary inflow and plate crossings affect regional calculations.
- Explain how to read memory allowances and distinguish saved results from work reused after restart.

## 0.1.0.dev837 - 2027-01-01

- Updated links in the shared engineering index to point more precisely to definitions and callers.
- Clarified which questions remain open in the I02 depth-resolution study.

## 0.1.0.dev836 - 2027-01-01

- Removed a discarded frame copy during initial partition preparation and redundant JSON conversion during pressure worker startup.
- Desktop storage now checks directories and their ancestors for links before server use. This avoids rejecting Windows short names solely because their spelling differs from the full path.
- Corrected module and test paths, time-step documentation and the P1 water-source and refusal descriptions.

## 0.1.0.dev835 - 2027-01-01

- Prepared restarts now hash compact interval files as they copy them. Preflight and finalisation still verify every member in full.
- Boundary traces visit the requested grid faces directly. Cartesian cells reuse their identifiers, and crust interval calculations skip an unused allocation.

## 0.1.0.dev834 - 2027-01-01

- Ordinary internal record opens now read columns on demand. Damage in unused columns may surface later or go unnoticed. Proof opens, including the full fresh restart reader, still check graph structure.
- Sparse solvers that only need factor sizes now use SuperLU's native entry count without exporting triangular matrices. Supernode padding can increase reported fill and cause refusal near a memory limit. The LOW heat solver also drops the reservation for those exports, so some solves can now fit a tighter budget.
- The implicit contact solver now reserves memory as it eliminates each column of an origin cycle. It keeps the same exact rational arithmetic and accounts for the assembled diagonal after self-transfers.

## 0.1.0.dev833 - 2027-01-01

- A diagnostic interval 1 can continue after a seed miss if it finishes from scratch with the expected seal, no errors and no outstanding reservations. Production seed requirements stay unchanged.
- Transport and timestep advice now refuse flow through closed walls and open inflow without exterior data. Moving walls use relative velocity. An explicitly empty composition remains valid.
- Regional forcing now checks for interior plate discontinuities between grid faces, including when loading saved forcing. On a sphere, distinct relative rotation vectors at an interior crossing cause refusal even if their projected rates round to the same value. Older snapshots with such crossings may therefore fail to load.

## 0.1.0.dev832 - 2027-01-01

- Contact wall bounds stream corner-ring slopes by radial element on the Birth clock, including the first clock of interval 2. Three-dimensional corners compute slopes on demand, trading repeated calculations for fewer large arrays held at once.
- Later clocks release temporary rates and disposable loads before the modal solve and accumulate updates in place. The full contraction and wall memory allowances remain unchanged pending matched interval measurements.

## 0.1.0.dev831 - 2027-01-01

- HHO K2 can reuse compiled action, Schur and preconditioner kernels across processes. Cold compilation records completion without an offline self-test. Warm loads use the keyed directory. Damaged entries require manual removal for a rebuild. Windows can suppress a denied cache write and leave the next process to fall back. Disk failures allow independent in-memory compilation per group, then reference arithmetic where needed. Cancellation and resource refusals propagate.
- Explicit cache rebinding now confines Numba to the selected location. HHO restores its prior cache settings. This does not cover earlier J3 import-time decorators. Required native geometry still refuses an unavailable implementation.
- Assembled regional direct and GMRES plans release their temporary free velocity matrix after its last use. Radial mechanics reuses the strain trace and freezes the constitutive response only at convergence. A plan cache may still retain mechanical results.
- Collar layout and thermal adoption count grid cells without constructing exact boxes. Sparse decimal heat uses the existing exact operator count plus at most one diagonal per row, capped by dense support, to book the approximate solve. Factor fill allowances remain in force. Tight budgets may now admit either operation. Heat resource diagnostics and lease sizes can change.
- Removed unused decimal and limb wrappers and their module buffers. The changed geometry source invalidates the prior J3 leaf cache, so expect a one-off rebuild on first use.

## 0.1.0.dev830 - 2027-01-01

- Recover the root seed and eligible legacy query and enclosure saves across successive interval restarts. Resolve ancestry on launch and reuse it within the settled chain. An overlapping reader now supplies its gate digest from the saved reader receipt. Finalisation no longer needs the separate gate file after that receipt exists. Removed unused overlap arguments and validation stubs.
- New World motion and the column envelope now use the supplied binary64 elapsed duration. At large epochs, subtracting rounded timestamps could turn 9 seconds into 16 or erase a short step. Absolute timestamps retain their original rounding. For a fixed saved initial state at either signed zero epoch, plan and state identities, output IDs, record bytes and arrays stay bit-identical. Fresh preparation changes the adapter binding and therefore the initial and dependent IDs even at zero epoch, with unchanged physical arrays there. At nonzero epochs the motion and material plans, states and output IDs can change. The tighter envelope may admit a scenario previously refused after upward rounding.
- Resuming a partial older job keeps its committed prefix and records the adapter change in continued sources. The prefix can retain rounded physics while the tail uses the supplied duration. Start large-epoch jobs afresh if physical continuity across the change matters. Same-build restarts retain their exactness contract.
- Corrected workflow and scientific descriptions and updated links to the corresponding implementation lines.

## 0.1.0.dev829 - 2027-01-01

### Fixed

- Mapped surface Stokes and mesh extension now refuse failed GMRES solves before using
  the fields. A nonzero right-hand side must have a finite norm large enough to certify
  the existing 1e-12 relative residual limit. Exact zero retains its fast path. (#138)
- I02 now requires a single target and a positive integer savepoint stride when supplied.
  An explicit end time must match a later step on the schedule. Invalid requests fail
  before claiming an attempt. Existing savepoint calendars retain their rounding rules. (#138)
- Removed unused geometry decoding, placement, collar identity and reference-flow work.
  The Python record builder no longer tracks appended nodes for a discarded reachability
  walk. The compiled builder retains its existing refusal. Corrected guard documentation. (#138)
- Queue admission validates small-command `--gib` and deducts full, unrounded Windows
  job bookings from available memory after removing proved completions. Unreadable jobs
  stay charged. Counting resident memory twice can delay admission. Children-only runs
  retain their exclusive fence but can still overbook. Legacy rows without a booking
  contribute zero. Upgrade only when idle, including all waiting readers and writers,
  because older clients reject the new field. (#138)

## 0.1.0.dev828 - 2027-01-01

### Fixed

- Regional workflows stay within the frozen forcing interval. An explicit overshoot rounds
  back only when both the excess relative to forcing duration and the adjustment relative
  to requested duration fit the material clock allowance. Larger overruns and explicit
  advances after completion raise TectonicsError. An omitted duration keeps the rounded
  remainder capped at the endpoint and returns a finished state unchanged. If adding a
  step would cross the endpoint, the shorter step can leave a further step to budget.
- Underthrust rejects unknown parcel roles with KeyError. The supported roles are
  footwall, hangingwall and host.
- Removed discarded funding calculations, unused pool counters, redundant worker path
  lookups and an unused segment reader. Updated the restart, verification and solver docs.

## 0.1.0.dev827 - 2027-01-01

### Fixed

- Diagnostic chain journals record retries even on the final save. Chain configuration
  rejects non-finite wait settings. Restart and continuation reports now list the save
  families eligible under the staged settings, including earlier package changes.
- Combined projects report oversized JSON and invalid timing values more precisely.
  W12 retries cache publication when the destination is temporarily busy.
- The plate reference command ignores stale bytecode without scanning source directories.
  Desktop builds publish the verified Electron download and build manifest by atomic rename.

## 0.1.0.dev826 - 2027-01-01

### Fixed

- Fresh new-world jobs now reject invalid native options and schedules beyond the resolved
  horizon before staging. Existing requests retain replay and conflict precedence.
- Pressure integration releases split parents as it goes. Physical coverage reports omit
  two unsupported claims about positive cells and endpoint binding.
- W08 records solver sources, ignores repeated cases and spacings, and returns failure for
  any refusal, failed finest-grid error gate or failed refinement change gate.
- The I01 feasibility tool includes the softening history scale in its stability bound.

## 0.1.0.dev825 - 2027-01-01

### Fixed

- Implicit transport reports a failed first solve as a tectonics error. A failed correction
  still leaves the preceding iterate in place.
- Reopening a fresh receipt no longer requires an unused Windows system directory lookup.
- Damaged chunks with valid storage types but out-of-bounds lengths raise a store error before
  the reader counts a payload read.
- If the saved desktop port is busy or access is denied, Atlas preserves the port file and
  explains how to retry and what switching ports means for browser-stored drafts.

## 0.1.0.dev824 - 2027-01-01

### Fixed

- Worker error summaries prioritise the final retained error line and redact recognised paths.
  Long stderr files contribute a bounded tail with the first cut fragment discarded.
- Worker sizing uses the highest peak across pass, run and machine history. Each save with new
  readings for a peak key contributes one maximum to that key's five stored values.
- The queue ignores a waiting ticket when its recorded process start time differs from the current
  holder of that process ID. Running tickets retain their existing recovery rules.

## 0.1.0.dev823 - 2027-01-01

### Fixed

- Contact gradients now subtract matching heating terms before adding the differences. In the birth-sheet
  fixture the Haswell x and z residuals at the wall (4.851e-17 and 5.821e-17 K/m) fall to zero.
  The SkylakeX y gradient falls by 8.327e-17 K/m (3 ULP). Carried sheets share this calculation,
  so wall loads and retained temperature profiles can change in their last digits.
- Two-stage contact strips use `math.fsum` on rounded products. The tested Haswell and SkylakeX
  dispatches agree on the reference cases. Relative to the dev808 SkylakeX values, x+ heat falls
  by 1/256 J for the interval and 2/256 J since birth (1 and 2 ULP). Both error values and the z+
  control stay unchanged. Saved wall terms and cumulative heat can change. These examples do not
  establish accuracy over a full run or reproducibility on other processors.
- The parallel test runner gives eight heat classes fresh processes so memory left by earlier tests
  cannot consume their budgets. Budget limits and refusal tests stay in place.

## 0.1.0.dev822 - 2027-01-01

### Fixed

- The exchange ledger now moves each named component even when the stock lists components in a different order. The workflow guide clarifies that callers must supply the complete set. (#138)
- Magma phase checks now match each mass to its thermal properties by name, both initially and after transfer. Material circulating back to the same reservoir still counts towards gross transfers but no longer drains the reservoir or masks smaller flows. (#138)

## 0.1.0.dev821 - 2027-01-01

### Fixed

- GMRES and multigrid now keep the best passing plate force balance if a later correction fails numerically or makes the balance worse. The work and torque checks still apply. Choosing an earlier solution can change the result ID. Iterative coupled solves reserve space for one extra solution, so a tight memory budget can now refuse a solve. (#138)

## 0.1.0.dev820 - 2026-12-31

### Changed

- When plate forces and flow are solved together, multigrid and GMRES now correct both, at most twice, to balance the forces more closely. Without this, GMRES missed the existing 1e-11 torque check in one test. The check is unchanged. In six-step test runs, speeds, pressures, strain and plate rates matched the direct solver's to within 1.7e-9 of the largest value. (#138)
- Automatic choice now covers enriched pressure. Boxes with at least 4 cells along every side usually get multigrid, and others get GMRES. In test boxes with 10 cells a side, multigrid reserved 0.36 GiB instead of the direct solver's 9.1, and most repeat solves took 0.6 to 4 seconds instead of 9 to 16. Linked plate interval runs still use the direct solver, because no two-interval run has passed with multigrid or GMRES yet. (#138)
- A run's memory limit is no longer part of its plan ID. A saved run can continue under a different limit if its solver still fits. (#138)
- The completed-interval heat reader no longer refuses a save because another Atlas version made it. The save keeps its record of that version, and its world, plan and heat results must still match. This was tested up to the second interval's first flow solve. No second interval has yet been finished and saved by a different version. This doesn't cover every way to continue a run: the prepared-restart checker still needs the same version, and some runs that reuse saved starting measurements still need the version that made them. (#138)
- Plan IDs change for single GMRES and multigrid flow solves and for automatic evolution plans. Linked plate interval runs keep theirs. (#138)
- Neither automatic solver handles a sharp weak band with a 100,000-fold viscosity contrast in most boxes tested. Atlas refuses those solves. For single flow solves and evolution plans, the direct solver can still be chosen by name on smaller boxes. (#138)
- When both the plain and the Anderson attempt run out of iterations on plastic rock, the error now says so. (#138)

## 0.1.0.dev819 - 2026-12-31

### Changed

- When plain fixed-point iteration exhausts its 32-iteration limit on a 3D radial strength source with plasticity, Atlas now restarts from the original plan viscosity (the declared reference viscosity for radial regional evolution) and runs one safeguarded Type-II Anderson-accelerated attempt for up to 32 more iterations (64 iterations total) before refusing. Converging plain solves are unchanged; rescued solves record `constitutive_rescue` (`atlas.radial-anderson-fallback.v1`) in the constitutive snapshot and in `source_audit.constitutive_rescue` for a start-of-step rescue, and forward-only in workflow `advance.endpoint_constitutive_rescue` for an end-of-step rescue. Rescue iteration counts are kept in stored metadata and excluded from `result_id` alongside existing effort counts. (#138)

## 0.1.0.dev818 - 2026-12-31

### Changed

- The multigrid flow solver tries a cheaper correction first when a solution just misses an acceptance check. In a test of six linked flows with a 100,000-fold viscosity contrast, solver steps fell from 3,718 to 1,148. The checks are unchanged. Over two such tests, the largest velocity component difference was about 1.1e-9 of the largest absolute reference component. Interval runs use the direct solver, so they don't change. Every multigrid plan ID changes. (#138)

## 0.1.0.dev817 - 2026-12-31

### Changed

- In the second interval, the three contact walls can start beside the layer solve instead of after it, if memory and cores allow. They stop and restart later if required work needs the memory. In a two-interval comparison made before dev815 and dev816, saved temperatures and recorded transfers and wall results matched exactly, including after reopening the first interval. Peak memory was up to 1 GiB higher. (#138)
- When a request for that early start is refused, the stage timings, if on, now name what was short first: cores, free memory, the run's memory limit or its booking. Starts skipped before the request aren't named. (#138)
- Atlas now allows 1,789 MiB for each contact wall process instead of 2,496 MiB. That is the largest use measured across two full two-interval runs, rounded up. (#138)

## 0.1.0.dev816 - 2026-12-31

### Fixed

- The heat step no longer refuses rock at one temperature in the cases tested: insulated, touching a wall at the same temperature, or beside a slightly warmer one. Before, rounding could leave no room at the temperature limit. When every search fails, a last step now moves some heat transfers towards the low-order answer to make room. It can still refuse. (#138)

## 0.1.0.dev815 - 2026-12-31

### Changed

- Column heating now uses the stress that balanced the driving force, instead of solving for it again. Results can differ slightly where the two solves did not match. (#138)
- The long-duration notes now cover other durations, stronger weakening, other starting histories, shortening and geometry feedback, with errors at three step counts. (#138)

## 0.1.0.dev814 - 2026-12-31

### Changed

- Atlas now holds back 1 GiB of free memory, once. Before, it held back 2 GiB from a run's memory limit and 3 GiB before starting a worker, and added a fifth to a run's expected memory. More workers can start when memory is short. A run still stops if free memory falls below 1 GiB. (#138)
- The run queue compares free memory with the exact amount needed. Before, it rounded that amount to a tenth of a GiB, so a run could start slightly early or late. (#138)

## 0.1.0.dev813 - 2026-12-31

### Changed

- With the separate contact heat layer, the opt-in GL3 transport methods no longer calculate face geometry for donor cells that must move rock at their average: wall cells, cells that mix rock, and cells whose slope would use rock with a different origin temperature on their own side of the contact. All second-order methods also skip the slope of a cell that sends nothing. Transported amounts don't change. Reports count the skipped donors in `s8_bypassed_donors`, which replaces `s8_flat_donor_cells`, `s8_flat_donor_faces` and `s8_flat_donor_volume_share`, and count their faces under no fallback reason. Steps saved by earlier builds stay usable and keep their old counts. (#138)
- Initial and successor intervals now prepare pressure data without building an unused velocity solver. The interval drivers also skip a redundant read of the state they just published and stop constructing unused reports. The separate reader for sealed saves remains in place. (#138)
- Prepared intervals pass the admitted memory cap to pressure and ALE workers. Automatic admission honours the tighter applicable cap, including a lower manual memory setting. (#138)
- Rolling worker reports use each pass's own evidence to identify failures when no work was settled, preserve earlier parallel work, count decided requests and record both full worker policies on prepared intervals. (#138)
- Contact walls release temporary arrays sooner and reuse speed and size arrays and common factors. The returned values and error bounds matched exactly on all three replayed second-interval walls. For the z− wall, peak process working set fell from 2,455 to 1,808 MiB. The memory allowance per wall process is unchanged. (#138)
- On the final sweep, a k = 2 heat solver refusal for pair convergence now names the failed checks and reports both local backward errors. The convergence limits are unchanged. (#138)
- Contact heat shares cut many slabs of a cell at once. Tested cases match bit-for-bit. (#138)
- Exact distances for the low-order heat step are now worked out in its side process, beside the high-order assembly, instead of while the mesh is read. On a saved first-interval mesh, reading took about 9 s instead of 18 s. The time saved over a whole interval depends on how much the two steps overlap and has not been measured. Results are unchanged. (#138)
- Reading exact mesh measurements is faster on a newly built mesh. Values are unchanged. The regional collar no longer reads exact stocks it doesn't use. (#138)
- Encode the small part of a new exterior state once instead of three times when an interval finishes. Saved results are unchanged. (#138)
- When saving a newly built partition, Atlas can pass its existing support data straight to the compiled encoder. The original encoder remains available when memory is tight or the compiled encoder is unavailable. Saved partitions can have a different internal order. Their contents are unchanged. (#138)
- Atlas can use the compiled encoder to save a group of state records when enough memory is available. Saved groups can have a different internal order. Their contents are unchanged. (#138)
- When hashing a mesh held in memory, Atlas can stream its cells and faces directly in the existing format. (#138)
- Contact heat calculations now use one pass over cell faces for the old and moved layers. (#138)
- Contact tiles reuse wall and corner calculations within the same heat estimate. (#138)
- When saving long contact scores, Atlas rounds error bounds up and heat scales down by at most one part in 2^128 per save. This can change saved state and heat result IDs. (#138)

### Fixed

- Contact heat scores now use each cell's own mixing error when available. The total sink error is unchanged. (#138)
- A flow can stop on an interior or full basal face while the opposite flow continues on the same support. In the second interval, a new direction can start with zero prior error when the opposite direction uniquely identifies that support at birth. This includes a full reversal. Each flow still has to meet its own error limit. (#138)
- The worker memory allowance test now reads the child's own process ID and permits growth only after admission. To reduce intermittent Windows teardown failures, it waits up to five seconds for the registered process to stop appearing live before releasing it. (#138)

## 0.1.0.dev812 - 2026-12-31

### Documentation

- Explain how the GL3 methods sample crossings and which neighbours can supply heat gradients at active contacts.
- Describe how wall histories advance and what the two-interval ridge and trench comparison established with implicit upwind transport. The restart reused cached geometry.
- Explain how to interpret stage timings, worker memory and the cost of limiting temperature corrections.

## 0.1.0.dev811 - 2026-12-31

### Added

- The opt-in transport methods `conservative-plm-gl3` and `conservative-plm-gl3-mi` can carry the separate contact heat layer, which they previously retired. Origin temperatures carry an error estimate for each cell, from rounding and from mixing rock of different density. No scored interval has been run with either method. (#138)

## 0.1.0.dev810 - 2026-12-31

### Added

- The opt-in transport method `conservative-plm-gl3-mi` estimates where rock crosses a moving interface between two cells of the same plate, and where that rock started, when it all flows in one direction. The default method is unchanged. (#138)

## 0.1.0.dev809 - 2026-12-31

### Changed

- The contact solver can compute inner temperatures ahead of demand and start independent walls after the field helpers finish, subject to available memory and cores.
- Moving walls reuse repeated strip calculations and process polar contributions in smaller groups.
- Straight contact cells now evaluate heat shares in batches. The order of floating-point operations changes, so stored share amounts and error estimates can differ slightly.
- The heat limiter now compares trial steps at high precision and falls back to exact sums when rounding could affect the choice.
- The process that prepares the first heat estimate now keeps its full calculated memory allowance until it ends. Before, the memory monitor could stop a run when that process loaded its inputs between two readings, even with memory to spare. (#138)
- A fresh two-interval regional calculation stayed within the 0.1% heat limit in every scored row. Restarting from the saved first interval reproduced the second, and cancelling before publication left the first unchanged. (#138)

## 0.1.0.dev808 - 2026-12-30

### Changed

- Contact heat calculations now process wall clocks in order, retaining only their endpoints between clocks. Independent depth rows are evaluated together and wall interpolation uses each element’s own nodes.
- Scored contact builds can evaluate independent walls in worker processes when CPU and memory permit. The parent collects results in wall order and handles remaining walls locally.
- Contact sampling now evaluates points with different side selections together. Bent heat cells use certified interval arithmetic where possible and retain the exact calculation for ambiguous results.
- Stage timing now marks the end of contact rounding, the collar trial solve and plate processing within a scored contact build. Heat stage starts are also recorded when profiling is enabled.

## 0.1.0.dev807 - 2026-12-30

### Changed

- Moving contacts carry heat and error estimates across changes in face ownership. The wall calculation distinguishes heat leaving during the current interval from the total since the contact formed. (#138)
- After a change in motion or heating, the wall calculation takes smaller initial steps and accounts for heating on each side of the moving contact.
- The heat solver revisits cells that still exceed their temperature limits after the first search.

### Added

- With `--run-profile stages`, `atlas-shared` 0.1.59 records elapsed time, parent CPU time and memory by step in `run.json`. Tree memory peaks use overlapping guard samples. Steps without samples have no recorded tree peak.
- Regression cases cover remapped faces, changing wall speeds, heating in both directions of motion and estimates carried across a restart.

## 0.1.0.dev806 - 2026-12-30

### Documentation

- Explain how a whole-box stress comparison can hide large errors in local shear at a material boundary.
- Describe the coupled reference cases and how Atlas updates viscosity for power-law creep without plasticity.
- Explain why custom saves using the old 32-iteration limit for this case cannot resume under the 96-iteration plan.

## 0.1.0.dev805 - 2026-12-30

### Changed

- Regional Stokes now supports explicit matrix-free multigrid with discontinuous linear pressure (`p1-disc`). It uses the same cellwise pressure mass factors and basis as assembled GMRES. Automatic selection still chooses GMRES where admitted. Restart plan IDs can change if the revised memory forecast changes which solvers are allowed. Existing `q1-p0` interval saves are unaffected. (#138)
- Power-law creep (`n > 1`) without plasticity can now converge in fewer solves. Custom saves made with the old 32-iteration plan for this case cannot resume under the revised 96-iteration plan. Shipped worlds and plans with plasticity keep the 32-iteration limit. (#138)

### Added

- Independent reference tests cover differential lift, pressure forcing and coupled regional driving, plus nonlinear radial creep, Drucker–Prager plasticity, pressure strengthening and carried plastic history.
- Regional Stokes tests cover smooth viscosity contrasts of 30 and 300 and 10,000-fold jumps aligned with grid faces, cutting cells or sloping 3/4 in the x-z plane. The tests share analytical jump and deviatoric stress fixtures.
- The stress-scaled regression still permits a stiff-side shear force of 13.69 N against 2 N exact on the aligned 8 × 2 × 8 grid. Weak-side relative stress errors exceed 100% on the sloping jump. These accuracy questions, finer smooth high-contrast grids, sharp-boundary plate-speed convergence and the choice of interval pressure space remain open.

## 0.1.0.dev804 - 2026-12-29

### Documentation

- Explain how Atlas initialises moving plate contacts and saves the collar temperature profile for restart.
- Clarify why estimates of omitted heat are not error bounds and why missing estimates leave uncertainty unresolved.
- Describe the restart tests and the outstanding comparison of uninterrupted and restarted runs with both moving contacts active.

## 0.1.0.dev803 - 2026-12-28

### Added

- Track moving plate contacts from birth and retain the collar temperature profile for restart in the opt-in heat model.
- Estimate heat omitted from cells, sinks and trench crossings. Account for the collar cells' allocated heat in the field error.
- Add offline calculations for background heat at tiles and walls and for the effects of neighbouring contacts. The coupled route remains inactive. Both moving contacts still need a live two-interval comparison with a reopened run.

## 0.1.0.dev802 - 2026-12-28

### Documentation

- Explain how the optional contact layer tracks heat at plate boundaries. The full coupled route remains inactive and both moving contacts remain unresolved.
- Describe what the two-interval restart test establishes about saved heat history.
- Explain how the heat solver handles rounding near temperature limits.
- Separate time-step accuracy from depth resolution in the long-duration stretching column experiment.

## 0.1.0.dev801 - 2026-12-27

### Added

- An opt-in heat layer for plate contacts. Regional transport and heat can carry the layer through a step, restore its history and roll back a refused step. Existing runs keep their previous results. A heat step refused only for a rounding-sized miss can now finish. (#138)
- Experimental moving-contact calculations for the collar, including heat carried by rock and estimates of uncertainty. A missing collar solution leaves the affected group unresolved. The live coupled calculation and its restart still need scientific qualification. (#138)

### Documentation

- Updated the long plastic-history example with a separate time integration and a comparison of four depth grids. The final stretching speed still misses the depth convergence criterion. (#138)

## 0.1.0.dev800 - 2026-12-27

### Documentation

- Compare regional pressure options at a sharp viscosity boundary.
- Explain which uniform box solver remains after retirement of the standalone transport and heat step.
- Describe how available memory limits layer counts and why a measured starting volume can still pose problems for the heat mesh.
- Distinguish memory used before the heat solve from retained and peak storage during continuation.

## 0.1.0.dev799 - 2026-12-26

### Changed

- Successor intervals release the initial exterior snapshot after reopening the adopted state. Pressure traces keep the encoded moment records used for their identity. Force proposals read the identifiers directly without decoding the records. (#145)

## 0.1.0.dev798 - 2026-12-26

### Changed

- Initial volume measurements can now bound a spherical layer directly from clipped cell faces. Exact radial extrema distinguish empty intersections from thin cuts. The calculation retains a separate interior witness and falls back to subdivision when needed. The optional two-layer Earth fixture resolves all 2,380 initial components, but its thermal mesh still fails because a thin component has no point from which every face is visible. (#138)

## 0.1.0.dev797 - 2026-12-26

### Removed

- The separate transport and heat step for a fixed 3-D box, which only tests used. Scripts that call `advance` on `PreparedRegionalEvolution3D` or `PreparedRegionalHeat3D`, `advect`, the boundary-stock methods or `heat_operator`, or that pass `transport_method` to the 3-D evolution or transport classes, will stop working. Joined regional runs don't use any of these. Saved plan IDs, solver results and memory bookings were identical before and after in the cases compared. (#138)
- Counters that only this step increased: `accepted_intervals` from the evolution plan's statistics, and `advances`, `factorizations` and `factor_reuses` from the heat plan's. The restart reader no longer compares the first, which was always zero in real runs. (#138)

## 0.1.0.dev796 - 2026-12-26

### Changed

- Material columns are no longer limited to 32 layers; the memory budget decides what fits. A new test moves 33-layer columns, creates them at a ridge and restores them. The separate gravity check (32 layers) and column kernel (64) keep their own limits. No run with more than two layers has completed a full interval, and more layers are not shown to be more accurate. (#138)
- The regional box map finds each layer's cells once instead of rescanning every cell for each layer, and the regional owner decodes the map and its source keys once. The identities and stocks of the four existing routes compared are unchanged. (#138)

### Fixed

- Memory bookings now grow with the number of layers. On an Earth-scale test world with 34 layers, preparing the regional owner used 68 MiB but booked 2.9 MiB; it now books 90.5 MiB. At two layers it books 7.2 MiB instead of 2.1 MiB, for 3.8 MiB used. The regional box map, ridge supply and saved-state restore bookings grow too. The rates are fitted to that world and are not general bounds. (#138)

## 0.1.0.dev795 - 2026-12-26

### Added

- Opt-in discontinuous linear pressure (`pressure_space='p1-disc'`) for `PreparedRegionalStokes3D` (`Q2/P1^disc`, four cellwise reference basis functions `{1, xi, eta, zeta}` per brick) with an exact block-diagonal `1/eta`-weighted Cholesky pressure-mass preconditioner (`P1DiscMass` in `conservative3d.py`, using direct 4x4 forward/backward triangular solves). `method='auto'` routes `p1-disc` to assembled `gmres` (reserving `p1_disc_assembly_bytes(nc)` under `regional3d-cell-pressure`) and `method='multigrid'` refuses `p1-disc` before reserving memory.
- Results publish `relative_pressure_p1_coefficients_pa` and `relative_pressure_q_pa` directly without synthetic nodal pressure arrays; when physical pressure is defined, `physical_pressure_q_pa` and `full_cauchy_stress_q_pa` are published, and `physical_pressure_p1_coefficients_pa` is published only when neither a Q1 `pressure_reference_pa` nor an `analytic_hydrostatic` lift is present.
- On the aligned `10,000x` viscosity-jump test (`4 x 2 x 4 -> 8 x 2 x 8 -> 16 x 2 x 16 -> 24 x 2 x 24`, open and closed) measured on the `#123` section 3.2 RMS deviatoric stress scale (`S = 9,998 Pa`) with face-sampled maxima, `p1-disc` recovers second-order pressure and deviatoric-stress accuracy: whole-box `p_rms / S` drops `4.29% -> 1.08% -> 0.269% -> 0.120%` (stiff side `6.07% -> 1.52% -> 0.380% -> 0.169%`), pressure max drops `28.9% -> 7.60% -> 1.92% -> 0.856%`, stiff-side deviatoric stress `RMS / S` drops `4.02% -> 0.935% -> 0.225% -> 0.099%`, and stiff-side deviatoric max drops `19.4% -> 4.49% -> 1.22% -> 0.553%` (`15.7%` closed at `4 x 2 x 4`). At `16 x 2 x 16`, interface traction errors are `0.0177%` total and `0.0626%` worst face (inside `0.5%`), while peak pressure (`1.92%`) and peak deviatoric stress (`1.22%`) still exceed `1%` and meet it at `24 x 2 x 24` (`188` open / `317` closed iterations, `0.89 s` / `1.26 s`, `459.2` / `452.1 MiB` booked at `16 x 2 x 16`; `268` open / `516` closed iterations, `3.05 s` / `5.15 s`, `1,035.0` / `1,024.0 MiB` booked at `24 x 2 x 24`). On smooth high-contrast problems where pressure is comparable to stress, `q1-p0` retains roughly `2.5x` lower relative pressure error (`0.511%` vs `1.26%`), and active interval runs stay on `q1-p0`. (#138)

### Changed

- Extracted shared `_gather_p` / `_scatter_p` helpers in `multigrid3d.py` (used by `PressureMass` and `MultigridStokes`), made `pressure` optional in `TaylorHoodBox.evaluate`, and guarded `analytic_hydrostatic` physical pressure and full Cauchy stress composition behind `self._physical` so closed boxes without a declared mean pressure do not fabricate physical pressure fields across `q1`, `q1-p0`, or `p1-disc`. All tested `q1` and `q1-p0` (`multigrid`, `gmres`, `direct`, open and closed) plans remain bit-identical to `0.1.0.dev794` with unchanged `plan_id` and peak reservations. (#138)

## 0.1.0.dev794 - 2026-12-26

### Changed

- Atlas empties its in-memory table of finished geometry results when the joined heat solve starts, because heat doesn't use it. Later geometry work recalculates anything it needs. The effect on heat's peak memory hasn't been measured yet. (#145)

## 0.1.0.dev793 - 2026-12-26

### Documentation

- Distinguish the three small-world intervals from the two Earth-scale regional intervals and report their memory measurements (#145).
- Clarify how Q1 and enriched pressure solves differ, how viscosity jumps affect accuracy and when uniform box solvers apply (#138).
- Explain how temperature rounding affects heat corrections.
- Describe which files a restart needs and when Atlas can discard temporary data after adoption (#147).

## 0.1.0.dev792 - 2026-12-26

### Changed

- Enriched regional 3D Stokes (`pressure_space='q1-p0'`) with `method='gmres'` now needs far fewer iterations at high viscosity contrast, reserving extra memory for the pressure-mass factor (for example, `+16.9 MiB` at `16 x 2 x 16`, booked peak `447.0 -> 463.9 MiB` closed). It shares the exact `1/eta`-weighted eliminated pressure-mass preconditioner (`PressureMass` and `pressure_mass_allowance` in `multigrid3d.py`) with `MultigridStokes`, reserving the factor under `regional3d-pressure-factor` and clearing `_pressure_mass` and `_Hw` on `close()`. `MultigridStokes` drops the retained CSC `_mass_matrix` after factoring while reusing its `_pgather` buffer.
- On the high-contrast test cases, the reviewed `16 x 2 x 16` closed `10,000x` aligned-jump trigger drops from `300 + 1,200` iterations (hitting the refinement cap in `0.1.0.dev791`) to `71 + 67` iterations (linear residual `7.47e-16`), and open `16 x 2 x 16` completes in `46 + 44` iterations. `8 x 2 x 8` `10,000x` jump completes in `42` open / `48 + 78` closed iterations (with `max |p_gmres - p_direct| / max(1, max |p_direct|)` of `8.42e-9` open and `2.16e-8` closed; relative L2 pressure error against the manufactured field remains `12.45%` open), `8 x 8 x 8` `1,000x` smooth completes in `46` open / `43` closed iterations, and `20 x 2 x 20` `10,000x` jump completes in `44 + 55` open / `57 + 71` closed iterations. Solver residual gates do not bound discretisation errors or field differences on unreferenced grids.
- On the tested `4 x 4 x 4` contrast-100 smooth cases, `q1` multigrid, `q1-p0` multigrid, `q1` GMRES, and `direct` `q1-p0` (open and closed) are bit-identical with unchanged `plan_id` and peak reservations. Direct `method='auto'` enriched Stokes plans change `plan_id` because `solver_selection` byte counts include `pressure_mass_allowance`; `evolution3d` `auto` changes `plan_id` only inside the narrow `pressure_mass_allowance` admission window; explicit `method='gmres'` keeps its `plan_id`. (#138)

### Removed

- `conservative3d.inverse_diagonal_map` and the unused enriched diagonal extension (`diagonal`, `viscosity` parameters) on `conservative3d.enrich`, superseded by the shared `PressureMass` preconditioner. (#138)

## 0.1.0.dev791 - 2026-12-25

### Changed

- Enriched regional 3D Stokes (`pressure_space='q1-p0'`) with `method='gmres'` now uses the symmetric all-cells diagonal pressure preconditioner map in the omitted-last-cell basis (retaining one precomputed pressure-length gauge vector on closed boxes). On the high-contrast test cases, enriched GMRES completes `8 x 2 x 8` (`10,000x` aligned jump, open and closed, matching direct solves on that grid) and `8 x 8 x 8` (`1,000x` smooth, open, meeting all solver gates) without changing the discrete equations, basis, version-independent plan definitions, admission reservations, `direct` results, or `q1` results. Iteration counts still grow with grid size, and coarse-grid discretisation errors remain unchanged. (#138)

## 0.1.0.dev790 - 2026-12-25

### Changed

- Heat and flow in regional boxes use a direct solver that needs far less memory, so larger boxes now fit. For 32 x 32 x 32 cells, Atlas reserves 68 MiB for heat and 36 MiB for flow, instead of 24.1 GiB for each. On five test boxes, temperatures match the old solver to about 2 parts in 10^15 and flow speeds to about 1 part in 10^12. The acceptance limits are the same, but some very long heat steps and very stretched boxes that Atlas used to refuse now pass. The IDs that saves store for these plans don't change. (#138)

## 0.1.0.dev789 - 2026-12-25

### Changed

- Saved geometry opens faster. Atlas used to write out and hash every saved piece again each time, although the save already holds each piece's hash and length. In one saved run, opening took 1.4, 1.7 and 2.3 seconds for intervals 1 to 3, instead of 6.0, 11.7 and 25.0. The data read is the same, existing saves still open, and Atlas still refuses a save whose stored data has been damaged. (#147)

### Removed

- The checks that a saved partition has the expected field names and number formats. Only Atlas writes these records. (#147)

## 0.1.0.dev788 - 2026-12-25

### Changed

- Restarted runs no longer keep large discarded caches, logs, superseded interval databases, or duplicate failure dumps from earlier attempts once the interval is adopted. Memory guard records, rollback archives, small receipts, unique failure records, linked journals, and unreferenced folders are kept. (#147)

## 0.1.0.dev787 - 2026-12-25

### Changed

- New heat records omit two derived residual arrays while retaining the independent physical checks and support for existing saves. (#147)

## 0.1.0.dev786 - 2026-12-25

### Fixed

- A run is no longer refused at the start, or kept waiting, because memory for all its workers isn't free. The start check now predicts the main process's memory, and the run uses as many workers as fit. This covers intervals added with `--extend-to` and the prepared-restart commands' `--peak-record` (#145).
- `chain_restart.py --extend-to` takes the new interval's bookings from the save's own last interval, so a bookings file is no longer needed. `--bookings-json` still overrides them. A template's bookings for a new interval are used only when the save has no memory record (#145).

### Removed

- `--peak-record` from the fresh-interval producer and reader commands, with the stage-record reader behind it. Nothing writes those records any more. The two commands start from a booking, as the chain already does (#145).

## 0.1.0.dev785 - 2026-12-25

### Fixed

- Tests only. `test_shared_pycache_real_reuse_invalidation_and_concurrency` now launches its child Python processes with `iv1_chain.child_environment({})` (matching production runs, which strip `PYTHONDONTWRITEBYTECODE`), fixing the CI failure where the workflow sets `PYTHONDONTWRITEBYTECODE=1`. (#147)

## 0.1.0.dev784 - 2026-12-25

### Fixed

- Tests only. `test_collar_refresh.py` no longer replaces the regional snapshot class with a mock, which it did not need. The dev781 correction kept the mock out of one module only; three others could still keep it and make later tests in the same worker fail. (#138)

## 0.1.0.dev783 - 2026-12-25

### Fixed

- `iv1_chain.py` now applies retired query-cache names strictly in checkpoint order (honouring the final inventory on clean PASS extensions and keeping recreated locked files that match their checkpoint size), limits `completed-heat` deletion to the two owned `.mesh-r1.z` and `.mesh-r1.json` names, and caches `shared_pycache_dir()` once per `Chain`. (#147)

## 0.1.0.dev782 - 2026-12-25

### Fixed

- A heat solve can again work out its lower-order prediction itself when the worker's result file cannot be read. Since dev775 the solve had already given back the cells it needs for that, so it stopped with an error. The cells are still given back before the memory peak when the strict worker setting is on, as every chain run has it, because a worker problem stops the run there anyway. (#145)

## 0.1.0.dev781 - 2026-12-25

### Fixed

- Tests only. The direct heat checkpoint test builds a new geometry for each solve, as a run does, because a solve gives its cells back since dev775. A stand-in geometry in `test_heat_speed_r1.py` has the `cell_count` that dev775 reads. The inward finish test puts its error beyond the per-cell tolerance added in dev776. (#145)
- `test_collar_refresh.py` no longer leaves a mock snapshot class in `collar3d`, which made later tests in the same worker fail depending on the order they ran in. (#138)

## 0.1.0.dev780 - 2026-12-25

### Changed

- The chain driver now removes each interval's disposable resume caches once that interval is durably adopted (`completed-heat` meshes owned by `mesh_saves` from interval 1 onward, within-interval `.b2frame` query caches, numbered `queries`/`psup`/`trace`/`walls` caches, `interfaces` caches, and the preceding interval's `end-carry` cache) while keeping the newly adopted interval's `end-carry` cache for the next interval and retrying locked files on later adoptions without failing an adopted interval. (#147)
- The chain driver no longer generates a duplicate `journal/pycache` tree per attempt: it shares `numba_cache.default_cache_root('pycache')` (`%LOCALAPPDATA%/atlas/pycache` on Windows) outside the sealed trees and run folders, while keeping restart compatibility with older `journal/pycache` and `-B` journals. (#147)
- Restart settlement and mixed-restart parking record retired cache names so a rollback to an earlier step of an adopted interval remains resumable across one or more interrupted restarts. (#147)

## 0.1.0.dev779 - 2026-12-25

### Changed

- Saved results within an interval take far less disk space. Results are now written in compressed groups, and saved thermal meshes are compressed too. On a finished Earth-size run of two intervals the result files shrank from 390 to 32 MiB and the meshes from 332 to 102 MiB, and every saved result read back identical. (#147)
- These calculation caches are now named `.cache` instead of `.log`, so `.log` means readable diagnostic text. Files with the earlier names are still read, and an interface file that a checkpoint already names continues under that name. (#147)
- A saved volume measurement now names each cut that bounds its cell by a digest instead of repeating the cut's full text. Neighbouring cells share cuts: 138,016 saved in one interval, 1,372 of them different. (#147)
- The save folder's size limit now counts the compressed size. (#147)

## 0.1.0.dev778 - 2026-12-25

### Fixed

- An installation from the Git source now includes `wp10_zstd.dll`, its source, licences and build record. The library was listed as package data but had never been committed, and the build does not report a listed file that is missing, so the first interval failed with `FileNotFoundError`. (#146)

### Added

- `tools/check_native_package.py` loads and uses both native libraries from an installed package. CI runs it on a clean installation; run it after installing and before a long run. (#146)

## 0.1.0.dev777 - 2026-12-25

### Changed

- The geometry stage uses less memory. It now keeps each finished wall or volume measurement as packed bytes instead of a fully decoded record, and writes the finished enclosure into one buffer. Saves and results are byte-for-byte the same. (#145)
- Each measurement now clears the decoded rotation history left by the one before it. Those tables grew for the whole stage and were never reused between measurements. (#145)

### Removed

- `strip_effort` in `_validation.py`, which nothing uses any more. `without_effort` does the same job. (#145)

## 0.1.0.dev776 - 2026-12-25

### Fixed

- Scaled the HHO `k=2` pair-convergence gate (`hho_k2_solver.py`) per active interior face against its own matched row scale (`max(1e-14 J, 1e-25 * dt * scale_e[::6])`), added matched-row backward-error checking (`local_g2_bw <= 1e-11`, refusing non-zero residual on zero-scale rows) and raised the outer double-double sweep cap from 5 to 8. Small worlds (`dt * scale_e[::6] <= 1e11 J`) keep the exact `1e-14 J` cutoff and identical pass counts. (#145)
- Replaced the fixed `1e-14 K` local stencil allowance in `hho_k2_finish.py` with a per-cell binary64 rounding allowance (`max(1e-14 K, 2 * ulp(max(|l_i|, |h_i|)) + face_half_ulp_i / c_i)`) while keeping exact global convex-hull bounds `[lower, upper]` and the `4.9171...E-40 J` per-cell conservation residual target unchanged. This resolves `incompatible cyclic choices` at Earth-scale temperatures (`~1,523 K`, worst cell allowance `~7e-13 K`) while leaving small-world fixtures (`T in [1.25, 1.75] K`) bit-for-bit identical. (#145)

## 0.1.0.dev775 - 2026-12-25

### Changed

- `MimeticGeometry` now tracks `cell_count` and exposes `_release_cells()` to drop decoded `_cells` tuples and resize its `mimetic-heat-retained` lease down to incidence and face-ID overhead once heat assembly finishes. On the issued direct HHO `k=2` route (`forward_kernel._direct(..., release_cells=issued)`), `_cells` is released right after `low_beside.join()` when the child succeeded, or right after `GEOMETRY.prepare_low()` on the serial fallback path; non-issued reusable test geometries remain untouched. Post-assembly heat projection, issuer and restored-binding consumers read `geometry.cell_count`. (#145)
- Restoring a saved `FiniteStockProposal` in `PreparedSpatialOwner._restore_transport` (plain JSON path) now slices the payload into `_ProposalChunks` via `spatial_reservoir._restore_proposal_chunks`, borrowing unchanged graph spans from `graph._json` (with exact SHA-256 verification and automatic fallback to `_raw` if spans do not match) so restored runs do not retain a second full-graph byte copy. (#145)

## 0.1.0.dev774 - 2026-12-25

### Removed

- The earlier rigid collar is gone: a mode that moved the cells around the solved region as one rigid block, with the wall measures and mesh bounds that only it used. No Atlas route selected it. Generated worlds, plan identities and saves don't change. The exact names are in [Retired code](docs/RETIRED.md). (#144)
- Reading the PB2002 plate reference no longer refuses a linked folder. Each file must still match its fixed size and Git blob digest. (#145)

### Fixed

- `test_worker_wall_volume_gating_default_on_and_fallback_visibility` no longer fails on Windows when the temporary folder has a long path. The test built a path over 260 characters. Real runs use a shorter one, and they report the compiled route as unavailable if a custom cache folder is too deep. (#145)
- Tests that need a fixed hash seed now report their own results instead of showing as skipped beside a wrapper test. (#145)
- Link checks now run on Windows accounts that can't create symbolic links, by using a junction. (#145)
- The checks that read and view a saved W12 run now make a small run themselves. They used to be skipped unless you pointed them at one. (#145)

## 0.1.0.dev773 - 2026-12-25

### Added

- Added the opt-in `earth-scale-e1-d2-v1` Earth-scale test fixture preset (`world_preset` on 3-plate seeded fresh-run profiles, `preset` on `differential_fixture_for_world`) with `R = 6,371,000 m`, `300 km` collar box, `0..660 km` shell, `rho0 = 3,300 kg/m^3`, `g = 9.81 m/s^2`, `alpha = 3e-5 K^-1`, `T = 1,473 / 1,573 / 1,523 K` (`T_ref = 1,523 K`), `1e27 N m` equal-and-opposite driving torque, `D = 3e15 Pa s/m`, and `dt = 3 kyr` (`94,672,800,000 s`). `ForceControl` gained defaulted `torque_n_m = 0.01` and `step_duration_s = 0.001`, and `reservoir_pressure_inputs` derives the box-base centre and radial hydrostatic gradient from `collar.box_geometry()` and the funded chart basis. Existing `R = 10 m` and default seeded `R = 100 m` worlds remain unchanged, and `atlas-shared` stays at `0.1.57`. (#145)
- Added a Windows subprocess test (`test_continuation_guard_rss.py`) exercising `ContinuationGuard`'s `rss_limit` stop with a 128 MiB limit. (#145)

### Fixed

- Extended `pressure_torque_width_n_m` in place with `density_kg_m3`, `gravity_m_s2`, `alpha_per_k` and `delta_t_k` defaults so non-legacy worlds scale relative to `0.011`. (#145)
- Extended `trace_moment_width` in place with `duration_s=Q(1)` (clamping durations below 1 s to 1 s) and updated moving-trace callers (`runtime_joined_control.py` and `runtime_interval_predictor.py`) to pass `duration_s=dt`. (#145)
- `measured_successor_workers` now reads `'actual-differential-geometry'` instead of `'advance-exactly-one-fresh-interval'` from `sampled_peak_by_phase`. (#145)
- `_workload_error` now serialises `GCLInfeasible` cut fields (`cut_cell_ids`, `incoming_lower_m3`, `outgoing_upper_m3`, `unsatisfied_m3`) cleanly to JSON. (#145)

## 0.1.0.dev772 - 2026-12-25

### Removed

- An earlier way to step a region and its fixed surroundings is gone, with the heating split and saved states that only it used. No Atlas route called it. The current route steps the region and its surroundings together. (#144)
- The plate balance no longer takes `exterior_angular_rate_basis`, `exterior_constraint_source` or `viscous_only_radial_increment`. Nothing used them. Its results and identities don't change. (#144)
- Saves are unaffected. The identities that saved runs are checked against don't change. The exact versions are in [Retired code](docs/RETIRED.md). (#144)

### Fixed

- Atlas can again look up a mesh saved in the older `atlas.compact-mesh-store.v2` format. Since `dev519` that failed with an `AttributeError`, because the lookup called a function that had been removed. (#144)
- Two heat checkpoint tests, `test_auto_checkpoint` and `test_direct_checkpoint_and_predictors`, work again. They had failed since `dev766` because they passed no transport step. Real runs always pass one. (#145)

## 0.1.0.dev771 - 2026-12-25

### Fixed

- Removed the unused `P26ReceivingCapture.FLOWS` constant left in `prepared_interval_driver.py` after `dev769` removed its only loop (#144).

## 0.1.0.dev770 - 2026-12-25

### Fixed

- Adding intervals to a finished run needs only that run's last checkpoint file, which is now a full list of the files. Since dev745, one missing or damaged earlier file could stop it. A stopped run, or a restart that repeats earlier steps, still needs the earlier files. Older saves open as before (#144).

## 0.1.0.dev769 - 2026-12-25

### Fixed

- Removed the four hardcoded 260-character path-length checks in `prepared_interval_driver.py` that refused deep folders even when Windows long-path support is enabled (or on POSIX), and updated reader guide 03 to state that on Windows you should either enable Windows long-path support or keep the run's home folder path to 155 characters or fewer (an unprefixed Windows long-path run has not been tested with the host setting enabled) (#144).

## 0.1.0.dev768 - 2026-12-25

### Fixed

- Removed the three leftover arguments (`1 << 20, 768, 320`) in `compiled_record_codec._load_cached_entrypoints` that stopped the compiled record codec from loading since `dev699` (commit `b8279a23`, `#141`), when `_parse_and_pack_step` dropped those parameters. Cold disk-cache installation now loads all 8 compiled entrypoints and activates `compiled:numba-canonical-bytes` instead of failing with a `TypeError`. (#145)
- `numba_cache.install_cached_route` now maps only `FileNotFoundError` (the cache-miss error raised under `cache_load_only`) to `unavailable:cache_miss`. Other loader errors such as `TypeError` clear the hook and propagate with their real type so callers report e.g. `unavailable:TypeError` instead of mislabeling coding errors as cache misses. (#145)

## 0.1.0.dev767 - 2026-12-25

### Removed

- The older boundary-force calculation is gone: line belts that resisted plate motion, and the loop that solved motion and rock state together with them. No Atlas route used it; the solved region returns this resistance instead. Its tests, controls and documentation went with it, including five slow tests that took about an hour in total. (#144)
- The earlier wall-pressure route behind it is gone too: a boundary pressure trace, two corrections and a turned force frame. Nothing called it. Each interval already gets its wall pressure from `differential_pressure`. (#144)
- Saves are unaffected. Histories saved by the old calculation still open. Plate balances that didn't use belts keep the same identities and results.

### Documentation

- The reader guide now gives the longest safe home folder path for a run on Windows: 155 characters. (#144)

## 0.1.0.dev766 - 2026-12-25

### Changed

- Atlas now drops the closed spatial graph's canonical JSON bytes from memory during the heat solve when that graph is already saved in the active checkpoint frame, and reloads it from the frame afterwards without computing an extra SHA-256 on same-run read-back (`geometry_id` is cached before eviction). On a saved 1,224-cell interval, heat-phase peak private memory fell by 451 MiB (3,326 to 2,874 MiB); in isolated warm-codec finish replay on the 447 MiB graph, single-read finish took 3.96 s vs 3.77 s resident (+0.19 s) with a transient 1,030 vs 763 MiB decompression peak and identical outputs (#145).
- Post-heat `heat_from_spatial`, `endpoint_from_transport` and `finish` now share one read of an evicted closed graph (`live_spatial_patch.shared_bytes`), and `bytes_payload` shrinks its reservation from `65536 + 2 * size` down to `4096 + size` as soon as the frame is decompressed so decompression scratch is released before callers run (#145).

## 0.1.0.dev765 - 2026-12-25

### Documentation

- Explain how Atlas resolves ocean temperature profiles and calculates rock strength.
- Describe the optional GL3 transport method and update the spatial accuracy summary.
- Explain outward rounding, heat solver storage and temperature limits.
- Clarify how to move a save, restart a calculation and extend a compatible diagnostic chain.

## 0.1.0.dev764 - 2026-12-25

### Fixed

- Partial transport saves for `conservative-plm-gl3` when component masses and `enthalpy_j` are both present now use a separate save contract (`atlas.spatial-transport-save.v3`), so partial transport saves written before `dev760` cannot bypass the separate temperature limiter. Adopted worlds and unaffected methods (`implicit-upwind`, `conservative-plm` and component-free GL3) stay readable under `v2` (#138).
- Transport now drops the `h_spec` reference alongside `specific` before shrinking the transport workspace reservation (#138).
- Opening a run journal whose `CHAIN-JOURNAL.events.jsonl` holds a record Atlas can't read now stops with a clear refusal naming the journal, not a raw key error (#144).

## 0.1.0.dev763 - 2026-12-25

### Fixed

- Atlas could drop a geometric piece that really overlaps. The check added in dev754 gave an edge between two corners the motion of only one of them when the other sat on the plate's present axis. If the first corner had earlier turned about a different axis, the edge came out tilted. An edge now gets one motion only when it is right for both corners. Edges whose corners have only ever turned about one axis move as before (#145).

## 0.1.0.dev762 - 2026-12-25

### Changed

- A copied or restarted run can now change, add or remove `ATLAS_RESOURCES` without redoing finished steps. The new resource setting is still validated and recorded, applies from the restart onwards, and other audited environment settings (including other `ATLAS_*` settings) still have to match. This also helps saves that were not copied: before, changing `ATLAS_RESOURCES` made Atlas redo their finished steps. (#144)

## 0.1.0.dev761 - 2026-12-25

### Changed

- The heat solver now keeps half of each cell's matrix. These matrices are symmetric, and Atlas used to store both halves. On a saved run with 1,224 thermal cells, the stored matrices take 479 MiB instead of 923 MiB. The heat solve's peak memory fell from 3,634 to 3,188 MiB. Atlas rebuilds a full matrix each time it needs one, by mirroring the kept half. In most cells the two halves differed in the last digit or so, so results can change by rounding. In that run, no cell's temperature changed by more than 5 parts in 10^14. Rebuilding all the matrices once takes 0.1 to 0.2 seconds, and a solve does that five or six times. In one run of each version, the solve took 57.9 seconds before and 64.8 after; most of that difference isn't explained by this change. (#145)

## 0.1.0.dev760 - 2026-12-25

### Changed

- With `conservative-plm-gl3`, temperature now has its own limit. Before, a sharp change in temperature could also hold back how accurately rock was moved, and the other way round. When component masses and `enthalpy_j` are both present, `conservative-plm-gl3` now limits specific enthalpy `h = H / M` in a second pass using the first pass's moved face masses `M_f` instead of sharing one limiter with mass, tracers and material quadrature. It uses `M_f`-weighted recentering when `V_rem = 0`, `M_f` donor remainder bounds, and skips heat rounding when exact cross-multiplied `H_j * M_r == H_r * M_j` holds across the domain. Transit cells still send every field at one volume mixture in the single transit loop and round `H / V` when uniform temperature does not hold. `implicit-upwind`, `conservative-plm` and component-free GL3 are unchanged (#138).

## 0.1.0.dev759 - 2026-12-25

### Fixed

- After you rerun finished intervals under one update, a later update can rerun them again, also when the first restart was interrupted after setting its intervals aside. The second restart used to stop with "mixed history no longer binds its original reviewed change" (#144).
- A later update that reruns interval 1 again passes the profile of the run that made the root, however many updates ago that was. Saved results kept through several updates are read for every one of those builds (#144).
- A restart that stopped partway through a step can be reopened. The step's partial output folder used to stay in place, so the step refused to start again. It is now set aside, as in an ordinary restart (#144).
- A restart that is interrupted after recalculating an interval keeps that interval's saved query results when you reopen it on the same version (#144).
- The closing receipt check of a restart also covers finished intervals that have moved to `CHAIN-JOURNAL.events.jsonl`, so it records the root's identity instead of the current run's (#144).

## 0.1.0.dev758 - 2026-12-25

### Fixed

- A heat step that needs no correction no longer stops with "no admissible inward issue" because a cell ends outside the range of its own old temperature and its neighbours' new ones. Atlas already allowed that for corrected steps. It still counts those cells, and the step must still pass the fixed temperature limits and, when no heat enters or leaves, the energy decay checks (#138).

## 0.1.0.dev757 - 2026-12-25

### Changed

- While a chain runs, `CHAIN-JOURNAL.json` (`atlas.iv1-chain-journal.r7`) now keeps only the two most recent intervals live and appends older finished intervals (`k <= n - 2`, including overlap entries, CHECK3 records and matching `resume.reused` names) once to `CHAIN-JOURNAL.events.jsonl` beside it, pinned by byte length and SHA-256. At completion, pause or stop, Atlas writes the full self-contained `CHAIN-JOURNAL.json` once without the `events` pointer; if the log cannot be read back at exit, it saves the final status and stop reason with the `events` pointer preserved and logs a warning so a later restart still refuses damaged history. Resuming also archives reused intervals through `first_k - 2` once before launching. On synthetic journals matching the `17 KB` header and `3 KB`/step shape, total bytes written fell from `55.37 MB` to `17.71 MB` (`3.13x`) across 20 intervals and from `320.80 MB` to `45.35 MB` (`7.07x`) across 50 intervals, with identical closed journal sizes (`272,899 B` and `656,861 B`). Earlier `r4`–`r6` single-file journals open as before; an Atlas from before `0.1.0.dev757` cannot read or continue an `r7` journal (#144).
- Removed the duplicate unconditional journal save after interval CHECK3 recording in `producer_checks()` and removed per-step journal saves during reuse replay in `run()` and `stage()`.
- Recovery of an interrupted rollback (`DriverHomeAdmission.recover()`) accepts both `r6` and `r7` journals, leaving an `r6` journal's schema unchanged and keeping an `r7` journal's `events` reference untouched without reading, truncating or appending the log.

### Fixed

- If opening, writing, flushing or syncing `CHAIN-JOURNAL.events.jsonl` raises `OSError`, archiving disables itself for the rest of that run, records stay inline in `CHAIN-JOURNAL.json`, and a warning is logged so no data is lost and nothing appends past a partial write.
- Post-launch summary reading in `tools/runs/chain_restart.py` now reads journals via `read_journal()` and catches `ChainStop` so a torn or damaged live log degrades cleanly to the stdout summary instead of aborting.

## 0.1.0.dev756 - 2026-12-25

### Fixed

- Some closed heat steps that still stopped on the rounded energy-decay checks after the second try now finish, and already-passing steps do not change. After adjacent face flips fail only those two checks, Atlas makes one deterministic pass over the remaining opposite-rounding face choices in ascending face order, keeping each flip that stays within cell energy limits and lowers both rounded quadratic energies, then re-checks admissibility once. Adjacent flips also now update their stored reverse choice so flipping a face back preserves exact conservation. No tolerance is relaxed and no extra matrix is built (#138).

## 0.1.0.dev755 - 2026-12-25

### Fixed

- After an update, you can rerun a finished later interval even when the restart discards saved query results. The restart used to stop, because it took the shared interface log's normal growth for damage. It now cuts the log back to its size before that interval and keeps the removed part in the set-aside folder. A restart that was interrupted while setting files aside also no longer meets a name already in use there (#144).

## 0.1.0.dev754 - 2026-12-25

### Fixed

- From the second interval on, Atlas recognises more geometric pieces that only touch, and drops them. This applies where a plate has kept turning about the same axis. In a saved second interval, the corrected check keeps 17,042 of 36,410 pieces, including all 1,216 that hold material. In one matched run of that interval, its main step took 704 seconds instead of 914, and peak memory fell from 5.32 to 4.20 GB. Of 239 saved arrays, 222 were identical. The largest temperature difference was 4.1e-14 K. Volume changed in 14 of 1,216 cells, by at most 6.9e-18 m3, and energy in 65, by at most 3.7e-12 J. The largest relative change, 2.7e-12, was in cells that hold almost nothing (#145).

## 0.1.0.dev753 - 2026-12-25

### Documentation

- Correct when a closed heat step gets its second try. It depends on the last corrected result that Atlas tested, not on why every earlier try failed (#138).

## 0.1.0.dev752 - 2026-12-25

### Fixed

- `conservative-plm` and `conservative-plm-gl3` transport now set aside enough working memory to round very small moved amounts. Results don't change (#144).

## 0.1.0.dev751 - 2026-12-25

### Fixed

- A save named only by its journal now has the same limit on its checkpoint files as a moved save, even when nothing about it has moved: Atlas opens only ordinary files inside the save (#144).

## 0.1.0.dev750 - 2026-12-25

### Fixed

- The saved rounding accounts no longer get longer because of the amounts that `conservative-plm` and `conservative-plm-gl3` transport move. New cell contents are still worked out from the exact amounts and don't change. Only the booked amounts are rounded, each to a power-of-two step of at most 2^-128 of itself, and every balance stays exact. An allowed projection error of exactly zero can now refuse an amount that needs rounding (#144).

## 0.1.0.dev749 - 2026-12-25

### Fixed

- Some closed heat steps that used to stop now finish, and other results do not change. After the first searches fail, a closed step is tried once more if the last corrected result tested passed the exact energy-decay check but failed the rounded and exposed ones. The second try starts from the slower search, holding active cells `ulp(bound) / 16` inside their bounds. It reuses the same matrix and changes no tolerance (#138).

## 0.1.0.dev748 - 2026-12-25

### Fixed

- When a moved or copied save is continued, Atlas opens a checkpoint file only if it is an ordinary file of that save, reached through no link. The first can be in an earlier journal's folder, and each later one must be beside the file that names it. Before, a changed journal could make Atlas read a file elsewhere before refusing it (#144).

## 0.1.0.dev747 - 2026-12-25

### Fixed

- When a save is continued, a checkpoint file that another one names is looked for only in the same folder, and a missing hash is refused. Before, a copied or edited save could name a file in another folder, or leave out the hash that shows a file is the right one (#144).

## 0.1.0.dev746 - 2026-12-25

### Changed

- When the heat matrix is read from disk, the real-memory test for the direct factor also counts the buffer that gathers its blocks. That matters only where building the coarse matrix needs more memory than the solve (#144).
- A save that uses several earlier intervals at once records the newest first, so lists of references it already covers aren't read again (#144).

### Tests

- The material-volume test also shows that rounding to the nearest step would fail the check, and the heat memory test allows for a coarse matrix that needs more memory than the solve (#144).

## 0.1.0.dev745 - 2026-12-25

### Changed

- The checkpoint file a run writes after each step now lists only the files that changed since the one before. The first in each journal folder is still a full list. On a saved two-interval run the eight files take 11.5 KB, down from 71.2 KB, and in that run a further interval added about 3 KB. The amount depends on how many files change, not on how many came before. Saves with full lists open as before (#144).
- Continuing a run now needs every checkpoint file back to the first in its journal folder, not just the last. If one is missing or damaged, the refusal names it (#144).

### Fixed

- A step's checkpoint file is flushed to disk before the journal refers to it, so a power cut is less likely to leave the journal naming a half-written one (#144).

## 0.1.0.dev744 - 2026-12-25

### Fixed

- The saved rounding accounts no longer get longer because of the amounts that `implicit-upwind` transport moves. Each moved amount is rounded to a power-of-two step of at most 2^-128 of itself before it leaves one cell and enters the next. The accounts still balance exactly, and material volume is rounded so that its check needs no tolerance (#144).

### Changed

- A transport step saved part-way by an earlier version is worked out again. Finished intervals open and continue as before (#144).

## 0.1.0.dev743 - 2026-12-25

### Fixed

- Under a real-memory limit, the heat solver now chooses the direct factor only when real memory can hold the factor and the whole solve. It used to subtract working space that was only booked, not held, so it could choose the factor with too little free. On a 1,000-cell grid it asked for 13 MB less than its own estimate of the whole solve (#144).
- `conservative-plm-gl3` takes its sample times and volume tolerance at 80 digits whatever decimal precision the caller has set. The last sample time used the caller's, so the first and last weren't an exact pair (#138).

### Changed

- A save that finds a block in an earlier interval no longer reads that interval's whole list of references again each time (#144).
- `docs/SHARED_ENGINEERING.md` names the functions that now choose the coarse heat solver, and the `0.1.0.dev732` entry no longer says that every belt with an answer solves (#138, #144).

## 0.1.0.dev742 - 2026-12-25

### Fixed

- `docs/DIAGNOSTIC_RESTART.md` now states that a save continued as data always requires a diagnostic profile, that only an upgrade records whether memory and worker admission code could be compared with the earlier run, that the issue record must be `REVIEWED`, and that changes to a checkout's `shared/src` are not detected; internal variable names are removed from the user page (`#144`).
- `tectonics/docs/REGIONAL_MECHANICS_3D.md` no longer attributes the empirical iteration counts, `1e4`/`1e5` inclusion observations and `2e-11` agreement to the `0.1.0.dev697` change notes; it notes they come from unlogged development runs (`#138`).
- `tectonics/docs/how-it-works/06-physical-integration.md` removes references to earlier internal `dev718` checks from the `retained_balance` description (`#144`).
- `tectonics/src/atlas_tectonics/integration/feedback.py` drops `round 2` and `round 3` labels from the `_cached` docstring (`#144`).

### Tests

- `test_finite_finish_record.py` adds a `CancelledError` cancellation test on `PreparedSpatialOwner.transport` confirming reserved bytes remain held while the escaping error is alive and return to the starting balance after dropping it (`#145`).

## 0.1.0.dev741 - 2026-12-25

### Fixed

- SuperLU now stores exactly the entries that the heat solver counted beforehand. It used to merge small columns and store extra zeros, up to 13% on a tiny grid and 0.5% on 1,728 cells, so a large factor could need more memory than was reserved (#144).
- Under a real-memory limit, the heat solver no longer counts unused workspace as memory it can get back. It could pick a factor that went over the limit (#144).

## 0.1.0.dev740 - 2026-12-25

### Fixed

- `docs/SHARED_ENGINEERING.md` indexes `interval_store_set.{SEAL_SCHEMA,contains,saved_ids,_list_ids,give_up_ids}`, `interval_catalog.{RANGE_SCHEMA,References,extended}`, `run_fresh_interval.{_adopted_link,sealed_lineage}`, `thermal._exact`, `save_points.absolute_path`, `conservative-plm-gl3` single-cell `heat_work` + `start_error` booking (`dev727`), the `iv1_chain.transport_method` overlap-resume default caveat, and `hho_k2_finish._booked` vs `mesh_saves.py` (correcting `_Laplacian:231` to `:214`), keeping the `dev739` `factor_entries` note on `diag_pivot_thresh=0.` (`#144`, `#138`).
- `docs/DIAGNOSTIC_RESTART.md` states that a save continued as data always needs a diagnostic profile, that an upgrade records whether memory and worker admission code could be compared with the earlier run, that the issue record must be `REVIEWED`, that changes to a checkout's `shared/src` are not detected, and that restart handles the run's own interface log (`endpoint_checkpoints.py:873-883`) (`#144`, `#145`).
- `tectonics/docs/I04_CAUSAL_START.md` and `tectonics/docs/I04_I05_PORTS.md` drop outdated decision labels and note `dev738`'s `B.commit` + `B.verify_driving` refusal check (`#145`).
- `tectonics/docs/REGIONAL_MECHANICS_3D.md` marks the empirical iteration, inclusion and agreement figures as unlogged development-run values (`#138`).
- `tectonics/docs/how-it-works/06-physical-integration.md` documents `_outward_own`'s unshortened near-zero end (`0 < low < step` / `-step < high < 0`) and cumulative `retained_balance` verdict growth (`7.9`, `49`, `131 KB` at intervals 0–2); `docs/INTERVAL_RESULTS.md` notes the `256 MiB` fallback where `psutil` is absent (`#144`).

## 0.1.0.dev739 - 2026-12-25

### Fixed

- The heat solver now chooses between its two coarse solvers by the memory it needs and the memory free at that moment. It counts the whole factor and the solve that follows. Before, it compared the factor's entries alone with half the memory limit, so it could pick a factor that didn't fit and stop, although the algebraic solver would have finished (#144).
- A factor with more entries than SuperLU's 32-bit counters hold now goes to the algebraic solver (#144).
- A saved heat result opens again after the memory limit has changed. It was refused when the new limit would have led to the other coarse solver (#144).
- An independent check of a restart no longer refuses a save with more than 8,192 snapshots (#141).

### Changed

- SuperLU no longer swaps rows of the coarse heat matrix. The matrix is symmetric positive definite, so elimination is stable without swaps, and swaps could add entries that weren't counted. The solve's own residual limit is unchanged (#144).
- When the heat matrix is on disk, the solver reserves only as much window as the matrix fills, instead of always 64 MiB (#144).

### Tests

- New or stronger tests cover the rounding error kept when a transported cell mixes two inflows, reopening a saved step that a new run would refuse, and the ledger's replay flag (#138, #144).

## 0.1.0.dev738 - 2026-12-25

### Fixed

- `differential_fixtures.py` now exports `SEEDED`, matches `\bRan {expected_count} tests?\b`, and rejects `'skipped='` in `assert_seeded_run` stderr; all five seeded test modules import `SEEDED` from it instead of duplicating the definition (`#141`).
- `test_finite_finish_record.py` adds `CancelledError` failure tests on `finish_record` and on `PreparedSpatialOwner.finish` (including `finish_proposal`, for direct and compact proposals) confirming reserved bytes return to the starting balance after dropping the escaping error (`#145`).
- `test_regional_solver_selection3d.py` adds a positive `evolution.prepare(mechanics_method='multigrid', pressure_space='q1-p0')` check, and `test_regional_multigrid3d.py` asserts exact equality with `multigrid3d.CELL_PRESSURE_SCHUR` (`#138`).
- `test_i04_feedback.py` removes stale design-note labels from its docstring and exercises `B.commit` plus `B.verify_driving` refusal (`STALE`, `'endpoint'`) on an interval solved without its parent (`#144`).
- `test_i03_transfer.py` checks `i03-overlap-rows` peak reservations against row, deformed/sweep and pair counts, checks `T._restored_step` matches the `i03-sphere-step` peak, and runs tight-budget (`limit - 1` refusal and exact `limit` success with `reserved_bytes == 0`) checks on a mesh motion and on `T._restored_step` (`#141`).
- `docs/SHARED_ENGINEERING.md` updates the `differential_fixtures.py` row to document `SEEDED`, the `'skipped='` check, and which test modules call `assert_seeded_run`.

## 0.1.0.dev737 - 2026-12-25

### Fixed

- A run stopped partway through an interval can now continue after an update without `--keeps-json`. Atlas cuts its own interface log back to the last finished step and sets the rest aside. Before, the restart was refused because the log had grown (#145).
- A run can now continue when the last write to its own interface log was cut off. The next step already trims the unfinished part when it opens that log (other interface logs are only counted and left untouched), but the restart refused first (#145).

### Removed

- The restart no longer reads the whole of its own interface log. The next step already checks every record in it (#145).

## 0.1.0.dev736 - 2026-12-25

### Fixed

- The heat solver now counts the exact size of its coarse factor before SuperLU claims any memory. The old estimate was up to five times too low on large 3D grids, so a run could pass its memory limit partway through a step. A factor too big for half the memory limit now goes to the algebraic solver from the start (#144).
- The heat step's slower search no longer refuses when only rounding puts a cell past its temperature limit (#144).

### Changed

- The coarse heat matrix is factored in the order that its faces already have, not in one that SuperLU works out. Whole heat solves on test grids give identical temperatures and heat flows (#144).

### Performance

- Conduction on patches works out each column's heat capacity once, and skips a reference column it didn't use (#144).

## 0.1.0.dev735 - 2026-12-25

### Fixed

- `transfer._motion_rows` resizes its row lease to `ROW_BYTES * (len(area) + len(retained))` before building filtered overlap lists on sweep repair, then drops `retained` and shrinks back to `ROW_BYTES * len(area)` (`#141`).
- `support.completed_rows` charges appended `added[key]` polygon slots and `cell_cache` entries (plus cell bytes only when no outer `_GeometryArena` is active; production always runs inside a geometry arena at `transfer.py:3192,3327` that already books those cells, so the new lease adds `896` bytes on one test case rather than the `43,380` bytes seen in a direct call without an arena) via a scoped `_GrowingLease` reusing `_cell_bytes`, releasing automatically when the temporary index closes (`#141`).
- `family._radial_column` uses `zip(..., strict=True)` on all three paired sequences; `family._starting_family` report emits `ocean_sublayers` only when at least one oceanic column is present; documented thin-crust assumption and two-pass Jacobi alternating-mode behaviour in `family._oceanic_sublayers` (`#138`).
- `ports.material_trace_support` and `feedback.solve_at` test `is None` instead of truthiness for `base` and `price` (`#144`).
- `chain_restart.py` documents that `has_pkg_change` hashes `package_root` only (sibling `shared/src` is outside `tree_digest` / `reuse.py`; `#144`).
- `historical_input_contract.load` now accepts a catalogue path lexically inside either `Path(os.path.abspath(save_root))` or `Path(save_root).resolve()` (short-circuiting before `.resolve()` on the normal path) so a save folder given by its 8.3 short name opens cleanly with a long-name catalogue path; a save folder below a junction is supported while a save folder that is itself a junction stays refused (`#144`).
- `test_selective_bounds_reader.py` adds `else: self.fail(...)` on both escaping-error checks so a swallowed exception cannot silently pass (`#145`).

### Performance

- `feedback.coupled_interval` passes the `TraceSupport` built in `solve_at(..., _with_support=True)` through to `_finish`, avoiding a duplicate `P.trace_support(state.network)` build per converged interval while keeping `solve_at`'s default 4-tuple return unchanged (`#144`).
- `feedback._history` returns the index of the first coupled commit, and `step` / `verify_driving` / `_cached` share one `ledger.chain()` lookup and one `_history` prefix scan per top-level verification instead of `O(N^2)` prefix scans and `O(N)` chain reads; `_cached` retains per-commit trust, canonical-text and endpoint checks (`#145`).
- `transport3d.PreparedRegionalTransport3D` drops the retained sparse incidence matrix `self._B` after factoring `lap` and computes `-np.diff(potential, axis=axis)` per axis in `project_velocity` with identical operation order (`#138`).
- `multigrid3d.MultigridStokes` replaces `conservative3d.cell_coefficients` (`np.r_`) with in-place `pq[:, :-1] += pressure[g.np:]` in `apply()` and a reusable `self._cell_buf` (counted in `structure_bytes()`) in `_mass_solve()`, removes the unused `conservative3d` import, and notes that the float64 Schur subtraction is preconditioner-only (`#138`).

### Notes

- Closed prior to `dev735`: `feedback.py:804` discarded `declared_driving()` (`dev725`), `feedback.py:434` `_replay` rename (`dev727`), `runtime_spatial_fixture.py:57` required `measure_policy` (`dev727`), `chain_restart.py` `resume-aside-N` superseded by `aN` (`dev716`). Verified not defects / retained as-is: `feedback.py:221,223` (non-empty upstream constructors), `ports.py:217-229` (`trace_support:185` and `material_trace_segments:1292` guarantee >= 1 segment per edge), `differential_geometry.py:6074,6093` (disclosed rounding; `dual_geometry.py` unchanged here), `fresh_interval_driver.py:538` (legacy pre-exterior-owner root only), `overlap_reader.py:140-147` (internal launcher-written spec), and `select_budget(None)` in six modules (four — `subduction.py`, `finite_stock_inventory.py`, `planar_exchange.py`, `materials.py` — cap their default at `128 MiB`, not `256 MiB`, while keeping those defaults is fine).

## 0.1.0.dev734 - 2026-12-25

### Fixed

- `joined_consumer.finish` now gives `LIVE_SPATIAL._Object` its own un-entered `ExitStack` on the `prepacked` compact fast path and closes it only on success, matching `LIVE_SPATIAL.access` so an exception raised after field access keeps child field refs and the parent `spatial_graph` charged and open while the failing frame holds them (`#145`).
- `live_spatial_patch._Object.__getitem__`, `live_spatial_patch._TransportObject.__getitem__`, and `spatial_validation_patch._Object.__getitem__` now register child field refs with `self.stack.enter_context(child)` instead of `self.stack.callback(child.close)` so an `ExitStack` failure path calls `RecordRef.__exit__` (`_retire()`) rather than bypassing `_retire()` via `Owned.close()` (`#145`).
- `live_spatial_patch` switches `ReceiptSpan._ensure_spans`, `ReceiptSpan.surface_fields`, `ReceiptSpan.materialize`, `shared_read`, and `cells_only` from `@contextmanager workspace(...)` / `Scratch` to `_workspace(..., 'record-workspace')`, keeping those decoded record and span leases charged on the escaping exception until it is dropped instead of releasing them when the generator frame closes (`#145`).
- `historical_input_contract.load` drops the `\\`/`//` rejection and checks lexical containment against `os.path.abspath(save_root)` before calling `_ordinary(save_root, directory=True)` (keeping the resolved containment check afterwards), so saves accessed below a junction, 8.3 short names, or UNC shares open cleanly while escaped paths stay refused unprobed (`#144`).
- `run_fresh_interval.review_approval` now requires a `diagnosis` dict carrying a valid `sha256` with a named `FreshRefused` error at adoption time, preserving the removal of duplicate `sealed_lineage` approval re-reads from `dev730` (`#144`).
- `reopen_fresh_restart.restore_retained_interval` moves the `active = IC._read_catalog_image(catalog)[1]` read inside the existing `retained-catalog-restoration` reservation after `del raw`, eliminating the brief unbooked catalogue-sized read while keeping the removed double-booking (`#144`).

### Notes

- Clarifies `0.1.0.dev720` outward torque rounding (`differential_pressure.py:463,490`, `wall_measures._outward_own`): equal endpoints stay exact, a near-zero end (`0 < low < step` or `-step < high < 0`) stays unshortened while the opposite end rounds outwards, `:463` passes no `width` cap, and `:490` keeps `(0, q)` unshortened when rounding would exceed `width` (`#144`).
- `exact_torque_bounds` and `exact_total_torque_error_bounds_n_m` stay in `atlas.differential-pressure-forcing.v1` pending owner confirmation on certified-record retention (`#144`).
- Clarifies `0.1.0.dev730` (`sealed_lineage`): the repeatable saving is removing the 2 approval reads per review-adopted parent (and their memory), not a wall-time speedup (which did not repeat on re-measurement).
- Earlier items already resolved: `resources.py:8` (unused `ExitStack`) in `0.1.0.dev725` and `joined_consumer.py:330` (`_measure_policy is not None`) in `0.1.0.dev727`; `resources.py:170` (`except ModuleNotFoundError:`) was left unchanged here.

## 0.1.0.dev733 - 2026-12-25

### Fixed

- A run no longer stops with "no admissible inward issue" when the search for the cells to hold at a temperature limit repeats itself. In a third interval, six tiny cells swapped between their lower and upper limits for ever. The heat step now finishes with a slower search that always ends. It also covers an isolated group whose cells are all at a limit. Steps that already finished give the same results (#144, #145).

## 0.1.0.dev732 - 2026-12-25

### Fixed

- Most belts that move very slowly, or that are compressed, are no longer refused. Of 2,870 test belts, 2,786 now solve, up from 1,687. Belts that already solved change by at most 2 parts in 10^11. The solver's search went past the stress where creep is fastest, and it couldn't settle where one floating-point step of the stress changes the rate by more than the tolerance. The 84 belts still refused have two columns under compression. For 50, several stresses might fit. For 34 the search doesn't settle; in the examples checked, the strength jumps past the one they need. Whether each has a physical answer isn't settled (#138).

### Changed

- The heat solver books its coarse factor from the size estimate that chose the solver, not from a second one (#144).
- The dev731 change to the volume check also covers `conservative-plm` (#138).

### Performance

- Conduction no longer works out reference columns in two more places where it already has the physical ones (#144).

## 0.1.0.dev731 - 2026-12-25

### Fixed

- A run no longer stops in its third interval because the heat step set aside too little memory for its coarse matrix. SuperLU, the library that factors it, claims 720 bytes for each entry in the matrix at the start. Atlas had set aside 128 for the whole step, and its safety margin hid the difference until the matrix grew. The heat solver now uses the rule that the regional solvers already had, for both of its SuperLU calls. Results don't change (#144, #145).
- `conservative-plm-gl3` now takes its volume check on each face from the run's own `max_relative_rebase`, which says how far two calculations of the same volume may differ. The fixed 0.1% is gone. The standard cases set 0.1%, so their results don't change (#138).
- Each interval added to a run books 20 bytes less for its place in the lists. The old figure drifted slowly above a full count (#144).

### Performance

- Conduction no longer works out the reference columns of a contact when it already has the physical ones (#144).

## 0.1.0.dev730 - 2026-12-25

### Fixed

- `historical_input_contract.load` now rejects UNC/extended-length leading slashes (`\\`, `//`), colons after `rel.drive` (NTFS alternate data streams and POSIX colons), and `..` components, and checks lexical `(root/rel).is_relative_to(root)` before calling `_ordinary(root/rel)` so escaped paths fail without probing shares or external drives (`#144`).
- `reopen_fresh_restart.producer_inputs` now reads pinned runner and sealed records with `limit=RO.MAX_RECEIPT` (`64 MiB`) instead of `RUN.MAX_CONFIG` (`8 MiB`), covering long-run v1 or gappy sealed entries while range-format serialization stays with `interval_catalog.py` (`#144`).
- `interval_result.export` now describes `RESOURCE_LIMIT` accurately as free memory less the reserve (or what `ATLAS_RESOURCES` allows when set), or 256 MiB where `psutil` is not installed (`#144`).
- `thermal._certified` now converts `bool` to `int` on `replay=True` for `temperature_allowance_k` and `duration_s` as well as `difference_bounds_k` (restoring pre-`dev728` save compatibility), and formats mismatched `duration_s` with `%s` so `duration_s: "1e400"` raises `ThermalRefused` instead of raw `OverflowError` (`#144`).

### Changed

- Renamed `HistoricalInputs.relative_path` to `path_as_given` (zero callers in repository) since moved saves store an absolute path (`#144`).

### Removed

- `run_fresh_interval._read_record` no longer re-encodes `canonical(value) == raw` on Atlas-written durable records, keeping schema checks and callers' `expected_sha256` pins. Human-written `review_approval` retains its canonical-encoding check (`#144`).
- `reopen_fresh_restart.producer_inputs` drops `canonical=F.canonical` on pinned runner and sealed records, and `adopt()` S-4 replay hashes the file on disk via `RUN.file_hash(path)` instead of relying on `read_record` proving canonical bytes (`#144`).
- `run_fresh_interval._adopted_link` no longer re-reads or re-validates `review_approval` on already-adopted records inside `sealed_lineage` (verified at adoption in `adoption_inputs`), carrying `review_approval_sha256` forward and dropping the unread `diagnosis_sha256` field (`#144`).
- `reopen_fresh_restart.validate_producer_receipt` removes dead write-only `expected['lineage']` (`#144`).
- `reopen_fresh_restart.restore_retained_interval` extracts `history.schema`, drops `raw`/`history`/`archived_entry`, and releases `retained-catalog-restoration` (`20 * size + 65536`) before `IntervalStoreSet.open_catalog` books `catalog-read`, halving peak overlapping logical reservation (`#144`).
- Removed `thermal._EXPONENT_ESC`, its `'\\u' in text` scan, and the unreachable non-finite float check and `OverflowError` wrapper in `thermal._exact` introduced in `dev728` (`json.dumps` never escapes `e`/`E` and `_certificate_text` uses `allow_nan=False`; `#144`).

### Notes

- Verified not defects at `run_fresh_interval.py:595` and `reopen_fresh_restart.py:617-619`: `runner(1)` has no `parent_adopted_sha256` (`lineage=None`) and `root_anchor` authenticates `verdict(0)`/`adopted(0)`, while missing `transport_method` in `producer['root']` identifies pre-`dev707` `'implicit-upwind'` roots.
- Correction to `0.1.0.dev728` notes: `_EXPONENT_ESC` is not a defect because `conduction.certificate` comes from `json.dumps(..., allow_nan=False)`, which never escapes ASCII `e`/`E` or digits.

## 0.1.0.dev729 - 2026-12-25

### Fixed

- `conservative-plm-gl3` measures the flow through a face at three times in a step. When a moving cut enters or leaves the face during the step, that can miss it. In a test case the volume came out 24% too high. A face whose volume is more than 0.1% beyond its limits is now measured again over 4, then 16, shorter parts of the step. In that test case the volume is then right to within 0.0001%. In a saved run, two of 638 faces that seemed to have no flow now get second-order transport, and the rest don't change. A face that still disagrees falls back to first order and is counted (#138).
- The lists of saved block ids no longer take more than half of the free memory. With less than 512 MB free they could take more, up to all of it (#144).
- A store opened for reading only gives the right error when memory runs out during a save. It used to stop with an `AttributeError` (#144).
- When adding an interval to a run fails, its seal no longer stays behind in the list of the intervals that are saved (#144).
- Transferring an older spatial owner that has no volume limits is refused with a clear message, not a `KeyError` (#138).

### Performance

- Adding an interval to a run no longer counts the memory of the whole list of intervals. It counts the new entry only: 0.02 ms instead of 154 ms with 10,000 intervals (#144).
- Looking up a saved block in an earlier interval no longer checks that file twice: about 0.03 ms instead of 0.16 ms. Neither does listing its ids (#144).
- The SHA-256 that seals an interval is worked out one earlier interval at a time. With 10,000 earlier intervals that needs 16 KB instead of 3.1 MB. The SHA-256 is the same (#144).
- Opening a run saved before dev717 no longer checks every reference again: 0.34 s instead of 0.72 s for 1,000 intervals (#144).
- Conduction works out the contacts between faces once, not twice, when a piece has several patches (#144).

### Removed

- `flux_mismatch_count` and `flux_mismatch_volume_share` from the report of `conservative-plm-gl3`. Nearly every face they counted was off by rounding only, and the others are now measured again. This changes the identity of that unreleased method's reports (#138).

## 0.1.0.dev728 - 2026-12-25

### Fixed

- `thermal._EXPONENT_ESC` now matches JSON unicode-escaped exponents (`\u0045` and `\u0065`) when `\u` appears in the omission certificate text, and `_omission_bytes` prices each exponent from `LATERAL_POLICY['input_bits']` instead of a literal `4096` (`#144`).
- `thermal._exact` now refuses `bool` and non-finite `float` values (`inf`, `-inf`, `nan`) with `LateralRefused` instead of converting booleans to `0`/`1` or raising raw `OverflowError`, and returns existing `Fraction` instances directly. `thermal._certified` still converts `bool` entries in `difference_bounds_k` to `0`/`1` when `replay=True` so pre-`dev706` saves remain readable (`#144`).
- Added the missing `import unittest.mock` in `tectonics/tests/integration/test_i05_properties.py` so the standalone module runs cleanly (missed in `dev726`).

### Performance

- `thermal._omission_bytes` stops scanning exponents via `itertools.islice(..., count+3)` once the cap is reached, while keeping the single-char `_EXPONENT` fast path whenever `\u` is absent from the text (`#144`).
- `thermal._certified` parses the single window's `duration_s` once and passes the `Fraction` to `lateral_admission` instead of parsing it twice (`#144`).

### Removed

- Removed internal `type(...) is not list` checks from `LateralNetwork.__init__` (keeping the non-empty check) and dropped the redundant `list(capacities)` copy in `_omission_network` (`#144`).

### Notes

- Notes on `dev726`: in `heat_cold_patch.owned_plan_bytes`, single-pass doubling growth can raise the minimum tight-budget cap by up to `61,438 B` (and traced peak can exceed booking by `~8 KiB` below the `64 KiB` flush or up to `137 KiB` for a single `65 KB` string); in `properties._half_rises`, `[50, 0]` at `k = 0` is physically exact because the non-conducting layer takes the full temperature drop continuously (`k = 2 -> [50, 60]`, `1e-3 -> [50, 0.18]`, `1e-12 -> [50, 1.8e-10]`, `0 -> [50, 0]`).

## 0.1.0.dev727 - 2026-12-25

### Fixed

- Preparing a transport step reserves less memory. The tables that put its cells in order were counted at 41 KB a cell and use 1.9 KB at most. On 20,000 cells the second-order methods now reserve 66,134 bytes a cell to prepare instead of 85,590, and `implicit-upwind` 11,073 instead of 30,529. They use about 4,000 and 2,200. Results don't change (#138).
- `conservative-plm-gl3` no longer keeps working memory reserved for every cell that sends heat. It reserves enough for one cell, plus the rounding errors it keeps: 173 bytes a cell instead of 2,618 (#138).
- `conservative-plm-gl3` compares a face's volume with its limits to 60 digits. Before, both were rounded to 16 digits, so a face just outside its limits could be missed. This affects a count in the report only (#138).
- A conduction step that names both face nodes and patch nodes is refused. The face nodes used to be ignored. Steps already saved that way still open (#144).
- Plastic history increments with the wrong number of layers are refused. The extra layers used to be dropped (#144).
- A belt that fails while it is being built gives its memory back at once. Without a given limit, it uses the computer's own limit, not a fixed 256 MB (#144).
- A continued run also keeps its earlier `NUMEXPR_NUM_THREADS` when the new launch doesn't set it. Resume no longer takes a folder named `a0` or `a01` for one of its own (#144).

### Removed

- The transport owner always has its volume limits (`measure_policy`), so they are now a required argument. The branches for an owner without them are gone (#144).
- The `t_mean` entry in the report of `conservative-plm-gl3`, which nothing read. This changes the identity of that unreleased method's reports, not its results (#138).

### Changed

- `advance_moving` and `coupled_interval` take `_replay`, not `replay`: it is only for rebuilding a saved step (#144).
- The first estimate of a belt's strain rate is used exactly as given, not rounded through a logarithm. In two test files the answers differ by up to 1.5e-14 of their value. The solver's own tolerance is 2e-11 (#138).

## 0.1.0.dev726 - 2026-12-25

### Fixed

- Infinite sublayer thickness in `properties._half_rises` is now treated as non-conducting instead of raising `OverflowError` in `as_integer_ratio()` (`#138`).
- `properties._strength_rows` and `strength_port` now use `zip(..., strict=True)` so a mismatched `kappa` length raises `ValueError` instead of truncating silently (`#138`).
- `P26ReceivingCapture.certification` again checks `len(native_raw) <= limits['max_store_bytes']` before creating `receiving-certification/`, and removes the partial folder if a subsequent stream write fails or exceeds `max_store_bytes` (`#141`).
- `_Laplacian._refactor` now books transient workspace from the active slice's row nonzeros instead of the full matrix (`19,360 B` vs `320,032 B` for 10 active cells in a 1,000-cell chain, `-94.0%`), reusing `np.flatnonzero(on)` (`#139`).
- Regional 3D `execution3d._selection` and `PreparedRegionalStokes3D` now refuse unknown `pressure_space` values other than `'q1'` and `'q1-p0'` with `TectonicsError` (`#138`).

### Performance

- `strength_port` reuses the piece's `_strength_rows` result for every patch when `equal` is true (`72 -> 36` calls per call on the 36-piece fixture, `2.38 -> 1.90 ms`, identical `port_id`) (`#138`).
- `selection._Rolling` caches `RG.setting(machine)` once when `_open()` admits a launch and reuses it in `_adapt()` (`51 -> 1` calls across 1 open + 50 adapts, `2.08 -> 1.06 ms`) (`#139`).
- `heat_cold_patch.owned_plan_bytes` encodes the plan in one `iterencode` pass using a resizable lease (returning the single chunk directly at `<= 64 KiB`). On an 8.9 KiB plan: `2 -> 1` passes, `8.41 -> 4.44 ms`, peak budget `87,464 -> 74,452 B`; on a 1.29 MiB plan: `2 -> 1` passes, `829.9 -> 437.6 ms`, identical SHA-256 (`#141`).
- Removed the post-solver `g.is_finite` check after exact 288-bit `mpfr_lu.solve` in `hho_k2_finish._Laplacian.solve`, keeping the float Cholesky fallback check (`#139`).

### Tests

- Added focused regressions in `test_i05_properties.py`, `test_dynamic_resource_adaptation.py`, `test_resources_gate_launch_width.py`, `test_heat_inward_finish.py` and `test_regional_solver_selection3d.py`.

## 0.1.0.dev725 - 2026-12-25

### Fixed

- The opt-in second-order transport methods, `conservative-plm` and `conservative-plm-gl3`, reserved 16 times the size of every exact number they hold. They now reserve twice its size, which still covers what was measured. A `conservative-plm-gl3` step on 20,000 cells reserves 26,607 bytes a cell instead of 66,415, and uses about 1,700. The gain is smaller with more materials (146,759 instead of 171,023 with five). Preparing the step still reserves more than the step does. Results don't change (#138).

### Performance

- The belt-strength solve starts from the answer it already has at the average rate, and doesn't work it out again. In two test files that is 12,300 column solves instead of 16,676, and 6.3 s instead of 8.3 s. Results can differ in the last digits, by up to 3.0e-15 of their value in those tests. The solver's own tolerance is 2e-11 (#138).
- The SHA-256 of intervals waiting to join a run is about eight times faster to work out: 0.004 s instead of 0.035 s for 20,000 intervals. dev723 had made it slower. The SHA-256 is the same (#144).
- Pressure solves work out one set of weights once, not twice. Saving a prepared interval no longer works out two SHA-256s that nothing used, and replaying a coupled interval no longer reads its driving record an extra time. Results don't change (#138, #144).

### Tests

- Two new tests: uneven heat in `conservative-plm-gl3`, where the rounding correction matters, and adding two intervals through one open store in both catalogue formats (#138, #144).

## 0.1.0.dev724 - 2026-12-25

### Fixed

- **A transport or finish step that fails or is cancelled no longer leaves memory reserved.** The memory is still counted while the error is held, because the failed code still has the data. It is given back when the error is dropped. In one test, a transport step stopped in the solver used to leave 44 MB reserved for good (`live_spatial_patch.py:486,705` switched from `@contextmanager workspace(...)` to `_workspace(..., 'record-workspace')`; sibling sites followed in `0.1.0.dev734`) (#145).
- After such a failure, a record opened for the step is closed at once. Before, it could stay marked as open. Steps that succeed, and their results, don't change (#145).

## 0.1.0.dev723 - 2026-12-25

### Fixed

- **A run's historical-inputs file must again be inside its workspace.** dev721 let any run profile name that file by any path. Now only a moved save can use a full path, and the file must be inside that save (#144).
- A finished interval file is now checked without writing out every earlier interval it depends on. dev722 stopped one such list, but the check still built another to work out the file's SHA-256. The SHA-256 is the same (#144).
- A run with the older catalogue format can again add two intervals through one open store. dev722 stopped the second one. Atlas itself opens the store again for each interval, so its own runs weren't affected (#144).
- If memory is too short to list earlier intervals' blocks, Atlas no longer keeps an empty entry for each interval (#144).
- When a declared list of heat limits has one that is too small and a later one that can't be read, the message again names the one that is too small. dev722 reported the unreadable one (#144).
- The boundary-force calculation lets go of the previous pass's strengths before it starts the next (#144).

### Performance

- The check before each interval no longer works out the SHA-256 of the starting state's record when nothing uses it, and a check of the first interval no longer encodes that record again (#144).

## 0.1.0.dev722 - 2026-12-25

### Fixed

- **Coupled steps, ledger steps and exports without a budget no longer use more memory than is free.** Since dev714 they were always allowed at least 256 MiB, even when less was free above the 2 GiB Atlas leaves for the machine. They now get what is free. If nothing is, they stop with a message. Where `ATLAS_RESOURCES` sets the memory, they use what it says. Other calculations without a budget still get 256 MiB (#144).
- Saving an interval now also counts what Atlas keeps for each earlier file while it looks for blocks that were already saved: 2 KiB a file, as well as the ids. In a run with many small intervals, that was most of the memory used (#144).
- Checking a finished interval file before it joins the run no longer turns the ranges of earlier intervals it depends on into a full list and back (#144).
- A pressure result saved partway through an interval by dev719 or earlier keeps its long torque ranges when the interval is resumed. New ones are rounded. The dev720 entry didn't say so (#144).

### Performance

- Leaving out sideways heat reads the starting temperatures and the declared limits once, not two or three times. The boundary-force calculation builds its table of boundary edges once per `_solve_at` (with `_finish` rebuilding it once more per interval until `0.1.0.dev735` passed `_with_support=True`), and works out each solve's memory once. The check before each interval no longer encodes four records again just to get their SHA-256. Results don't change (#144).

## 0.1.0.dev721 - 2026-12-25

### Fixed

- **A finished interval run can be extended after updating Atlas.** `chain_restart.py --extend-to` refused a finished save on a newer version, or on a checkout, unless you still had the old package and a reviewed record of every changed file. An unfinished save could already continue. Now both can: the finished intervals stay as they are, and the new ones run on the new version. The journal records the update and marks the run as diagnostic. A finished save on a checkout of the same version can be extended too. That isn't an update, so none is recorded, and Atlas doesn't check whether the checkout's shared code has changed (#144).
- **A moved save that carries its own package can continue on another copy of Atlas.** Atlas noted the full path of the save's historical-inputs file, then refused to read it because the path wasn't relative (#144).
- **A continued save keeps its own thread counts.** Queue launches record one maths thread per process (`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, `MKL_NUM_THREADS` = `1`), whereas non-queue launches leave them unset. Continuing a queued run outside the queue stopped, because the new launch didn't name those settings (#144).

## 0.1.0.dev720 - 2026-12-25

### Fixed

- **Saved torque ranges are rounded, so they no longer grow long.** After the second interval of a real run, each end of the wall torque range took about 202,000 bits, the longest numbers in the certified force record. They are now rounded outwards when saved, by less than 1 part in 2^126 of the range's own width, so the true torque stays inside. The torques and error limits the solver uses don't change. A range stays as it was if both ends are equal, or if rounding would take it over its limit or an end past zero (#144).

## 0.1.0.dev719 - 2026-12-25

### Removed

- **The older way of choosing cell volumes, whose exact numbers grew with every interval.** Atlas used it only for a world with no separate record of material volume. Every interval run has kept that record since it was first published, so no run could reach the older code. Interval runs already use the route whose numbers stay short, so their results don't change (#144).

## 0.1.0.dev718 - 2026-12-25

### Performance

- **The check before each interval no longer rereads every earlier interval.** From the third interval on, Atlas read every earlier interval's records again and kept them all in memory, once before calculating and again in the check afterwards. Each interval passed this check when the next one started, so Atlas now reads only the previous interval's records and the starting state's run record. With 500 made-up intervals that each depend on all earlier ones, one check went from 7.3 s and 160 MB to 0.02 s and 0.4 MB. The first two intervals work as before (#144).
- Each interval's run record now links to the starting state and the previous interval, not to every interval between them. Records from older versions still work.

## 0.1.0.dev717 - 2026-12-25

### Fixed

- **A save can now follow more than about 14,700 earlier intervals.** The last record in each interval's file listed every earlier interval it depends on, with a 64-character identity each, and a record can't pass 1 MiB. It now lists them as ranges, as the run's catalogue has done since dev704, and the catalogue holds the identities. On made-up histories of small intervals, saving and reopening worked after 14,700 and 20,000 intervals. Other steps of a run still slow down and use more memory as it gets longer, so this alone doesn't make a run that long possible (#144).
- Files sealed by older versions still open, and one that was waiting to be adopted still can be. If a run's intervals depend on earlier ones with many gaps, the list is longer: with a gap after every one, the limit is near 145,000 intervals.
- Exporting a result no longer refuses a run or adoption record over 1 MiB. A run record passes that near 3,000 intervals.

## 0.1.0.dev716 - 2026-12-25

### Fixed

- **Exporting an interval's result no longer stops near 9,000 intervals.** The exporter had a fixed 256 MiB to read with, and opening a long run's catalogue needs more. It now uses the memory `ATLAS_RESOURCES` allows: by default, the machine's free memory less 2 GiB. It still has 256 MiB where the optional `psutil` package isn't installed. With `psutil` installed, the export also says when the `ATLAS_RESOURCES` value isn't valid (#144).
- **Atlas can run and restart from a deeper Windows folder.** A saved geometry file was first written under a temporary name longer than its own, and a restart moved leftovers into a folder with a long name, `resume-aside-1`. Both names are now short. The longest path a run needs is 100 characters below the Atlas home, down from 112, the same as the bundled Python needs. So a home of up to 158 characters works without Windows' long-path setting, up from 146 (#144).
- A restart's leftovers now go into `a1`, `a2` and so on in the Atlas home. Folders named `resume-aside-1` by older versions stay where they are, and a restart that was already using one still finds it. Saved files keep their names.

## 0.1.0.dev715 - 2026-12-24

### Changed

- **Saving an interval in a long run spends less time looking back at earlier intervals.** Atlas checks whether each new block was already saved. It used to search each earlier interval's list in turn. It now merges those lists into one sorted list, once per save. Before finishing a save, it also used to open the earlier files it depends on twice more, just to check them. Those checks are gone. With 300 earlier intervals of about 3,800 blocks each, adding 3,800 new blocks took 0.35 s instead of 3.2 to 3.6 s, and finishing the save took about 0.1 s instead of 0.7 to 0.9 s. Listing the earlier files' ids still takes time that grows with the run (#144).
- Saved files and catalogues are identical to those of the old code. If there isn't enough memory for the merged list, Atlas searches each interval's own list, or the file itself, as before. The lists now use the run's own memory budget, not the fixed 256 MiB kept for reused data. If the save itself needs that memory, the lists give it back and Atlas asks the files. Asking a file about a saved record no longer reads the record, which needed 8 MiB each time and kept up to 4 MiB of records for each open file. So a save can finish with less free memory than before, though much more slowly: with 300 earlier intervals, whole saves finished with 45 to 70 MB free, where the old code ran out.
- If an earlier interval's file is deleted while a new one is being saved, the new interval is still added, and Atlas reports the missing file when the run is next opened. The run can't be opened until the file is restored.

## 0.1.0.dev714 - 2026-12-24

### Fixed

- **The older boundary-force calculation now counts its memory before using it.** Since dev711 it has had no limit on boundary edges, and nothing counted the memory it used. It now books memory for the whole mesh and the boundary before the large tables are built: the material trace, layer columns, strength rows, belt columns and responses, and the plate matrices. If the budget is too small, it stops with a memory error, and what it had booked is given back once that error has been handled. In every small and medium test world tried, real memory stayed below the booking, and the results were identical. No Earth-scale world was run (#144).
- An interval no longer keeps the last belt tables while it builds the next ones. At 8 belt rows on a small test world, the `dev714` release record reports real peak memory falling from 17.7 to 12.4 MB (no raw 17.7 MB baseline log is retained in the repository).
- `coupled_interval`, `step` and `verify_driving` accept a `budget`. Without one, they now use the memory `ATLAS_RESOURCES` allows: by default, the machine's free memory less 2 GiB. Before, the mesh step inside an interval had a fixed 256 MiB, which would have stopped a case of about 6,000 material patches (extrapolated from a local advance run; a separate check refused at 6,576 patches). A saved history opened without a budget now works the same way. The result they return isn't counted. Interval runs don't use this calculation.
- The 256 MiB still applies where the optional `psutil` package isn't installed, because Atlas can't read the free memory without it. To lift it there, install the `acceptance` extra or pass a `budget`. With `psutil` installed, an `ATLAS_RESOURCES` value that isn't valid now stops these calls with a message; before, they ignored it.

## 0.1.0.dev713 - 2026-12-24

### Fixed

- **Exact cell volumes and stocks no longer get much wider with every interval.** Atlas measures how much crosses each moving face as a certified range, then picks exact volumes inside those ranges. Most ranges were saved without rounding, some with over 90,000 bits. The picks inherited that, and each interval starts from the last one's picks. In one saved run, the widest end volume went from 8,446 to 225,177 bits in one interval. Atlas can't save a number over 8,388,608 bits. Each range is now rounded outwards when it is measured, by at most 2^-127 of its own width, so it still contains the true value. The volume error carried between intervals is rounded the same way. A carried start volume is rounded down by less than 2^-128 of its own certified range, and a cell's proven minimum volume by less than 2^-128 of itself. How Atlas picks volumes doesn't change, and every balance is still exact. On that interval's saved input, no volume moved by more than 3e-39 m³, the same cells emptied, and picking took 11 to 15 s instead of 29 s (two runs of the new code, one of the old) (#144).
- The save format hasn't changed. A finite stock that is already wide in an old save keeps its width.
- Fixed a memory test for closing a saved graph. It failed when Python hadn't yet freed an earlier copy.
- The older closure route, which interval runs don't use, carries each cell's exact volume, so its numbers still grow.

## 0.1.0.dev712 - 2026-12-24

### Fixed

- **Restarting a run on a changed package could fail when the Atlas home was in a deep Windows folder.** The restart kept a copy and a diff of each changed file inside the package's full folder structure, up to 124 characters below the home. With homes deeper than 134 characters, that could pass Windows' 260-character limit and the restart was refused. The copies and diffs now sit in one folder each, numbered, at most 88 characters below the home with today's file names. The restart record still gives each file's full package path. A list of files that the restart writes while it sets finished work aside also has a shorter name: 61 characters below the home, not 109. A restart that also sets aside earlier geometry results still needs about 112, so keep the home to 146 characters or fewer (`0.1.0.dev716` replaced `resume-aside-N` with `aN`, raising the ceiling to 158; note `a10+` or legacy `resume-aside-10+` adds one character). Restarts already prepared aren't affected (#144).

## 0.1.0.dev711 - 2026-12-24

### Fixed

- **The older boundary-force calculation no longer refuses more than 524,288 boundary edges or material segments.** The limit was a fixed count. It protected little: material segments were counted only after they had all been built, and the larger layer columns weren't counted at all. These lists still aren't counted against a memory budget, so a very large case can run out of memory. Mesh limits elsewhere still apply. Results and saved histories don't change. Interval runs don't use this calculation (#144).

## 0.1.0.dev710 - 2026-12-24

### Fixed

- **Atlas no longer ignores a request to leave out sideways heat (`lateral='omit'`) when patch nodes are given.** It solved the sideways heat anyway and never read the declared bounds. A new step like this is now refused: use `lateral='solve'`, which gives the same heat and state as before. In a coupled interval, the record no longer lists an allowance that was never applied. Saved histories with such a step still open and continue. Nothing else changes.

## 0.1.0.dev709 - 2026-12-24

### Fixed

- **Leaving out sideways heat (`Conduction('omit')`) no longer has a limit on cells or contacts.** Atlas refused more than 256 layer cells or 1,024 contacts, limits copied from a small control tool. It now books the memory that the check needs, so a run very close to its memory budget can be refused, and so can opening an old history with a very small budget. Use a larger budget then. A very large step can still be too big to save, because a store limits each step's metadata (1 MiB by default). Results and accepted declarations don't change. A bad declaration is now refused after the vertical heat step, and a number with a huge exponent is refused before it is expanded.

## 0.1.0.dev708 - 2026-12-24

### Internal

- **Fixed the lint warnings behind the failed automatic checks on dev700 and dev702.** Fifteen `zip()` calls in the starting-world and strength code, and one in a test, now say what to do if their lists differ in length. Twelve stop with an error, because their lists always match. The other four work as before: three pair neighbouring values, and one takes a declared `kappa` list whose length Atlas doesn't check. Results don't change.
- [`CURRENT_STATE.md`](docs/CURRENT_STATE.md) now lists what hasn't been tested for the dev707 transport method, and that its heat rounding needs more memory in larger worlds.
- The pre-publication steps in [`CODING_SAFETY.md`](docs/CODING_SAFETY.md#5-source-only-check-and-change-procedure) now include the same lint command that the automatic checks run.

## 0.1.0.dev707 - 2026-12-24

### New option

- **Spatial transport can now sample a moving cut through a voxel face at three times during a step** (#138). Select `conservative-plm-gl3` when setting up the spatial owner. The method estimates where and when material crosses the face. The recorded volume still determines how much moves. A brief crossing can fall between samples.
- For nonuniform heat, the new method rounds outgoing heat density and mixtures in transit to double precision where possible. Each rounding error counts separately against the allowance. The fields share a limiter, so the change can also affect other quantities carried with the heat.
- **Existing runs keep their saved method.** `conservative-plm` still samples the midpoint. The default remains `implicit-upwind`. Both PLM methods now reserve memory for the cut geometry while they use it, so a step close to its memory limit may need a larger budget.

## 0.1.0.dev706 - 2026-12-24

### Bugfixes

- **Three gaps are closed in the check for leaving out sideways heat flow.** With `Conduction('omit')`, you declare the largest temperature difference across each contact, and Atlas works out how far off the temperatures could be. Three kinds of bad input were accepted, so the reported error bound could be wrong, even zero (#144):
  - **A list of the wrong length,** including an empty one. This check was removed by mistake in dev90.
  - **A bound typed as text.** Atlas compares each bound with the differences it finds at the start and end of the step, but it skipped text. `"0"` was accepted where `0` was refused.
  - **A step that splits a face.** The option needs contacts that stay the same during the step. Since dev90, that was only checked where a piece was made of several patches.
- Correct bounds on unchanged contacts give the same results as before. Interval runs don't use this option.
- **Histories you have already saved still open and can continue.** Steps saved by dev90 to dev705 are read by those versions' rules. If one of them used any of these inputs, the error bound carried forward from it may still be too small. A saved history can't go back a step, so to correct the bound, start again, or use a copy of the store from before that step, and give correct bounds. Submitting the same step again with its old bounds is refused.

## 0.1.0.dev705 - 2026-12-24

### Bugfixes

- **Two saved error totals can no longer stop a long run.** The transport step saved its totals of rounding error as exact fractions, which get wider with every interval. In a saved run the widest went from 19,068 to 1,749,378 bits between intervals 1 and 2. If that growth continued, Atlas's check on number width would refuse to start interval 4. The totals are now rounded to the nearest double before saving, in the same fraction format (#144).
- **The transported amounts don't change.** The solver still compares the exact error with its limit, and only then rounds the total it saves. That exact comparison decides the outcome, so a saved total can sit very slightly above the saved limit. Printed errors are the same. An interval's transport and state records keep the ids they would have had. The id of the whole exterior step can change, because it covers these totals.
- Runs you have already started can continue. Transport steps they have already saved keep the exact totals, including one in an interrupted interval. If this check has already stopped a run, updating doesn't clear it: go back to the store as it was before its last saved interval, or start again.
- Exact cell volumes and stocks also get wider. At the rate seen in that saved run, they would stop a run after about 20 intervals. This version doesn't change that.

## 0.1.0.dev704 - 2026-12-24

### Bugfixes

- **A run can now save more than 153 intervals.** Atlas used to refuse the next one, because the catalogue of saved intervals had passed 1 MiB. Each entry listed every earlier interval it depends on. In the saved runs checked, that is all of them, so the file grew with the square of the run's length. New runs list ranges instead. With the same dependencies, the file grows in step with the run: 0.98 MB at 730 intervals, where the old form would need 20 MB. It grows faster if the dependencies have gaps. In a check with small test files, both forms saved 157 intervals and reopened. For a new-form run without gaps, the next known limits are about 9,000 intervals for `atlas report interval export` and 14,000 for saving. Both are calculated, not tested (#144).
- **Runs you have already started carry on in their existing form,** with the same saved bytes. Where each interval depends on all earlier ones, their catalogues still grow with the square of the run's length. If a run is redone from interval 0, it uses the new form.
- **An older Atlas refuses a run saved in the new form.** Continue it with this version or later.
- `atlas report interval export` now says when a store needs more memory than it may use, instead of calling the input invalid. For an old-form run without gaps, that happens at around 550 intervals.

### Miscellaneous

- Memory set aside for the catalogue now follows its real size, with no fixed ceiling. Reading or writing it sets aside 20 times the file's size, up from 9.
- `CompactRestartStore.statistics()` no longer reports `catalog_bytes`, which was a fixed number.

## 0.1.0.dev703 - 2026-12-24

### Performance

- Saving no longer slows down as sharply from the ninth interval on. At most eight earlier files stay open, so each new block used to reopen every earlier file. The writer now lists each earlier file's block ids once per interval. In a check with small test files, adding 50 blocks at interval 20 took 0.045 s instead of 1.57 s, and opened 19 files instead of 999. Over 12 intervals of the same calls, dev702 and this version wrote identical files and catalogues. No real run has been timed. How saves are read doesn't change (#144).
- **The lists use some of the run's memory budget until the interval is saved:** about 130 KB for each earlier file of the size seen so far, so about 20 MB after 150 intervals, and never more than the existing 256 MiB allowance. If there's no room for a list, that file is searched the old way. A run already very close to its budget could be stopped by them.
- Removed `UnlistedCandidate.find_chunk`, which nothing called.

## 0.1.0.dev702 - 2026-12-24

### Bugfixes

- Starting ocean columns now place their 30 rows by that ocean's own temperature, with thin rows where it changes fast. Each row's average temperature is fitted to the cooling solution's average. On 185 sampled columns (10 to 120 million years old), the worst error in belt strength at a fixed slip rate falls from 4.2% to about 0.046%, and in the weight of the sinking slab from 2.65% to 0.003%. The target is 0.1%. A coupled result hasn't been measured (#138).
- **New starting worlds with oceans get new figures and a new `family_id`.** All-continent worlds keep theirs exactly. Saved states aren't regenerated and carry on as before. To reproduce an older starting world, use the version that made it.
- **If you call `family_moving`,** the layers you supply for an ocean column must match its new rows, listed as `rows` in the column's record.

## 0.1.0.dev701 - 2026-12-24

### Miscellaneous

- Saving or continuing a coupled interval no longer calculates a digest of the whole result. The digest was compared, but a mismatch was ignored, so an edited result already passed. **One case changes:** a copy that the solver didn't return used to stop with a bare `KeyError`. It is no longer stopped there, so pass on the solver's own result unchanged. Saved records don't change.
- Removed `bind_commit_interval`, which had no body, and three unused look-ups.

### Documentation

- The guide, the I04 records, the code comments and four test names no longer claim checks that Atlas doesn't make: that it refuses an edited coupled result, or compares a saved record's interval and inherited values with the history. They now describe the checks that are made.

## 0.1.0.dev700 - 2026-12-24

### Bugfixes

- Plate-boundary belts now use a temperature that changes evenly with depth inside each rock layer. They used one temperature per layer, which put strength up to 3.9% off the declared linear geotherm on 14 sampled continental columns at fixed slip. Depth order 16 now keeps all 14 within 0.1% (0.029% at worst); order 8 doesn't (0.125%). **Ocean columns still miss 0.1%:** on 4 sampled columns the worst error fell from 13.0% to 1.5%, at either order. The coupled result hasn't been measured against 0.1% (#138).
- **Belt results change.** The coupled route is now `d1d2_endpoint_fixed_point_v2`. Saved histories with belts still open and continue. Their earlier belt intervals are kept as saved and labelled "recorded, not replayed", because this version can't reproduce them. In a check, a saved interval from dev698 took a new interval and reopened, and its saved record didn't change (#138).

### Documentation

- The guide and port record no longer say that replaying a saved history compares every part of each record. It compares the state at the end of the interval.

### Tests

- Removed an expected-failure test for a prediction that was withdrawn as a mistake: that doubling the torque raises the plastic share of a belt's work. It now rises on that fixture (0.621 to 0.694), but it isn't a requirement. The causal-start record keeps both sets of figures (#138).

## 0.1.0.dev699 - 2026-12-24

### Bugfixes

- Many fixed counts and byte limits between a starting world and its saved intervals are removed, so they no longer stop larger worlds. They covered material cells, overlap rows, name lists, columns and whole-network records. Some limits remain, among them the older boundary-force calculation, the lateral-heat check and the 1 MiB interval catalogue. In the checks, values matched dev696. No world big enough to pass the removed counts has been run (#141).
- Overlap rows, the candidate pairs of a mesh change and rows completed from exact geometry now count towards the memory budget before they are built. When a saved step is reopened, only the completed rows and their copy are counted. A step on a very tight budget can therefore be refused where it used to run. Rows kept by a finished step or read back from a save are still not counted (#141).
- The older boundary-force calculation keeps its limit of 524,288 boundary edges or material segments, because it has no memory budget to count against (#141).

## 0.1.0.dev698 - 2026-12-24

### Bugfixes

- **Saved histories that contain plate-boundary belts may no longer replay.** Belt strength can change by about 2e-11, and a replay requires exact agreement. A history that differs is refused after a full replay, with a general message. Histories without belts are unaffected.
- More slow plate-boundary belts now solve. The search for a belt's strength used to pass through rates the column solver cannot handle, although the answer was in range. It now starts from the belt's mean rate. In 2,870 sampled cases, 1,766 now solve, up from 722, and none that solved before is refused. The largest strength change among those 722 is 2e-11. The other 1,104 are still refused, including many belts with one strong and one weak cell (#138).

## 0.1.0.dev697 - 2026-12-24

### Features

- The regional 3-D multigrid solver now accepts the enriched pressure space. Name `method='multigrid'` with `pressure_space='q1-p0'` to use it. Automatic selection still picks GMRES for that space, and `q1` results are unchanged. With 16 cells a side, the multigrid answer differs from the saved GMRES answer by up to 1.3e-8 in gross force, gross torque and divergence, which misses that comparison's 1e-9 limit. A separate correction of the same discrete equations moves the multigrid answer by at most 4.6e-13 (note: these `dev697` change-note figures have no pinned probe logs in the repository) (#138).

### Tests

- The quick checks now run the 20 endpoint carry tests in a seeded interpreter. They were being skipped without one.

## 0.1.0.dev696 - 2026-12-24

### Optimisations

- Added opt-out `include_offsets=False` on `MimeticGeometry.from_compact` (default `True` unchanged) for current-route callers (`mesh_patch.py:152`, `restored_binding_ram_context.py:213`) that do not read slot-4 offsets. Slot 4 stays singleton `()` so `vectors` and `distances` indices do not shift, and `_metric_profile_capacity` drops only slot-4 retained bytes while keeping offset bit-widths for distance/arithmetic scratch. A reconstructed IV2 `_cells` probe measured `699,683,208 B` (`69.53%` of reconstructed `_cells` bytes) in unread offsets. An 8-cell fixture verified `22,032 B` lower retained/peak booking (`308,288 -> 286,256 B`), `10,648 B` lower deduplicated `_cells` bytes, `0` bytes left reserved, and identical HHO/LOW digests. No full-interval speed or RSS saving is claimed (#139).
- The inward heat correction now books the memory it needs. It previously reserved `384*n*n` bytes for `n` cells before knowing how many needed correcting. It now factors only the cells being corrected, as a band, and books that array exactly (`_Laplacian._refactor` still transiently booked `64*self.matrix.nnz + 128*n` across the full matrix before slicing active cells until `0.1.0.dev726` switched to `active_nnz`). The slower 288-bit solver books its own estimate only when it runs. On nine small synthetic corrections the exact energies and transfers match the previous solver. No time or memory saving is claimed for a full interval (#139).

### Bugfixes

- `InitialParallel._fill` now checks `session.can_hold_batch()` before dispatch and pauses retries after a concurrent funding refusal (#139).
- `_LowBeside.start` now enforces the `resource_room` limit on process memory. It skips `process_rss()` when `rss_cap_bytes` is unset. It refuses work if a required memory reading is unavailable and records `free_memory_bytes`, `needed_bytes`, `rss_cap_bytes` and `tree_rss_bytes` for refusals under the RSS cap (#139).

### Tectonics

- The saved heat record gains `inward`, which gives the correction's outcome, active cells, solves, largest factor and any use of the slower solver.
- Add Earth-scale checks of the forces, torques and work that plates exert on a region, against exact answers (#138).

## 0.1.0.dev695 - 2026-12-24

### Bugfixes

- Mesh, partition and pressure readers now use the run memory budget for individual support records. Required allocations can exceed the 256 MiB cache quota. Optional cache entries still respect the quota. Restart receipts report overflow when used. Older receipts remain readable and legacy header limits are unchanged (#141).
- Updated two spreading test names in the slow-test registry so the quick and CI selections can resolve the renamed tests and keep excluding them.
- Run the Stage 2 transport save and restore test in a seeded interpreter. The shared test runner now recognises a single test as well as multiple tests.
- Exercise memory refusal at the cut itself on both geometry paths, so an earlier allocation peak cannot mask it.
- Align the surface tests with the current relaxation diagnostic and check hillslope and water balances through interval 257.
- Keep the recorded W08 design digests as historical evidence. The tests no longer compare them with later revisions of the document.

## 0.1.0.dev694 - 2026-12-24

### Documentation

- Explain how Atlas represents moving plate boundaries and chooses between possible material transfers.
- Describe the geometry and heat calculations and their memory and storage limits.
- Compare experimental timings for two regional intervals on dev620 and dev693.

## 0.1.0.dev693 - 2026-12-24

- Across `differential_geometry.py`, `moving_interface_moments.py`, and `moving_face_moments.py`, moving-interface integration now reuses already-decoded ray tuples (`_decoded_rays`), decoded constraint keys (`decoded_key`), and call-local `rigid_path` memoization (including `None` hits) instead of re-decoding the same records during setup. `enclose_component_interface` retains `omegas` and `histories` alongside `directions` and passes `_decoded_rays` into `moving_interface_moments.integrate`. `integrate` keeps call-local `decoded_by_id` and `rigid_paths` dicts, supplies `rigid_path` to `_physical_plane_key` and the `axial_planes` loop, records decoded voxel tuples and duplicated 2-ray cone entries (preserving `_constraint_key` shape and `V._work` reservations, with `rigid_paths[id(cone)] = None`), and forwards `decoded_key` and `rigid_path` to `_shared_ray_paths` and `_invariant_edge_plane`. `_shared_ray_paths` memoizes `rays()` by `id(constraint)` within the call and reuses `decoded_key` for `fixed-plane` entries. No persistent cache, budget change, or work-unit change is introduced.
- `MEASURED` on 284 saved Python-leaf contacts comparing `dev691` (`c6dfae40bdbf09fc5e1f3cc60f4f19f3f72aa7f6`) against candidate (`b094be194546a51eaaf49f207e380f07def8c23e`, tree `713d862badfca6f06e035b170e4225ec35632fa0`) in one matched single-threaded pair (zero Numba, matched `arm_counts.py` wrapper): identical `answers_sha256` (`741283baaa17fe35bc733f72447a48d98fe7459a25433767a93f7ad6d5018d8c`), `work_units` (`206,306,032`), `peak_reserved_bytes` (`224,920,802`), `most_left_reserved_bytes = 0`, `refusals = 0`, `plane_calls = 970` (`plane_ms`: `86.553 -> 84.981`), and `rotation_table_bytes = 26,206,984` (unchanged). `load_vec_calls` fell `61,200 -> 44,904` (`-16,296`, `-26.6%`), `history_calls` fell `23,904 -> 16,904` (`-7,000`, `-29.3%`), and `rigid_plane_path_calls` fell `10,263 -> 8,351` (`-1,912`, `-18.6%`).
- In that single instrumented pair, CPU time was `6.312 -> 6.016 s` and wall time was `8.782 -> 8.254 s`; this is reported as one instrumented pair with no speedup percentage claimed.
- Scope boundaries: tested on `dev691` with 284 saved Python-leaf contacts only. The compiled route, whole intervals, and combination with `dev692` were not measured (they modify separate functions). `_normal`, `_coincident_start`, `_common_plane_factor`, and `_CutPrep` still decode separately. Six outer private probe tests and all 17 `test_enclosure_known_answers` tests passed. `scientific_acceptance` and `production_acceptance` remain `false`, and M7 (`#76`, `#88`) remains open.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev692 - 2026-12-24

- In `interface_exclusion.py` and `differential_geometry.py`, `zero_area` now caches moving literal-cut halfspace exclusion records under the `'ie_lit'` namespace in the bounded shared rotation table (`_ROTATION_TABLE`, `BoundedLRUMemo`, `256 MiB` shared cap). Fixed-wall (`'ie_fixed'`) and moving-cut (`'ie_lit'`) cache hits now replay through the single `_replay_fixed_walls` helper using byte-count traces `(wb_ops, work_count, wb_coeffs)` computed via `atlas_shared.exact.accounting.work_bytes` and `V._bits` and booked through `V.select_budget(arena.resource).reserve(..., category='i03-physical-volume')`. Skipped planes store `('skip', ((reserve_size, ()),))` to preserve `interface-exclusion-paths` reservations with zero ray reserves. `_nonpositive` keeps its single `trace=None` keyword argument and guards `wb_ops is not None` so a `VolumeError` is not masked. The moving-literal key `(cut_key, sign, paths, duration)` keeps `type(duration) is Q`, `type(sign) is int`, `_record_text(cut) is not None` bypass, `form is None` preservation, `_clone_cert` on store and return, and `constraint_name` overwrite on hit; the `'ie_plane'` entry format is unchanged.
- `MEASURED` on 284 saved Python-leaf contacts comparing `dev689` (`331f0c71cb90512c3b86052eaaa5c2932b88e6f3`) against candidate (`8062af223c73a92f12866d8a0e0be00ab1799499`) in one matched single-threaded pair (zero Numba, matched `arm_counts.py` wrapper): identical `answers_sha256` (`741283baaa17fe35bc733f72447a48d98fe7459a25433767a93f7ad6d5018d8c`), `work_units` (`206,306,032`), `peak_reserved_bytes` (`224,087,394`), `most_left_reserved_bytes = 0`, `refusals = 0`, and `plane_calls = 970` (`plane_ms`: `73.543 -> 66.845`). `_nonpositive` calls dropped `6,136 -> 2,012` (`-4,124`, `-67.2%`), with `ie_lit` hits `3,289 / 4,256` (`77.3%`).
- In that single instrumented pair, CPU time was `5.344 -> 4.875 s` and elapsed time was `7.194 -> 6.677 s`; this is reported as one instrumented pair without claiming a stable percentage speedup.
- Shared-table space tradeoff: final `_ROTATION_TABLE` occupancy rose `26,071,016 -> 35,454,972` bytes (`+9,383,956` bytes; `35,454,972` bytes is `13.2%` of the `256 MiB` shared cap). On larger runs, new entries can evict older entries from the shared bounded table (affecting time only, not answers).
- Scope boundaries: measured on 284 saved Python-leaf contacts on `dev689` only. Compiled leaf, whole intervals, and combined `dev691` runs were not measured. Seven outer private probe tests (parity, mutation isolation, edge cases, and full `MemoryLimitError` refusal sweeps on misses and hits) and all 17 `test_enclosure_known_answers` tests passed. `scientific_acceptance` and `production_acceptance` remain `false`, and M7 (`#76`, `#88`) remains open.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev691 - 2026-12-24

- To enclose a turning direction over a time range, `_wp23_rotation_compute` adds up a series of terms. It used to reduce every fraction in every term. It now finds the number of terms first, builds them as whole numbers over shared denominators, and reduces once at the end. The enclosures and work counts are the same. This is the route with GMP. The route without it is unchanged.
- A private comparison of 1,792 cases with the old function gave equal enclosures and work. Eight existing rotation and table tests passed. A saved IV2 sample (5,058 walls of 112 sampled supports) gave the accepted answers and work counts, the same highest booking as `dev688` (2,195,867,408 bytes), and nothing left booked.
- On the 7,399 rotation calculations kept from that sample, the function's CPU time fell from 1.500 to 0.812 s (single-threaded, best of three). This was measured before the booking formula below was made smaller, with the same arithmetic. No saving over the whole wall sample was shown: two passes of the same code differed by about as much as the expected saving. Contacts use the same function, but saved contacts weren't run.
- Temporary memory is now booked once per calculation, from a proved limit on the size of every term. As before, the booking doesn't cover every temporary number of the final bounds. One made-up case, which mixes very long and very short numbers, booked 12.089 times as much as before. A budget close to its limit could therefore refuse a calculation that used to pass, or pass one that used to be refused. A memory refusal now comes after the search for the number of terms, so it reports more work done.
- `_cleared` moved unchanged from `coupling/exterior_mesh.py` to `geometry/wall_measures.py`. The old import still works.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev690 - 2026-12-24

- In `differential_geometry.py`, `_corotating_plane_pair_zero_volume` and `_common_ray_cone_zero_volume` (with local helpers `_collinear_int` and `_clear_int_box`, and optional `decoded_key` on `_constraint_edge_ray_paths`) reuse `exterior_mesh._cleared` via local imports to run collinearity checks, cross products, dot bounds, and determinant bounds on cleared integers with one rational reduction on output. `_common_ray_cone_zero_volume` also reuses read-only `_shared.planes` decoded keys when supplied by `_component_zero_proofs`, caches entry crosses in `_corotating_plane_pair_zero_volume`, and memoizes `prior_theta` (in `canonical`), `int_boxes`, and `edge_normals`.
- In one A-then-B pair on `dev686` (`729` saved end volumes, `112` supports), CPU time was `3.453 -> 2.297 s` and elapsed time was `3.474 -> 2.310 s`. The old pass was unusually slow compared with `2.625-2.703 s` in earlier runs, and the two functions' whole share in the `dev682` end-volume profile was `179/1,119` (`16%`, `~0.43 s`), so `33%` is not claimed as the stable saving.
- Output and accounting matched exactly: `results_sha256` `448135c14415021b960fe2e9992aebab2b6709b36150a4ad57540ae0b670de4e`, `certificates_sha256` `60a36485ec84156a229df06e39852eb6b618c2965fc82ac381ff6e08fec6cdc3`, aggregate `work_units = 5,824,192`, `peak_reserved_bytes = 5,295,423 B`, `refusals = 0`, `most_left_reserved_bytes = 0`, and sampled guard peaks `134.4 -> 135.1 MB` (`128.2 -> 128.8 MiB`). A private standalone parity and refusal probe passed `5/5`, and existing cone unit tests passed `7/7`.
- `crosses`, `int_boxes`, `edge_normals`, and `prior_theta` are kept outside bookings, so equal booked peak does not prove equal physical memory. Aggregate work alone does not prove per-request equality, and this pair does not measure composition with `dev689` `_rotated_normal` or whole intervals. `scientific_acceptance` and `production_acceptance` remain `false`, and M7 (`#76`, `#88`) remains open.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev689 - 2026-12-24

- In `wall_measures._rotated_normal`, the exact Taylor rotation loop now runs on `gmpy2.mpq` via `atlas_tectonics._exact_runtime.selected()` when the GMP backend is resident, `normal` and `omega` are 3-tuples of strict `int` or `Fraction` values, `middle` and `half` are strict `Fraction` values, and `level` is a non-negative `int` (excluding `bool` and subclasses). Zero-derivative early return runs in `mpq`, `order == 0` preserves original `int` versus `Fraction` bit widths and element types, `order >= 1` matches `rational_bits(Fraction)` via `numer`/`denom` bit lengths without Python `int` allocation, `O._cross` runs natively on `mpq`, `arena.work(64)` and `budget.reserve(_work_bytes(bits, 8), category='i03-physical-volume')` keep exact parity and refusal cleanup, and returned values convert back through `reduced_fraction`. The existing `Fraction` path remains intact for `ATLAS_EXACT_ARITHMETIC=python` and all fallback inputs.
- In one A-then-B pair on 729 saved end volumes (`112` supports), CPU time was `2.703 -> 2.438 s` (`-0.265 s`) and elapsed time was `2.702 -> 2.426 s` (`-0.276 s`). That single-pair difference includes run-to-run variation and exceeds the function's `6.3%` share in the `dev682` end-volume profile, so `9.8%` is not claimed as the stable saving.
- Output and accounting matched exactly: `results_sha256` `448135c14415021b960fe2e9992aebab2b6709b36150a4ad57540ae0b670de4e`, `certificates_sha256` `60a36485ec84156a229df06e39852eb6b618c2965fc82ac381ff6e08fec6cdc3`, `work_units` `5,824,192`, `peak_reserved_bytes` `5,295,423` B, `refusals` = `0`, `most_left_reserved_bytes` = `0`, and sampled guard peaks `135.6 -> 135.6 MB` (`129.4 -> 129.3 MiB`). A private standalone parity and refusal probe passed `5/5`, and existing pose unit tests (`test_pose_rounding_width`, `test_pose_history_memo`) passed `12/12`.
- Nothing is claimed for compiled walls (which do not call `_rotated_normal`) or contacts (not run), and no whole-interval saving is claimed. `scientific_acceptance` and `production_acceptance` remain `false`, and M7 (`#76`, `#88`) remains open.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev688 - 2026-12-24

- To integrate over a disc, the compiled wall and contact routes move each polygon corner that lies outside the disc onto its circle. Two edges meet at every corner, so each one was moved twice with the same result. `_fast_disk_first_moments` now keeps the first result until that disc is finished.
- A private comparison with the old function gave the same bytes, work and highest booking on five moving polygons. Compiled divisions fell from 8 to 4 for a square around one disc, and from 16 to 12 when every side cut the disc. The existing wall comparison with the decimal route passed.
- A saved IV2 sample (5,058 walls of 112 sampled supports) gave the accepted answers and work counts, the same highest booking as `dev685`, and nothing left booked. No time saving was measured. An earlier profile suggests less than 1% of wall time. Contacts use the same function, but saved contacts weren't run.
- Each kept corner adds about 4.6 KB of array data until the disc is finished. The step's fixed memory booking is unchanged and doesn't grow with the number of corners. The decimal route is the reference and is unchanged.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev687 - 2026-12-24

- `_rotation_boxes` encloses a turning direction over a time range and keeps the result for reuse. When a kept result was reused, the program repeated the work charge and temporary memory booking of every step of the first calculation. It now charges the total work once and makes one booking, for the largest step. The enclosures and total work are the same.
- The highest booking of a reuse is never lower than before. It could be slightly higher if an earlier step had the largest booking. If the budget refuses, it now refuses the total rather than one step, so steps before the refusal are no longer counted as work done.
- In a saved IV2 sample (5,058 walls of 112 sampled supports) under single-threaded settings, every answer, work count and the highest booking were the same, and nothing was left booked. CPU time fell from 15.703 to 15.234 s (3.0%) and elapsed time from 15.719 to 15.332 s (2.5%) in one run of each on `dev685`, old version first. That is less than the difference between separate runs of the same code, so it is only a rough guide. The kept rotation results took 3.7% less memory. No whole-interval saving is claimed.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev686 - 2026-12-24

- In `cone_zero.certificate`, triple setup now delegates all-`Fraction` determinant and adjugate generation to `exact_gmp._triple_generators` when the GMP backend is resident and `_dot`/`_cross` are unpatched: each normal is cleared once onto native `mpz` over its positive least common denominator (with the `CEILING_BITS` check before native allocation), coplanar triples return `(Fraction(0), None)` without computing the other two cross products or conversions, and nonzero results convert back to canonical Python-`int` `Fraction`s via `reduced_fraction` (`_exact`). The float rotation vector and Horner coefficients are now computed once per `theta` group lazily via `_rotation_frame` and reused across the unrolled three-generator `_rotated` calls. `_near` converts each rational directly via `numerator/denominator` with hoisted `2**-450` and `2**450` bounds, keeping exact-zero rejection and `OverflowError` handling unchanged. Every `G.V._work` lease, `arena.work(128)`, and `BoundsMemo` entry stays unchanged.
- `3.188 -> 2.625 s` CPU (`-0.563 s`, `-17.7%`) and `3.182 -> 2.627 s` elapsed (`-0.555 s`, `-17.4%`) in one instrumented A-then-B pair on 729 saved end volumes on `dev682` (includes certificate hashing; `dev683`-`dev685` touch disjoint functions); exact `results_sha256` `448135c14415021b960fe2e9992aebab2b6709b36150a4ad57540ae0b670de4e` and `certificates_sha256` `60a36485ec84156a229df06e39852eb6b618c2965fc82ac381ff6e08fec6cdc3`, aggregate `work_units` `5,824,192`, `peak_reserved_bytes` `5,295,423` B, `refusals` = `0`, `most_left_reserved_bytes` = `0`, sampled guard peaks `135.3 -> 135.0 MB` (`129.0 -> 128.8 MiB`); no repeatability, per-request work, or whole-interval claim.
- The standalone parity and refusal probe (`cone_probe.py`) passed privately and is kept out of the repository. Wider suites, IV1 and full intervals were not run. `scientific_acceptance` and `production_acceptance` remain `false`, and M7 (`#76`, `#88`) remains open.
- Also clarifies the `0.1.0.dev685` `_div_ends` note in `tectonics/docs/how-it-works/06-physical-integration.md` so it is explicit that two singleton ranges still take two divisions even when the numerator is zero.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev685 - 2026-12-24

- The compiled wall route divides one range by another as part of its series and square roots. It used to divide all four pairs of ends twice, rounding down and then up, unless both ranges were single values. The signs already say which two pairs give the smallest and largest answers, so it now does two divisions instead of eight. When an end of the range being divided is zero, it still does all eight, which keeps the sign of a zero answer the same. `DecimalIntervals.div` has used this rule since `dev680`.
- The values are the same, but an answer may be stored with a different number of trailing zeros. If one of the skipped answers would have been too small to store, the old route switched to the slower decimal division. The new one no longer needs to. Numbers that close to the storage limits weren't tested.
- In a saved IV2 sample (5,058 walls of 112 sampled supports) under single-threaded settings, every answer, work count and booked memory total was the same. CPU time fell from 13.484 to 12.906 s (4.3%) in one run of each, old version first. That is less than the difference between separate runs of the same code, so it is only a rough guide. Highest sampled memory was 328 MB before and 336 MB after. No whole-interval saving is claimed.
- The old version in that comparison held the `dev683` and `dev684` code together. It gave the accepted answers and left no memory booked.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev684 - 2026-12-24

- To cut the shape of a moving plate wall, Atlas checks which side of a line each corner is on. It used to work out all 13 terms of a series for each corner, although the side needs only the first two. The compiled wall route now works out those two, and fills in the rest only when a later step reads them. It also valued the last corner of each shape twice. It now does so once, unless valuing it used the shared-rotation helper, which counts work every time and can give a different second value.
- In a saved IV2 sample (5,058 walls of 112 sampled supports) under single-threaded settings, every answer and work count was the same. CPU time fell from 14.625 to 13.047 s (10.8%) in one run of each on `dev682`, old version first. The same old code took 15.562 s in another run, so the time is only a rough guide. Highest sampled memory was 328 MB before and 341 MB after. No whole-interval saving is claimed.
- If a term that nothing reads is too large to store, the old route stopped with an error. The new one doesn't work that term out, so it can finish. The switch back to the full route when one of the first two terms is out of range wasn't exercised.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev683 - 2026-12-24

- In the GMP polygon-clipping chain (`exact_gmp._Chain2`), `clip` now clears each cutting line from `Fraction` numerator/denominator pairs onto `mpz` coefficients over a common positive denominator once per clip, evaluates vertex signs as integer numerators and denominators with `has_neg`/`has_pos` flags (preserving the all-zero keeps-polygon convention), replaces `sp*sq < 0` with explicit opposite-sign checks, builds crossing fractions directly as `mpq(na*db, na*db - nb*da)`, unrolls the vertex interpolation tuple, and updates the refusal cleanup `del` list for every new native intermediate. `integral` accumulates unscaled triangle terms and divides by `6` once outside the loop. The `_Chain2` docstring now says it gives the reference body's values; `_work()`, `_retain()`, `width_cache`, `_Res` identity on no-op clips, vertex order and deduplication stay unchanged.
- In one matched pair on the saved moving-face wall sample (`5,058` walls across `112` sampled supports, `compiled:numba-leaf-limbs` route, single warmed cache per worktree), `results_sha256` matched identically (`82a677aae036a420913940d98050f74859a53e00f975617e1a3713217074d172`), booked memory stayed unchanged (`2,195,867,408` B peak, `0` B left), CPU time was `0.531 s` less (`-3.4%`, `15.562` -> `15.031 s`), and elapsed time was `0.497 s` less (`-3.2%`, `15.623` -> `15.126 s`). That difference is smaller than run-to-run variation between separate runs and is not added to other savings. No whole-interval saving is claimed.
- The standalone parity test (`Chain2Parity.test_chain2_clip_and_integral_parity`) ran privately and passed (`OK`) without being added to the repository test suite. Wider suites, IV1 and full intervals were not run. `scientific_acceptance` and `production_acceptance` remain `false`.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev682 - 2026-12-24

- Moving-face exterior wall integration (`moving_face_moments.integrate`) now reuses the compiled base-`10^9` limb evaluator (`compiled_leaf_jets.make_face_leaf_evaluator` and `compiled_leaf_limbs`) behind `moving_face_moments._compiled_leaf_factory`. The evaluator is built lazily at the first non-exact leaf and bypassed for `moments_only`, polynomial and passive routes. Rare `shared_rotation` and `rigid_intersection` predicates bridge back to exact `Decimal` arithmetic; wall workers check `dispatch._installed_leaf_cache()` in load-only mode without warming a new cache and fall back to pure `Decimal` if absent, incomplete or failing installation.
- In a single-pass fixed-order replay against `0.1.0.dev679` (no code changes under the five affected files across `dev679..dev681`; `5,058` walls, `114` integrated, `112` sampled supports), `results_sha256` matched identically (`82a677aae036a420913940d98050f74859a53e00f975617e1a3713217074d172`), booked memory stayed unchanged (`2,246,764,988` B peak, `0` B left), CPU time fell from `20.062` to `15.641 s` (`-22.0%`), wall time fell from `20.161` to `15.682 s` (`-22.2%`), and watchdog peak RSS rose from `260.8` to `295.4 MiB`. Recorded table keys moved from `0` limb / `3,412` `Decimal` to `3,357` limb / `85` `Decimal` (table B) and from `0` limb / `2,877` `Decimal` to `2,877` limb / `0` `Decimal` (normal table).
- Separately, a single fresh-process import/install observation measured `1.406 s` CPU, `1.594 s` wall and `171.5 MiB` RSS; it is excluded from the replay pair above. Because the replay base is `dev679`, the timing is not additive with `dev680` or `dev681`. The 5,058-wall replay was not rerun with `dev680` and `dev681` in place; on `dev681` only the five-case parity test ran. On `dev681`, `test_moving_face_limb_evaluator_parity` passed (`OK`), complementing the `dev679`-rebased `test_worker_wall_volume_gating_default_on_and_fallback_visibility` check (`OK`). No whole-interval saving is claimed.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev681 - 2026-12-24

- When Atlas works out where a moving plate wall points, it keeps an exact range for each direction. The fractions at the ends of those ranges used to get longer with every turn. At the precision used for moving walls, Atlas now rounds each new range outward to a short binary fraction. Each end moves by less than `2^-64` of the error already allowed on that side, so the range still contains the true value. A stored bound can move very slightly, or a test very close to zero can take its next route. A single exact value is never rounded.
- In a saved IV2 sample (5,058 walls of 112 sampled supports, 38 of them again with a flow that changes sign, and 284 interface contacts) under single-threaded settings, every answer, recorded route and work count was the same. The longest number in these ranges fell from 7,286 to 705 bits and the total length by 90.7%. Peak booked memory fell by 2.2% for walls and 15.1% for contacts. Time inside the turns fell from 2.32 to 1.98 s (14.5%) in one run with the old version first. None of the sign-changing walls was settled by a native masked route. No whole-interval saving is claimed.
- `atlas-shared` remains at `0.1.56`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev680 - 2026-12-24

- To divide one decimal range by another, Atlas used to divide all four pairs of ends twice, rounding down and then up, and keep the smallest and largest answers, unless both ranges were single values. The signs already say which two pairs give those answers, so it now does two divisions instead of eight. When exactly one end of the range being divided is zero, it still does all eight, which keeps the sign of a zero answer the same.
- In a saved IV2 sample (5,058 walls of 112 plate pieces) under single-threaded settings, all results, counts and booked memory were the same. The computer was busy and the times varied too much to show a speed-up, so none is claimed.
- `atlas-shared` moves to `0.1.56` for `DecimalIntervals.div`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev679 - 2026-12-24

- Atlas often turns a range between two exact fractions into decimal bounds. It used to round each end both down and up, then throw away one of the two. It now rounds the lower end down and the upper end up, so a range with two different ends takes two divisions instead of four. This covers moving plate walls and interfaces, rigid intersections and heat flux bounds.
- In a saved IV2 sample (5,058 walls of 112 plate pieces) under single-threaded settings, all results, counts and booked memory were the same. CPU time fell from 20.70 to 19.13 s (7.6%) in one run with the old version first. An earlier run of the same wall code took 19.64 s, so the time is only a rough guide. No whole-interval saving is claimed.
- `atlas-shared` moves to `0.1.55` for `DecimalIntervals.outer`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev678 - 2026-12-24

- When Atlas measures flow through the wall of a turning plate, it keeps bounds on each rotated direction and its rates of change for later walls. It used to redo the slow conversion of the direction to decimal bounds before looking for the stored result. It now looks first. When a conversion is needed, it also builds each whole number once instead of twice.
- In a saved IV2 sample (5,058 walls of 112 plate pieces) under single-threaded settings, 1,060 of 4,472 lookups found a stored result. All results, counts and booked memory were the same. CPU time fell from 21.17 to 19.64 s (7.2%) in one run with the old version first, so the time is indicative. No whole-interval saving is claimed.
- `atlas-shared` moves to `0.1.54` for the conversion change. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev677 - 2026-12-24

- To prove that part of a rotated plate has no volume in a grid cell, Atlas tests many groups of plate planes, and most of them fail. It now works out each group's direction once in ordinary floating point and drops the group when the sign is certain, with a margin 128 times the proven error limit. Anything closer, very large or very small is still settled exactly. Every accepted proof still comes from exact arithmetic.
- In a saved IV2 sample (729 requests on 112 plate pieces) under single-threaded settings, exact projections fell from 50,657 to 1,732, counted work by 67.0% and peak booked memory by 20%. All volumes and proofs were the same. CPU time fell from 5.06 to 3.34 s. That was one run with the old version first, and it includes counting each exact projection, which favours the new version. No whole-interval saving is claimed.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev676 - 2026-12-24

- Heat assembly tries fast bounds for each face first and repeats the face in exact arithmetic when a bound cannot settle a value. A triangle with one edge at a constant value of its longer axis has a corner value that is exactly zero, and bounds that only surround zero could not show it. Atlas now recognises that shape and uses the zero directly.
- On one saved IV2 heat mesh (1,224 cells), exact repeats fell from 5,952 to none, with the same assembled matrices, sizes and booked memory. Time spent preparing faces fell from 2.62 to 1.23 s. The two runs were in separate sessions, so times are indicative. Whole-assembly time did not show the gain (58.6 s before, 59.6 s after).
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev675 - 2026-12-24

- While solving for heat, Atlas checks its answer with sums that must be exact to two working values per row. It used to add the terms one at a time. It now adds them in vectorised passes that keep every rounding error for the next pass, and stops once the errors left cannot change either value.
- Each pass now adds whole rows again. The second compiled kernel from dev395, which saved the unchanging sums of each cell between passes, is removed. The timing below covers both changes together.
- On one saved IV2 heat load and mesh (1,224 cells) on one core, the solve took 27.351 s before and 9.604 s after (64.9% less). CPU time fell from 26.938 to 9.500 s. Transfers, temperatures, the five residual measures and the number of passes were the same bit for bit. This was one run with the old solver first. Building the matrices is not included, and no whole-interval saving is claimed.
- Values above 2^480, infinities and NaN go to the existing NumPy and `math.fsum` calculation, so results and errors for them are unchanged.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev674 - 2026-12-24

- `_panel_data` and `_Basis.quadrature` in `hho_k2_closure.py` now reuse shared fan vertices across consecutive triangles in a panel fan using private `corner()` and `pair()` helpers with object-identity (`is`) checks, zero dicts or hashing, and constant scratch within one fan. The `quadrature` helper keeps the same identity reuse pattern as `_panel_data` on the converted vertex triples.
- On the saved `be54` IV2 mesh (`conductivity=0.1`, single-core pinned, `dev672` against this version), converted vertex triples across `30,996` successful panels fell from `183,534` to `123,170` (`-60,364`, `-32.89%`; failed attempts excluded from conversion counts). All `5` assembly digests matched bit for bit (`K_store` populated prefix `120,997,556` words, `cells`, `incidence`, `walls`, `overall`).
- `WorkBudget` ended at `0` bytes reserved in both arms, with identical peak booked memory (`8,614,197,688` B). Watchdog finished `OK` (`max_tree_rss=3,080,671,232` B, `min_free_ram=5,720,207,360` B).
- `_panel_data` wall time moved from `2.920` to `2.617 s` (`-0.302 s`, `-10.4%`, including failed attempts, single fixed `[A, B]` pass with counting and timing wrapper); `quadrature` was not timed separately. Net assembly wall time (`60.841` to `58.589 s`) includes wrapper instrumentation and most of that gap lies outside the panel timer, so no causal assembly or whole-interval speedup is claimed.
- The dropped-middle-triangle branch is covered by the hexagon unit test (`test_fan_vertex_reuse_matches_uncached`, all four `(hp, interval)` combinations); `panel_dropped_mid_breaks` was `0` on `be54`.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev673 - 2026-12-24

- When Atlas measures the contact between two components of a support, it checks which of their boundaries are the same moving plane. It used to work out every plane again for each contact. It now remembers the planes of the last support it was asked about.
- One support is enough. In the saved dev620 IV1 and IV2 intervals, all 33,617 contacts with a neighbour were within one support, and each support's contacts were saved one after another.
- On 284 saved IV2 contacts, plane calculations fell from 2,695 to 970 (64.0%), and the time spent in them from 226.9 to 69.3 ms. Every answer matched dev671 byte for byte, work counts included, with no refusals and the same peak booked memory.
- Total CPU time was 7.797 s before and 6.984 s after, from one pass of each with the old code first. That difference is larger than the time saved in the calculations, so most of it is not explained by this change. No whole-interval saving is claimed.
- The remembered planes are not booked. A separate count on 112 saved supports puts them at about 33 kB on average and 58 kB at most.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev672 - 2026-12-24

- Added private compiled helper `link_moments_and_T` (and Numba kernel `_link_moments_and_T`) in `compiled_stiffness.py` to fuse high-precision link monomial generation (`values(x, nm)`), moment accumulation (`w @ mon`) and trace basis projection (`project @ mon[:, :nt]`), matching `matmul` values, signs of zero and final ternary `rc`, or returning `None` on an exceptional MPFR flag. `_scratch_for` now keys thread-local MPFR scratch by `(precision, count)`. `hho_k2_closure._Basis.build` calls the fused helper when `hp` and H3 are available, keeping the existing `values` and `matmul` path as fallback.
- On the `be54` mesh (`conductivity=1.7`, vs real IV2 `0.1`; `1,224` cells: `486` HP, `738` float; `28,130` faces; `47,418` incidences; `8,842` walls), all `14,480/14,480` high-precision links used the fused kernel (`0` fallbacks), removing `14,480` `values`, `14,480` `matmul` (`w`) and `14,480` `matmul` (`project`) calls (`values_calls` `47,412 -> 32,932`). Assembly digests matched bit for bit across both arms and passes (`K_store` populated prefix `120,997,556` words, `cells`, `incidence`, `walls`, `overall`).
- `WorkBudget` ended at `0` bytes reserved in both arms and passes, with identical peak booked memory (`8,614,197,688` B). In-process Win32 peak RSS was `3,045,281,792` B (base) vs `3,053,178,880` B (candidate); peak commit was `3,105,615,872` B vs `3,103,813,632` B.
- Single fixed-order `[A, B]` pass on `v0.1.0.dev668` (no code changes under `heat/` between `dev668` and `dev671`), single-core assembly only: `net_cpu_s` moved from `63.906` to `61.281 s` (`-2.625 s`, `-4.1%`) and `net_wall_s` from `65.801` to `62.489 s` (`-3.312 s`, `-5.0%`), including `0.156 s` CPU (`0.152 s` wall) for the first call including compilation of `link_moments_and_T`.
- Caveats: direction only (single pass, no variance run, no isolated compile timing, no whole-run or solver saving claimed). Direct intermediate parity (`mpfr_key` with `rc`) checked the first `8` links; assembly digests cover the remaining `14,472` links. `t1-r4.log` passed `test_link_moments_and_T_matches_values_and_matmul` on the candidate tree (`cf487a29`), and `test_compiled_stiffness_is_the_python_result_and_declines_a_flag` passed on `df810580` (identical `compiled_stiffness.py` and `hho_k2_closure.py` blobs).
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev671 - 2026-12-24

- Atlas now remembers each cutting plane's motion for the whole of a support in a grid cell. The zero-volume checks used to work it out again for every component that shared the plane.
- On 729 saved IV2 requests, plane calculations fell from 20,351 to 3,910 (80.8%). Every answer matched dev668, and so did the total work (17,631,648 units), with no refusals and nothing left booked. The check that compares two planes found no zero volume in any of its 379 tries, before or after.
- Average CPU time over two passes of each version was 6.875 s before and 6.320 s after. Both new passes were quicker, but they varied by almost as much as the difference, so the size of the saving is uncertain. No whole-interval saving is claimed.
- Peak booked memory rose from 6,548,767 to 6,623,807 bytes (1.1%). If keeping a plane would go over the budget, Atlas skips keeping it.
- A note on dev670: when work and memory share one limit, charging a series of steps together can raise peak booked memory slightly. It did not in the dev670 replay.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev670 - 2026-12-24

- Atlas now charges known geometry work in one go instead of in many small steps. This covers saved poses being reused, the series that bound rotated points, and cuts that keep both sides. The totals and results are the same.
- On 729 saved IV2 requests, budget admissions fell from 334,005 to 197,238 (40.9%). Every answer and work count matched dev668, with no refusals and nothing left booked. Peak booked memory was 6,548,767 bytes before and 6,548,511 after.
- CPU time for one pass of each version was 6.156 s before and 5.172 s after. An earlier pass of the old code took 5.781 s, so the size of the saving is uncertain. No whole-interval saving is claimed.
- When a request goes over its work limit, Atlas now stops before that group of steps rather than part-way through. The error reports the group's total.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev669 - 2026-12-24

- Added an optional `limit` parameter to `RecordRef._feed_json` so in-memory support feeds from `256` bytes up to the `64 KiB` chunk size (`T.CHUNK`) pass their exact byte length to `emit_memory_record_to_sink` for matching non-root supports, without widening other callers.
- Shared `_copy_ref_bytes` across `_stream_native_support`, `compact_screen_bytes`, and `InputMap.add` (keeping buffer release on error and legacy iteration), and moved `SupportRoutingRows.__init__` to `RecordRef._feed_json(raw=True, limit=...)`.
- On a sampled replay of `72` saved IV2 supports (`24` each in `4–16 KiB`, `16–64 KiB`, and `>= 64 KiB`; `7,411,813` bytes total), `12/12` route-by-bin SHA-256 digests matched across both arms with `0` bytes left reserved (`856,459` bytes base pre-close in both arms). Peak booked memory was unchanged in this replay (`18,098,887` bytes in both arms; `input_map_add`'s running peak fell from `9,682,293` to `8,435,393` bytes before `support_routing_rows` reached `18,098,887` bytes in both arms).
- For the three newly compiled `>= 64 KiB` routes, measured CPU time moved from `9.000 / 7.625 / 8.109 s` to `0.344 / 0.375 / 0.953 s` (`compact_screen_bytes`, `input_map_add`, `support_routing_rows`; `stream_native_support`, already compiled in both arms, measured `0.453 s` vs `0.469 s`).
- Caveats: small-support timings span only `4–6` ticks of a `15.6 ms` clock so their ratios are rough; process affinity was unpinned (`affinity_pinned_single_core: false`); `< 256 B` and `256 B–4 KiB` bins were absent from the sample; and no whole-IV2 saving is claimed.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev668 - 2026-12-24

- Proving that part of a rotated plate has no volume in a grid cell now takes less exact arithmetic. Atlas tries groups of three plate planes until one proves it. For each candidate axis Atlas stops at the first unsupported or strictly negative projection.
- The nine products recorded with a successful proof are no longer computed. They always equal the size of the determinant on the diagonal and zero elsewhere, so Atlas writes those values directly.
- In the saved IV2 sample the proofs and volumes matched and total work fell.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev667 - 2026-12-24

- Regional runs that couple flow, material transport and heat are no longer limited to 24 cells in each direction ([#138](https://github.com/Atlantispy/atlas/issues/138)). The transport step's limit of 24 and the heat step's limit of 64 are gone, and the memory budget now decides.
- Above 24 cells in any direction, the transport step reserves enough memory for the worst case, as the heat step already did. Smaller grids reserve the same memory as before.
- Long, narrow boxes stay affordable. Large cubes need far more memory: about 24 GiB for each of the two steps at 32 x 32 x 32 cells.
- Checked on one coupled 2 x 25 x 2 step and one 65 x 2 x 2 heat step, both against exact answers. Accuracy on larger grids has not been checked, so #138 stays open.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev666 - 2026-12-24

- The 3D regional flow solver no longer limits a box to 24 cells in each direction ([#138](https://github.com/Atlantispy/atlas/issues/138)). The memory budget now decides. Each direction still needs at least 2 cells, and a grid is refused if the solver's velocity or divergence matrix would outgrow 32-bit indices.
- Choosing a solver automatically no longer builds large arrays before the budget is checked. Atlas used to fill out a single viscosity value to every sample point and make several arrays just to count entries. Now it counts them with exact formulas.
- For grids that were already allowed, the formulas count the same entries as before, so the predicted memory and the choice of solver shouldn't change.
- Above 24 cells, the solver has only been checked on one small box of 2 x 25 x 2 cells. Regional evolution runs are still limited to 24 cells per direction by the transport step, so #138 stays open.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev665 - 2026-12-24

- The pinned desktop interface no longer refuses a regional job with more than 256 saved times ([#142](https://github.com/Atlantispy/atlas/issues/142)). Its limits of 64 KiB for a saved request and 2 MiB for a job reply are gone too. One regional result is still limited to 2 MiB.
- How much the desktop will read at once now depends on free memory, using an estimate that has not been measured. If there isn't enough, it says so.
- A private check read, selected and served a job with 150,000 saved times, using stand-in processes. No desktop application was built and no browser was used, so #142 stays open.
- Uploads to the desktop are still limited to 260 MiB, and showing a very long list of times will be slow.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev664 - 2026-12-24

- The pinned desktop interface now accepts what Atlas sends when it opens or saves a project that holds a regional run ([#142](https://github.com/Atlantispy/atlas/issues/142)). Since `0.1.0.dev423` that has included a field naming the current build's sources, which the interface refused. It now accepts that field, the matching field on a job continued by another build, and the early job phase. Any other unknown field is still refused, and older replies still open.
- These source records are not shown or sent to the browser.
- The desktop now says when there isn't enough free memory, or when a required dependency is missing, instead of reporting an invalid response.
- Checked with replies from Atlas's own small job and bundle fixtures. No desktop application was built. The desktop still can't read jobs with more than 256 outputs, so #142 stays open.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev663 - 2026-12-24

- Added opt-in Stage 2 live wiring for `method='conservative-plm'` (`atlas.spatial-conservative-transport.v2`, [#138](https://github.com/Atlantispy/atlas/issues/138)). `spatial_owner.py` still defaults to `implicit-upwind` (`v1`), whose calculation, constructor arguments and checkpoint identity are unchanged.
- Wired `differential_partition` from `CollarWorkflow.advance_spatial` into `PreparedSpatialOwner.transport`, and threaded `transport_method` through `runtime_spatial_fixture.initial_spatial_owner` and the `fresh_interval_driver.py` library entry points (`admission`, `create_root`, `reopen_root`, `advance_first_interval`).
- Added a compact `CompactMesh` (`c.*`/`f.*`) start-mesh reader reusing packed integer and rational helpers from `mesh_tables.py` without `iter_legacy_json()` or `_json(start_mesh)`.
- Added a streaming `midpoint-annular-clip-v1` transfer-geometry provider using a shared pre-booked `ReceiptSpan` union scan across `surface_fields` and `receipt_fields`, scalar 80-digit `Decimal` annular moments (`circular_moments.disk_annular_moments_scalar`), `supports.view.support_index` lookups on compact partitions, and pre-reserved `(face_id, physical_certificate_id)` plus `cell_id` projection so compact `_Object`/`_Rows` graphs never subscript `_Rows`. `wanted_certificates` and unused `axis`/`end` receipt fields were dropped, and motion-decode, `Decimal` moment and `spec` construction scratch are booked before allocation.
- Limits: the midpoint rule is an approximation with a known blind spot for moving cuts whose face velocity is purely tangential; no live interval has used this route and no accuracy or speed gain has been shown on one; per-face work is serial Python with 80-digit `Decimal` arithmetic whose cost at Earth scale has not been measured; `M7`, scientific acceptance and production acceptance holds stay intact, and #138 remains open.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev662 - 2026-12-24

- A saved snapshot can now grow with the world ([#141](https://github.com/Atlantispy/atlas/issues/141)). Three fixed limits could refuse one at the end of an interval, after its calculation: 64 KiB of details in a later snapshot, 1 MiB for a whole description and 512 MiB of arrays. The first was the tightest. By a saved run's figures, more than 39 collar cells couldn't have been saved.
- When a snapshot's details exceed 64 KiB, each large field moves to its own record. Starting snapshots already did this for four named fields. Details that still exceed 64 KiB afterwards are refused.
- The writer increases its reservation once it has encoded the details. The reader estimates workspace from the saved description size. That size is an estimate, not a proven upper bound. Ordinary stores keep their configured limits.
- The check before an interval is sealed no longer rebuilds every snapshot. That step compared its results with nothing, although it did open each snapshot, including some that the fresh reader can skip. `head_array_names`, which nothing read, is gone from its evidence.
- The test uses a small snapshot with lowered limits. No run with more than 39 collar cells has been made, and #141 stays open.
- The file layout is one that Atlas already reads, and smaller snapshots are stored as before. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev661 - 2026-12-24

- An interval's saved file can now grow past 4 GiB when the disk has room ([#141](https://github.com/Atlantispy/atlas/issues/141)). Growth past 4 GiB leaves free the space the chain's start check asks for: one more 4 GiB file, 1 GiB for staging and the query store's quota. The limit is worked out once, from the free space when the file is created, and also applies while the file is sealed.
- 4 GiB is still always allowed, so a nearly full disk behaves as before. Free space is not reserved, and other programs can still use it.
- The profile's store limit and the size reported in run records stay at 4 GiB. They describe the size always allowed, not the largest a file can reach.
- The test uses tiny files. No file over 4 GiB has been written, and #141 stays open.
- File formats and contents are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev660 - 2026-12-24

- Removed the fixed limit of 4,000,000 parts in one saved record ([#141](https://github.com/Atlantispy/atlas/issues/141)). The limit is now the file format's own 4,294,967,295. The run's memory budget still covers a record while it is built, and refuses one that doesn't fit.
- Finishing a record no longer fails because the whole record needs more than 32 MiB of working memory. That limit was meant for a single row. It still applies to each row, so one list holds at most 4,194,294 items, or 8,388,524 in the compiled builder. One object holds at most 2,097,102 keys.
- The tests use small records with lowered limits. No record above 4,000,000 parts has been built, and #141 stays open.
- File formats and contents are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev659 - 2026-12-24

- Added the opt-in Stage 1 `method='conservative-plm'` operator (`atlas.spatial-conservative-transport.v2`) to `PreparedSpatialTransport` ([#138](https://github.com/Atlantispy/atlas/issues/138)). It implements explicit conservative limited-slope FFSL-PLM reconstruction with distance-weighted least-squares gradients, exact dyadic quantisation, eligible-only zero-sum recentering when `V_rem = 0`, donor-included specific bounds (including constant extensive fields), Option A `B - G` sign preservation, `B = 53` floor-down limiting, topological transit ordering (refusing cyclic transit outflow above start volume), and exact coplanar polygon containment for directed-moment face centres.
- `spatial_owner.py` still defaults to `implicit-upwind` (`v1`), whose calculation, matrix build and result path are unchanged. `v1` stays the default until Stage 2 wires exact face vertices/centres, plate displacements, previous end mesh (including restart), packed mesh reading and existing mesh identity.
- Pre-materialisation memory sizing skips `mass_i` and `specific` on the `all_const` fast path and when no active donor has eligible transfers, pre-prices `mass_i`/`specific` (using `_add_profile`/`_sum_profile_bits`/`_div_bits`/`_rational_storage`) before allocation on the non-`all_const` path, and pre-prices `f_elig`, weighted-mean recentering (`dbar`), recentered `dc`, and dependent mass totals `dm`/`dm_u` on `live_lease` before expansion.
- In isolated Stage 1 chain measurements (`T1`, prior `r1` ladder), the `N=160 -> 320` observed order was `1.7051` (`L2 = 0.095%`). No coupled interval, timing, scale, production or scientific acceptance is claimed; `#138` stays open for Stage 2 live wiring. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev658 - 2026-12-24

- Removed several fixed size limits on saving and reopening a mesh or plate layout ([#141](https://github.com/Atlantispy/atlas/issues/141)): 1,000,000 cells, faces, supports, list items or shared values, 4,000,000 links in a plate layout, and 128 MiB of supports saved with the mesh itself. Two separate 1 GiB limits are gone too, one on the estimated length of the mesh as text and one on its packed columns.
- The run's own memory budget still covers the packed columns and the working space used to build them. When the mesh is saved, a list of its supports used to grow before its memory was booked. That list is gone, and its table is now booked together with the data before either is made.
- Saving a plate layout no longer walks the whole layout once just to measure it. No time saving has been measured.
- Other limits stay, including 128 MiB for one support, 4,000,000 nodes for one record and 4 GiB for each interval's store. No world large enough to reach the removed limits has been run, and #141 stays open.
- File formats and contents are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev657 - 2026-12-24

- The heat solver no longer stops with `nonpositive star height` on bent cells whose saved mesh point sees every face ([#138](https://github.com/Atlantispy/atlas/issues/138)). It used to stop when a cell's centre of volume lay on or behind one of its faces. It now measures that cell's face distances from the point the mesh already saves for this purpose.
- Cells that were accepted before follow the same calculation with the same numbers. The affected cells' volume integrals and face weights always use 160-bit arithmetic. If the mesh's saved point can't see every face either, the solver still refuses.
- This was found on a curved test shell with 12.5 m facets, which now solves. Compared with the earlier 25 m run on the same 63 cells, the RMS heat flux error was 3.3 times smaller on interior faces and 3.7 times smaller on boundary faces. The error still exceeds the test's flux allowance.
- No saved interval is known to have met this. `#138` stays open. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev656 - 2026-12-24

- The bundle commands `inspect` and `result` no longer write saved outputs to a temporary folder ([#142](https://github.com/Atlantispy/atlas/issues/142)). They check each one straight from the bundle, one at a time. They still unpack the world and each job's request, initial, prefix and status records.
- Every output is still checked, so a damaged one anywhere still refuses the whole bundle with `INVALID_BUNDLE`. If a bundle has more than one fault, a different one may now be reported first. Replies are unchanged.
- `load` still unpacks and checks everything before it creates the new directory.
- No time saving has been measured. #142 stays open for the desktop application with very long replies and for a real archive over 4 GiB.
- The calculation and file contents are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev655 - 2026-12-24

- Added an opt-in Stage 1 `boundary_width_profile` (`profile='linear-ramp'`, `s(t) = t`) to `PreparedDifferentialTrace` for stationary two-plate endpoint traces ([#138](https://github.com/Atlantispy/atlas/issues/138)). It supports `side` in `('both', 'left', 'right')` with positive finite `width_m` and a non-empty `width_source`, computing exact split-rectangle moments along the declared seam axis.
- The undeclared default sharp path and its trace identity are unchanged: `boundary_width_profile` is omitted from the descriptor when `None`, and query setup, the per-plate loop and the coverage check stay on the sharp branch.
- Stage 1 refuses non-stationary or non-endpoint traces, `component_partition`, `endpoint_checkpoints`, and strip extents outside the box along the declared seam axis.
- The caller must supply the seam axis/coordinate and plate order from the plate network and ensure the strip's box lies physically inside the sphere. Stage 1 neither infers nor validates either against plate polygons or the sphere; that must be settled before connecting production callers.
- No production callers are connected yet. In `StokesAccuracy.test_boundary_width_stage1_linear_strip`, the aligned symmetric `2.5` m `'both'` strip reaches both bulk Stokes solves (opposing and common rotation); the one-sided `2.0` m `'right'` split-cell strip is tested in trace projection and flux only (not in a full bulk flow solve).
- `#138` stays open for bulk convergence, Stages 2–3, moving boundaries, and plate-network seam/containment derivation. No coupled, production or scientific acceptance is claimed. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev654 - 2026-12-24

- A portable New World bundle no longer has a fixed limit on its total size, its number of files or its list of them ([#142](https://github.com/Atlantispy/atlas/issues/142)). The old limits were 256 MiB of data and 8,322 files. Limits on each file and on the number of jobs (32) are unchanged.
- Each list that has to be held in memory is now compared with the memory free at that moment. If the estimate is too high, saving or reading the bundle is refused with `MEMORY_LIMIT`. Loading makes these checks before it creates the new directory. Where the system doesn't report free memory, all the old limits still apply.
- Archives over 4 GiB or 65,535 files use the ZIP64 fields of the ZIP format. This was tested by making a small archive use those fields. No real archive over 4 GiB has been saved or loaded.
- A bundle whose file list is nested too deeply, or holds more than its number of files could need, is refused with `INVALID_BUNDLE` before anything is loaded.
- A bundle command that runs out of memory while preparing its reply, before printing any of it, now gives one clear error. A save or load that had already finished stays in place.
- `inspect` and `result` still unpack the whole bundle to a temporary folder, even to show one output. That stays open in the issue.
- The calculation and file contents are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev653 - 2026-12-24

- A New World job can now ask for many more output times ([#142](https://github.com/Atlantispy/atlas/issues/142)). The saved request, which lists them, may be up to about 64 MiB instead of 64 KiB. That is about 3.5 million long decimal times instead of about 3,000. The replies and a loaded bundle's `ready.json` no longer stop at 2 MiB or 150,000 values.
- A request over 64 KiB must also fit in free memory. If the estimate is too high, the job or bundle is refused with the new code `MEMORY_LIMIT`. Running out of memory while a job runs now gives that code too, instead of a general failure. Where the system doesn't report free memory, the old 64 KiB limit applies.
- Bundles can carry these larger requests. Their other limits are unchanged, including 256 MiB of data and 8,322 files. Raising those is the next part of the issue.
- Requests are checked more consistently. A time wider than 256 bits or options over 64 KiB now give `INVALID_REQUEST` from both the command line and Python. A saved request with damaged JSON in a bundle now gives `INVALID_BUNDLE`.
- In a test, a job with 150,003 uneven times ran, resumed, was saved in a bundle and loaded with every time unchanged. A stand-in replaced the physics and computed only three of its outputs. The Linux and other non-Windows ways of reading free memory have not been run, and the desktop application has not been tried with replies this long.
- Printing a bundle reply can still run out of memory without a clear error. That is also planned for the next part.
- The calculation and file formats are unchanged. `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev652 - 2026-12-24

- When a moving-plate interval's bounds are held as saved bytes and can be read selectively, building its closed graph no longer decodes the table of surface measurements (`physical_measure_receipts`) or encodes it again ([#141](https://github.com/Atlantispy/atlas/issues/141)). The table's bytes are copied straight into the graph. Otherwise the whole record is still read, and a separate identity check may still decode it. In the last saved two-interval run, the table was 376 MB of the 410 MB record in interval 2.
- On this route the step should reserve much less memory. By calculation, reading that record drops from 9.3 GB to about 0.6 GB. The time and memory saved have not been measured in a run.
- If the geometry can't be closed, the replay file still contains the full table. If the shared memory budget refuses the space needed to build that replay, it is left out with a note and the original error is still raised. This doesn't cover a failure while writing the file.
- The calculation and file format are unchanged. In a small test, both routes gave the same graph bytes.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev651 - 2026-12-24

- Saving a compact record no longer stops at 16,000,000 links between its parts ([#141](https://github.com/Atlantispy/atlas/issues/141)). The largest record in the last saved two-interval run had 5.8 million, 4.9 times as many as one interval earlier.
- Building and reopening these records no longer has a separate 256 MiB working-memory limit. It uses the run's own memory budget, which already counted the same bytes. By calculation, for records shaped like that one, the old limit would have stopped the compiled builder at about 980 MB of JSON. Reopening could handle at most about 1.05 million parts.
- A record that doesn't fit the run's budget is still refused with a memory error. The limits of 4,000,000 parts in one record and 32 MiB of working memory for one row are unchanged.
- One test record with 16.8 million links and 1.05 million parts was packed by the compiled builder, reopened and written back out. The bytes matched the input. The builder reserved up to 329 MiB.
- Larger records can now use more memory while they are built. No full interval has been run with this change.
- The calculation and file format are unchanged. An unused segment-size constant was also removed.
- `atlas-shared` remains at `0.1.53`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev650 - 2026-12-24

- When stage timing is on, the recorder now also saves how many memory blocks Python has allocated ([#139](https://github.com/Atlantispy/atlas/issues/139)). A new checkpoint, `heat-owner-call-bound`, falls between preparing the heat call and starting it.
- These readings should help narrow down why a recorded run held about 2 GiB after its second interval. They can't settle it alone. The count is a number of blocks, not bytes, and doesn't include memory that libraries such as NumPy allocate for themselves.
- If the count can't be read, it is left empty and the other memory readings are kept.
- The calculation and memory policy are unchanged. The cost of the extra recording has not been measured, and no run has used the new readings yet.
- `atlas-shared` is now `0.1.53`. The package versions change W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev649 - 2026-12-23

- The heat solver no longer stops when its matrix is on disk and one block needs more than 16 MiB ([#139](https://github.com/Atlantispy/atlas/issues/139)). The in-memory route had no such limit. By calculation, two neighbouring cells sharing 100 faces reached the limit at about 580 different faces. No saved world has been checked for cells that large.
- The memory meter is now told how much the largest block needs. If that doesn't fit, the run still stops with a memory error. On the direct route, that amount stays reserved until the coarse matrix has been factorised.
- The calculation is unchanged. In a small test, results from memory and disk are identical.
- The solver releases each pair's product and row references before starting the next pair.
- `atlas-shared` remains at `0.1.52`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev648 - 2026-12-23

- In a guarded run, the heat solver now chooses between memory and disk by the real memory left ([#139](https://github.com/Atlantispy/atlas/issues/139)). It used the bookkeeping budget, which can be several times larger than the memory the run may use. A large world could then be stopped before the solver moved anything to disk.
- The three matrix arrays and one of the two sets of solver vectors (Z) go to disk when they are larger than a quarter of the memory left, even if they would just fit. The other set (V) goes to disk when it and the rest of the step would not fit. Disk can be slower. No time or memory was measured on a real run.
- Only the `l2-sa-fgmres` solver, used on large worlds, can move its vectors to disk. Other solvers keep them in memory, so there only the matrix arrays can move.
- If the free memory can't be read, arrays go to disk. The guard still stops a run that passes its limits.
- When V moves to disk, the last digits of the heat result can change, so with `l2-sa-fgmres` they can now depend on how much memory was free. In a small test, memory and disk agreed to within the test's 1e-12 tolerance.
- Heat steps on the direct route (`direct_hho_k2`) now record where the three matrix arrays were kept (`heat_stores`), beside `krylov_basis`.
- Deciding whether a helper process fits beside the heat step works as before.
- `atlas-shared` is now `0.1.52`, with `WorkBudget(rss_cap_bytes=...)` and `real_room_bytes`. The package versions change W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev647 - 2026-12-23

- The volume of each region in a new world is now measured to within 0.01%, not 0.1% ([#140](https://github.com/Atlantispy/atlas/issues/140)). This sets how the starting mass and heat are shared out, so new worlds store slightly different starting values from earlier releases. A saved world keeps its own setting.
- The error allowed for one region no longer shrinks as the number of regions grows, whenever the 0.01% limit alone keeps the total within its allowance. Otherwise the total is divided equally, as before.
- **Cost:** two regions measured at the new limit, with the `0.1.0.dev620` code, needed 1.75 and 5.76 times as much work. The first interval may take longer. That has not been timed. Later intervals reuse the saved measurements.
- This applies to every new world. There is no lower-accuracy option yet ([#137](https://github.com/Atlantispy/atlas/issues/137)).
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev646 - 2026-12-23

- A New World job can now save more than 256 outputs ([#142](https://github.com/Atlantispy/atlas/issues/142)). The fixed count and the 64 MiB limit on a job's total results are gone.
- **Still limited:** the request that lists the times stays at 64 KiB, about 3,000 long decimal times or, from the command line, 9,990 short ones. So 4,500 outputs at 1 Myr spacing may not fit yet. A bundle still holds at most 8,322 files and 256 MiB, including the world. Saving now refuses a bundle that would be too large to load.
- The saved output files are now the record of progress. `prefix.json` is written once instead of after every output, as `atlas.new-world-evolution-prefix.v2`. An output saved just before a crash is counted and kept. A resumed job that is cancelled straight away no longer reports 0 saved outputs.
- Older saved jobs and bundles still open, and older jobs resume to the end of their own schedule. Older Atlas versions can't continue a new job.
- A v2 job no longer records a digest of each output file before it is bundled. [Integrity and recovery rules](tectonics/docs/NEW_WORLD_EVOLUTION.md#integrity-and-recovery-rules) explains what is still checked.
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev645 - 2026-12-23

- A joined stock history (W08) no longer stops when an output's record passes 512 KiB ([#138](https://github.com/Atlantispy/atlas/issues/138)). Each output now stores only its own event and transfer. Before, it repeated every earlier one, and each restart added them all up again.
- The heat totals are carried exactly from one output to the next, so stopping and restarting doesn't change them. The published totals are still the correctly rounded sum of every heat entry. The closing mass and heat balances are still checked on saving and on restart.
- The output, checkpoint and exported route are now `atlas.w08-output.v2`, `atlas.w08-checkpoint.v2` and `w08-joined.v2`. `transfer_history` and `applied_event_ids` are replaced by `transfer` and `event_id`. Without a store, the final output no longer holds the whole history. [W08 workflow](tectonics/docs/W08_JOINED.md) shows how to keep every receipt.
- A saved W08 history from another release was already refused, and still is.
- Other costs still grow with history length: reopening a store reads one header for each earlier output, and the whole schedule is held in memory. No timing was taken.
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev644 - 2026-12-23

- Opening an I02 clock no longer builds and compares the full list of step times ([#138](https://github.com/Atlantispy/atlas/issues/138)). Creating or opening the ledger already makes that check, and still refuses a schedule whose steps can't be told apart. No timing was taken.
- The documents no longer allow a separate 1% velocity error when a coupled plate motion is replaced by a simpler one. The owner withdrew it. Any difference now counts as error in each affected result, under the margins in [#123](https://github.com/Atlantispy/atlas/issues/123). [Replacing a coupled plate motion](tectonics/docs/I02_WORKFLOW.md#replacing-a-coupled-plate-motion) keeps the comparison method, which is not implemented. No code used the allowance.
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev643 - 2026-12-23

- Removed fixed component-count and measurement-store limits on starting worlds ([#141](https://github.com/Atlantispy/atlas/issues/141)): `fresh_interval_driver.INITIAL_PARTITION` sets `max_components` to `None`, `prepared_interval_driver.MAX_PARTITION_COMPONENTS` and `runtime_joined_control._advance_current_interval` default to `None` (dropping the redundant internal type check), and `differential_geometry.py` skips the three upper-bound checks when `max_components is None` while keeping empty-region refusal intact.
- `ComponentRegistry` drops the `<= 256` ceiling while retaining `max_components >= 1` and `1 <= len(rows) <= max_components` for public and deserialisation integrity. `evolution3d.py` clarifies the comment on its allocation charge (`len(composition_values)` components plus 64 history slots). Composition memory still scales as `O(rows * cells)`.
- `fresh_interval_driver.MEASUREMENT_CACHE['max_store_bytes']` is raised from `128 MiB` to SQLite's 4096-byte page format ceiling (`(2**32 - 2) * 4096`, `17,592,186,036,224 B`), which pre-allocates nothing on disk. Real disk exhaustion continues to map `SQLITE_FULL` to `StoreError` with rollback inside `storage.py`.
- Because `max_components` is hashed into `support_id`, `partition_id`, `bounds_id`, `owner_id`, `workflow_id` and `iteration_id`, switching defaults from `4096` / `8192` / `65536` to `None` produces new IDs. Physical parity is verified on the two-plate fixture with derived-reference mapping; for larger starts it rests on the code trace showing only those three comparisons read the value (no full joined or prepared interval run has been executed). Existing sealed runs stay reproducible on their pinned source, and explicit positive integer caps remain enforceable.
- Focused checks (`test_partition_component_limits.py`) cover aggregate (`:4126`), intermediate Boolean (`:3009`) and interval (`:4473`) partition paths, `4096` vs `None` physical parity on the two-plate fixture with derived-reference mapping (no full joined or prepared interval run), both `DifferentialPartition.restore` and `from_compact` restore routes, a `257`-row `ComponentRegistry` round trip, and a tiny `ArrayStore` round trip under `MEASUREMENT_CACHE` policy (`StoreLimits`). An accepted real starting world just above `4,096` components remains open on `#141`, alongside saved-file limits (`4 GiB` compact store, `128 MiB` segments, table node/edge caps, `1 GiB` / `100,000` endpoint checkpoints and `64 MiB` receiving capture).
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev642 - 2026-12-23

- An I02 column history can now last longer than 1e14 s, about 3.2 million years ([#138](https://github.com/Atlantispy/atlas/issues/138)). The limit came from one test case, and no physical or numerical reason for it was found. The stretch, temperature and temperature-step guards are unchanged.
- Accepting a longer duration does not make it accurate. A trial lasting 1e16 s completed with closed accounts and met four of the five time-step gates. Its plastic history changed by 3.89e-4 between 128 and 256 steps, against a gate of 1e-4. [Long durations](tectonics/docs/I02_COMMON_STATE.md#long-durations) gives the figures and what was not tested. Compare two step counts for long runs.
- The accepted I01 finite-admission check keeps its own 1e14 s limit.
- A saved history that passes 1e14 s is now reopened and continued in the tests.
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev641 - 2026-12-23

- A saved I02 history can now declare more than 1,024 calendar events, and a W03 water column can take more than 1,024 loads ([#138](https://github.com/Atlantispy/atlas/issues/138)). Neither limit came from physics. A saved calendar must still fit in the store's record limit, which is 1 MiB by default.
- An empty W03 schedule is still refused, and an unsupported calendar event still stops the history before it.
- A new test saves, reopens and continues a history with 1,025 calendar events.
- `atlas-shared` remains at `0.1.51`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev640 - 2026-12-23

- Optional rolling worker pools now adapt width dynamically to both OS free memory and the run's launch-fixed RSS cap ([#139](https://github.com/Atlantispy/atlas/issues/139), Slice 1). Under pressure, idle workers are stopped and busy surplus workers are retired or handed back; as headroom returns, width recovers by `+1` per recheck. Transitions reuse the existing `workers` scheduling-log row from `#134`, carrying source, state and limiting resource.
- Interval 1's pressure-wall stage now carries the same launch-fixed RSS cap as ALE in adaptive mode.
- A failed memory reading at first session open delays optional worker starts instead of stopping the interval, while unconfirmed worker stops still surface.
- Synthetic and injected-monitor tests verify scheduling, adoption/decline, synthetic payload parity and JSON-serialisable summary counters (persisted in `differential-parallel-NN.json` on live runs); actual scientific output parity under live pressure, restored checkpoint state, live worker peak memory and whole-interval timing are not yet measured (Slice 2 and live pressure evidence remain open in `#139`). `atlas-shared` moves to `0.1.51`, and the tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev639 - 2026-12-23

- Runs are no longer limited to 256 steps ([#138](https://github.com/Atlantispy/atlas/issues/138)). The limit was copied into the column, regional, spreading, extension, shortening, transform, underthrust, surface, water and joined-history routes, and into saved histories. No scientific reason for the number was found. Each physical guard on step size is unchanged.
- A caller can still set `max_steps`, and a run that reaches it is refused. The regional workflow now has no such limit unless one is given. An I02 column policy must still give one, and it can be any positive whole number.
- The retained collar workflow no longer re-reads its whole saved chain after every step. It continues from the interval it already holds, and restores saved arrays only when there is a newer one.
- The check that every step of a fixed schedule has its own time no longer keeps a list of all the times.
- Saves from the smaller W05, W06, W08 and W09 routes, and dated or joined histories, made before this version are not reused, because the limit was part of their identity. They are computed again.
- Some limits remain: 256 outputs in a New World job, 1,024 ordered loads in W03, 1,024 calendar events, the 1e14 s (about 3.2 million year) range of the column model, and a 512 KiB record for each output of a joined stock history. That record repeats the earlier events, so it can end a long joined history before memory does.
- Tests now cross 256 steps where they used to require a refusal. New tests cover a history of more than 256 steps that is saved, reopened and continued, and the collar workflow's reads.
- `atlas-shared` remains at `0.1.50`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev638 - 2026-12-23

- A run started with `--run-profile stages` now also records how each interface, wall and endpoint pass shared its work ([#134](https://github.com/Atlantispy/atlas/issues/134)): its settings and stored timings, every piece with who worked it out and how long it took, every batch with its pieces, and each change in the number of workers. Kept workers report the time of each piece.
- Full garbage collections in the main process are recorded with their length. A pause is placed between two pieces, not matched to the piece it slowed.
- The rows use the existing `dev-stage-timing.jsonl` file. They wait in memory and are written with the next checkpoint, or sooner if they fill their space. If the file nears its size limit, rows are dropped and counted, and checkpoints continue. The file's `mode` is now `completed_subsection_checkpoints_and_rows`.
- Nothing is recorded, and workers send no extra times, when stage timing is off. The scheduling rules are unchanged, but they use measured times, so a recorded run can make different choices from an unrecorded one. The cost of recording has not been measured on a full interval.
- Not recorded: pieces of an interface pass that has no schedule, restored pieces that were never offered to a worker, and single pieces inside endpoint-volume or one-shot workers.
- `atlas-shared` moves to `0.1.50`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev637 - 2026-12-23

- Physically ordered geometry closure now applies a secondary preference that keeps undecided `[0, tiny]` end volumes at zero when feasible (using `±3` start costs against `+1` end costs when preferred starts are supplied so the starts-only L1 objective stays unchanged), then resolves remaining optimal-face ties by exact lexicographic Chebyshev minimax sharing (`#131`). Equal relative share of an edge's admissible range is a neutral tie-breaker where geometry cannot decide, not evidence of the true physical flow.
- Stage-2 scratch accounting now covers segment sums, lifted twin segment products, `split_components` bounds and `net` sums, `_uncertain_end_edges` sums, and live solution slices before `_ChildArena` exits, unwinding obsolete `trial_edges`, `x_sol`, and `alpha` reservations per iteration instead of retaining them across rounds.
- Transport ordering (`PreparedSpatialTransport`) strips retrieval `chart` tokens via `_physical_cell_keys(..., include_chart=False)` and, only when chart-free keys collide, breaks ties uniformly by exact `(start, end, sorted inflows, sorted outflows)`, still falling back to `_equivariant_gmres` on residual ties or `None` keys. Material fields and neighbour identities are not part of that secondary key.
- The unique unordered fallback (`#88`, `problem is None`) is unchanged and its metadata omits minimax and undecided-end wording.
- On the two saved regional intervals (same augmented positive non-total face scope, combining physical transfers and finite exchanges), total positive non-total faces moved from `978` (`862` physical + `116` finite) to `984` on IV1 and remained `1,248` (`1,076` physical + `172` finite) on IV2. The longest exact face fraction grew from `4,371` to `4,704` bits on IV1 and from `79,327` to `158,258` bits on IV2; total canonical JSON size fell slightly (`95.5` to `93.6` MB on IV1, `460.4` to `458.7` MB on IV2). Time cost of the new step was not measured and should be recorded from the next ordinary run through existing timing.
- Added permanent regression tests for the coupled-island minimax path, undecided-end handling, mixed chart-free transport tie-breaking, and Stage-2 scratch accounting and budget refusal, plus updated `tools/verification-checks.json`, `docs/SHARED_ENGINEERING.md`, and `tectonics/docs/how-it-works/06-physical-integration.md`.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev636 - 2026-12-23

- Heat geometry read from a compact mesh now computes each cell-to-face distance in whole numbers and reduces it once. The offsets are computed as before, and every stored value is identical.
- Building the geometry of three saved meshes took 14.1%, 22.3% and 23.4% less time than in dev633, with four builds per version on one core. The largest fell from 29.90 to 22.89 seconds. These are times for this step alone; the saving over a whole interval was not measured.
- Memory rises, because each face keeps the whole numbers until the cells are done. The median peak per process grew by 4.6% to 5.1% (1,412 to 1,483 MB on the largest mesh). Peak booked memory grew by 5.7% to 6.7% (2,072 to 2,210 MB), so a build that only just fitted its budget before can now be refused.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev635 - 2026-12-23

- Removed four fixed limits of 10,000 on the boundary trace's squared error and reaction work ([#125](https://github.com/Atlantispy/atlas/issues/125)). No derivation of the number was found in the code that used it. It could admit errors far above plate speed on short steps, yet reject the boundary trace in a million-year Earth-sized test case.
- Runs now record both quantities without refusing a trace for their size. A caller with a real physical budget can still pass one, and a trace that exceeds it is refused.
- Each record also gives the squared rigid plate velocity over the same faces, so the error can be judged against the motion. On the Earth-sized test world the squared error is 3.8% of it for one second and for one million years. This scale depends on the reference frame.
- The computed trace and its error bounds are unchanged. An interval solution saved by an earlier version is computed again. A regression test covers the million-year step.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev634 - 2026-12-23

- Fixed a gap that could open in the thermal mesh at the inner sphere. A piece of rock too small to get its own cell can still lie between the sphere and the flat facets, so its neighbours left a hole. The mesh now adds grid lines there until the facets meet the sphere ([#129](https://github.com/Atlantispy/atlas/issues/129)).
- Both shells that showed the gap now close, with one extra grid line each. Two of the three saved regional meshes were checked with only their own grid lines, and need no extra line. The third was not checked.
- The new pass adds about 13.4 s on one core to the largest saved regional mesh (4,446 supports, 35,194 pieces without a cell) and reserves 22.4 MiB at its peak. The pass was timed on its own, not in a whole mesh build.
- Added regression tests for the closed shell and for the end of an interval in which the split turns.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev633 - 2026-12-23

- Added a reference plate for Earth's ocean floor, model HWR-2 of Holdt, White and Richards (2025), with the depths it was fitted to ([#128](https://github.com/Atlantispy/atlas/issues/128)). The frozen W06 plate is synthetic and made ocean floor older than 120 Ma about 1.3 km too shallow.
- With the published plate, Atlas's existing functions put 64 of 65 depth bins and all 50 heat-flow bins inside their quartiles. The W06 plate manages 1 and 24. The published plate was fitted to these depths, so this is calibration, not independent validation.
- The equations, the W06 cases and their results are unchanged. No generated world uses the new plate yet. A regression test covers it.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev632 - 2026-12-23

- Documented three limits in `tectonics/docs/how-it-works/06-physical-integration.md` for enclosing both directions of flow through a moving face in one step: a contact that opens and closes inside the step can get a lower bound of zero if the split limit is reached first (in the tested cases with a known volume, the bounds still contained it, but the requested width was not met); separately, a check before any splitting refuses a face on inability to certify one radial chart over the step, asking for a shorter time step; and on the tested contacts whose flow reverses on the symmetric line `u = v`, the split at the event did not run and the step was halved at its midpoint instead.
- Documentation only; no solver or production code changes. `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev631 - 2026-12-23

- Clarify in `tectonics/docs/how-it-works/06-physical-integration.md` that minimum-L1 geometry closure can have positive-dimensional ties broken by physical rank (including `chart` and geometry ordering), that `dual_measures.transport_audit` verifies discrepancy and L1 contraction rather than routing uniqueness or physical destination, and that equal-key fallback refusal occurs only when the residual test finds a flow-changing optimal cycle.
- Record conservative summed absolute face-flow tie bounds for the two saved fixed regional interval problems inspected (`< 7e-17 m³` over 946 face edges carrying about 328.5 m³ in IV1, and `< 4e-16 m³` over 1,193 face edges carrying about 326.4 m³ in IV2), noting that the 17 start-volume entries in the IV2 tied group are expanded arcs and that these bounds make no physical-destination, relative-accuracy, or global tie-policy claim.
- Documentation only; no solver or production code changes. `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev630 - 2026-12-23

- A heat step on a single cell with a fixed-temperature wall no longer refuses solely because rounding moves the stored temperature outside the unprojected wall bound ([#130](https://github.com/Atlantispy/atlas/issues/130)). `hho_k2_finish.py` (`_row`, `admissible`, and `arm`) now aligns with the live `r2` `public_float.enclosed` publication contract: the direct unprojected `floor`/`ceiling` rejection was removed from `admissible` and `_row`, the unused `cap`, `floor` and `ceiling` parameters were removed from `_row`, and an unchanged active set in `arm` can issue at the inner iteration limit when `admissible` passes even if `converged` is false. `self.floor` and `self.ceiling` still clamp `self.lo` and `self.hi` and remain inside `converged`; a changed active set still exits the inner loop without that test.
- The contract is the projected endpoint formula in `public_float.enclosed`: `_rounded(public, c*lower)/public(c) <= t <= _rounded(public, c*upper)/public(c)`. In `hho_k2_finish.py`, `admissible` compares `self.projected`, while the snapshot reader calls `public_float.enclosed`. The projection helper specifies monotonicity of round-to-nearest and division by a positive double, not a universal one-ulp bound; in supported fixed-wall cases this can place a published temperature up to `1 ulp(T_w)` beyond `T_w` while its exact heat content stays inside the allowed interval. Removing the direct `floor`/`ceiling` rejection also applies to the `select` pass-through (`raw=True`); moving excess above `1e-9` still rejects only `raw=True`, not corrected arms.
- On the `18,000`-row `dev336` single-cell fixed-wall sweep, refusals fell from `778` to `0` (`18,000` `issued_F`, `0` `exact_Q_flux`), with `1,691` issued cases outside the stricter legacy `r1` comparison (`913` before, plus the `778` previously refused). On the `9,000`-row seed-7 `wall.py` sweep, refusals fell from `431` to `0` (`947` outside legacy `r1`, up from `516`). All `16` coupled insulated cases were bit-identical before and after (each converged on solve 1 with `issued_F`, so none reached the unconverged exit or `adjacent()`). Passing checks do not establish scientific or production acceptance.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev629 - 2026-12-23

- Fixed the boundary-velocity solve of a partitioned regional box refusing Earth-size worlds ([#125](https://github.com/Atlantispy/atlas/issues/125)). Its two kinds of equation were in units that drift apart with face area and duration, so an Earth-size face over one second reached a condition number near 4 × 10²¹ against the unchanged limit of 10¹².
- One power of two now restates the mass equations of all three velocity components. The same worlds solve at condition numbers of 37 to 227, and their velocities agree with a 1,000-bit solution to about 1 part in 10¹⁴. A 100 m world still passes, and its velocities change by up to 2 parts in 10¹⁵.
- This corrects the refusal; it does not make velocities more accurate. Boundaries without a partition are unchanged. Where rounding changes a partitioned trace, its record gets a new identity and saved solutions that depend on it are recomputed.
- At about 2 cm a year, an Earth-size interval of one million years now gets past this solve but exceeds the separate fixed limit on trace error at a 2 × 2 × 2 grid. That limit is unchanged.
- A refused condition check now reports the singular values it used instead of calculating them again. A regression test covers the solve at two world sizes.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev628 - 2026-12-23

- Initialised `_pose_memo_version = None` on the `_FakeWorker` stand-in in `test_schedule_parent_reasons.py` to match real workers when `_sync_pose_memo` runs after another test populates `D.W._pose_memo`.
- Production code and worker behaviour are unchanged. `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev627 - 2026-12-23

- Joining the thermal mesh does less work for each face. A face polygon already turns at every corner, so its corners are no longer sorted and tested again before it is placed in 3D.
- The centre of a face is now summed in two directions instead of three. The third coordinate comes from the plane the face lies on. The arithmetic is exact, so faces, areas and centres are identical.
- Assembling the mesh from all 4,446 saved IV2 supports took 11.5% less time than in dev625 with six workers (17.6 s against 19.9 s, two runs each). All four runs wrote the same mesh. The effect on a full run has not been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev626 - 2026-12-23

- When preparing heat calculations from an Atlas compact mesh, the reader now uses the cell geometry established during mesh construction. It skips repeating the area closure and first moment checks and still checks how faces connect to cells.
- The JSON reader keeps both geometry checks. The effect on run time and peak memory has not been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev625 - 2026-12-23

- Measuring how much memory to book for a saved row now takes about half as long. Text is measured where it stands, without a function call and a generator step for each string. The answers are identical, so bookings don't change.
- On 6,000 saved interface records the measurement took 10.8 microseconds each, down from 21.3, in a rough one-core check. The effect on a full run has not been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev624 - 2026-12-23

- When the scheduler decides whether moving-interface contacts are worth sending to a worker, it now counts the time the parent saves on contacts with a known exact answer. Before, it counted those as saving nothing and kept too much work on the parent. This changes which process does the work, not the results.
- In one replay of the saved IV2 enclosure on each version, with six workers, the interface phase took 72.3 seconds, down from 111.9 in dev623 (35.4% less). The parent handled 7,550 contacts itself, down from 28,103. Workers used 230.8 processor seconds, up from at least 164.6, in 603 batches instead of 127. One dev623 batch did not record its time, so the increase is at most 66.22 seconds.
- The size of that saving is uncertain. The old version ran first, the order was not reversed, and both runs started without saved class timings, unlike a real chain. The wall phase was also 21.6 seconds faster, though this change doesn't touch it, so the whole enclosure's 53.4 seconds is not claimed.
- Sampled peak memory across all processes was 5,684 MiB, up from 5,236 (8.6%). The peak ended with a jump of 376 MiB in the main process, seen in one sample in the closing step. Samples were 0.25 seconds apart, so its duration is unknown.
- The samples also missed the old version's highest point. The operating system recorded a main process peak of 2,998 MiB in dev623 and 2,945 in this version, but not when either happened. The other processes, mostly workers, held up to 2,761 MiB together in the samples, up from 2,628 (5.1%). Adding the two gives 5,706 MiB, up from 5,627 (1.4%). That sum is only an estimate, because the peaks may not have coincided.
- Across all processes, the highest level held for three samples rose 1.3% (5,212 to 5,281 MiB) and peak committed memory rose 1.4%. Within the interface phase, the sampled peak rose 1.7% (4,839 to 4,921 MiB) and the level held for three samples rose 1.9% (4,825 to 4,918 MiB). Peak logical bookings rose by 39,185 bytes.
- Both replays gave identical bounds and surfaces, and all 38,620 interface records were identical.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev623 - 2026-12-23

- When no component of a support has booked volume, both thermal mesh passes now skip it without building its voxel, radial layer or volume query. Its components are still listed as unbooked, in the same order.
- 3,520 of the 4,446 supports in the saved IV2 end mesh are skipped this way. Time spent on them over both passes fell from about 0.45 to 0.02 seconds in a rough check, not a controlled timing.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev622 - 2026-12-23

- The run queue now saves a tracked run's measured memory peak under that run's own command. Before, these runs were saved under the name `RUNQ_LOCK`, so later runs of the same command couldn't use the figure. Run limits and memory checks are unchanged.

## 0.1.0.dev621 - 2026-12-23

- The volume cutoff test now uses one initial worker so it can reach its assertion on runners limited to one worker. Production worker limits are unchanged.

## 0.1.0.dev620 - 2026-12-23

- When thermal mesh assembly looks for faces that touch, it now uses ordinary floating-point bounds to rule out pairs that share no area. The exact clip runs only for pairs the bounds can't settle. In a capture of 36,407 pairs from saved IV2 supports, this settled 35,077 of the 36,023 pairs that share no area and none of the 384 that do.
- Assembling the first 600 saved IV2 supports took a mean of 13.08 seconds, down from 20.60 in dev618 (36.5% less), with two runs each and six workers preparing supports. The whole replay took 31.43 seconds, down from 38.60 (18.6% less). Joining pieces and preparing supports each took about 2% longer in the same runs, though this change touches neither. Sampled peak memory stayed within 0.1%.
- Replaying all 4,446 supports gave identical ordered records in both versions. That replay was not timed. The comparison excludes cold setup, collars, face classification and packaging, and gives no interval time.
- Each pair tested charges work units. On all 4,446 supports the total fell from 48.1 to 33.3 million. A pair that still needs the exact clip costs slightly more than before.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev619 - 2026-12-23

### Documentation

- Explain how Atlas builds the thermal mesh and when it can reuse geometry calculations.
- Describe how processor allocation and memory limits affect worker scheduling.
- Explain when bounds establish a rounded result and how arithmetic order can affect heat calculations.

## 0.1.0.dev618 - 2026-12-23

- When GMP workers prepare aggregate thermal meshes, they now use the exact volume calculated with each clipped piece's first moment. This removes a second volume calculation and retains the predicate work charge.
- In a single-core replay against dev616, we sampled every fourth non-empty saved IV2 support row. Each pass processed 228 booked supports and 4,409 pieces. Summing the median time for each support over six passes per version gave 10.984 seconds, down from 11.542 (4.83% less). The median pass took 11.034 seconds, down from 11.611 (4.97% less). The reduction narrowed across three old/new/new/old blocks from 6.11% to 4.73% to 3.75%.
- All twelve passes matched on reply headers, encoded pieces and metrics, work units and peak worker bookings. Timing covers only the worker's `_answer` call with precomputation enabled. It excludes process setup, dispatch and parent assembly. It gives no whole-mesh, interval or physical memory saving.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev617 - 2026-12-23

- After a moving interval, the test for empty carried charts no longer visits boxes that the parent partition already proved empty. It tests the chart's own parent boxes, the collar box and the excluded cells. It skips a parent box saved with exactly zero end volume by one proof of the whole box under the same cuts. Charts whose cuts were merged since the measure never skip one. After an initial state it still tests every candidate box.
- Missing or partial end-carry saves cost extra proofs but do not change which charts remain. The rule can drop an empty chart that dev616 kept because its test of an already proved box was undecided. Partition identity could then differ from dev616.
- On end measures rebuilt from a saved IV1 run, filtering 489 charts with every measure present took a median of 2.78 seconds on one core, down from 7.31 in dev616 (62.0% less), with two runs each. Proofs fell from 13,344 to 1,668. Both versions kept the same 314 charts and cut prefixes in the same order. Peak logical bookings in the replay fell from 296 to 136 MB, which is not a measure of physical memory. The comparison excludes opening the store, collecting the parent and finding merged cuts. It does not compare issued partition IDs and gives no interval time.
- The `chart_carry` statistics list the new `exact_zero` reason under `misses_by_reason`. It marks a chart with no saved positive box whose last box read was a saved zero, so it does not mean that a save was missing.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev616 - 2026-12-23

- High-precision heat cells now form their larger 160-bit matrix products in compiled code. The kernel rounds each multiplication and addition separately, in NumPy's order. An exceptional arithmetic flag such as overflow hands the product back to Python. Ordinary cells use the same operations as before.
- On 40 high-precision cells from a saved IV2 mesh, building the cells took 2.461 seconds on one core, down from 2.845 in dev615 (13.5% less). With six threads it took 1.701 seconds, down from 2.101 (19.0% less). These are sums of each cell's median over eight passes, and every cell had a faster median. The comparison covers warm builds of these cells only, on a computer in light use. It records the chosen thread width but not the threads that ran, and gives no interval time.
- Stiffness and mean weights keep the same bytes in all 2,156 cells built for two saved meshes, 720 of them high-precision. Four small grids forced to 160 bits also give the same stiffness, temperatures and fluxes.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev615 - 2026-12-23

- The compiled last step of high-precision heat cells now computes only the upper half of the symmetric stiffness matrix and copies it across. The Python route still computes both halves, then keeps the upper one the same way. An arithmetic flag raised only in the lower half no longer sends the compiled route back to Python.
- On 40 high-precision cells from a saved IV2 mesh, building the cells took 2.852 seconds on one core, down from 4.025 in dev613 (29.1% less). With six threads it took 2.087 seconds, down from 2.354 (11.3% less). These are sums of each cell's median over eight passes. Every cell had a faster median except one with six threads (0.03 ms slower). The last step alone took about half the time in both. The comparison covers warm builds of these cells only, on a computer in light use. It records the chosen thread width but not the threads that ran, and gives no interval time.
- All 720 high-precision cells of two saved meshes keep exactly the same stiffness. On small regular grids forced to 160 bits, entries below the diagonal change by up to 8.9e-16. Solved temperatures there are identical and one of 288 solved fluxes changes by 6.9e-18.
- The check inventory now lists both mesh worker tests, including the one added in dev614.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev614 - 2026-12-23

- For aggregate thermal meshes, GMP workers now compute each piece’s exact volume, first moments and projected faces while they still hold the clipped geometry. The parent matches faces and combines pieces in the same order.
- Replaying all 4,446 saved IV2 supports through assembly and aggregation took 54.28 seconds on average, down from 69.98 in dev612 (22.43% less wall time). All four passes used six workers and produced identical ordered records, errors and work counts. The comparison excludes cold setup, collars, face classification and packaging.
- Moving work to the workers kept combined processor time roughly flat (101.7 to 102.3 seconds). Mean peak logical bookings rose from 5,142 to 5,181 MB on a 31 GiB ledger. The largest concurrent reply file sample rose from 5.7 to 21.9 MB. Mean sampled peak memory across processes fell from 1,551 to 1,476 MB resident and from 1,529 to 1,290 MB private.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev613 - 2026-12-23

- High-precision heat cells now solve their small dense systems in compiled code instead of Python. The compiled solve does the same 160-bit operations in the same order. The Python solver takes over for a zero pivot or an arithmetic flag.
- In a sample of 40 high-precision cells from the saved mesh of the second interval, on one core, building them took 9.5% less time than in dev611: 4.108 seconds instead of 4.539, adding up each cell's median over eight alternating passes. All 40 cells were faster. The time excludes ordinary cells and about 0.45 seconds to compile the solver once in each process.
- All 20,288 solves for the 720 high-precision cells in the saved first and second interval meshes match the Python solver exactly, including rounding direction. The sample's stiffness and cell moments keep the same bytes.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev612 - 2026-12-23

- When no component of a support has booked volume, the thermal mesh now records the unbooked cells in order without reading pose constraints it will never use. Supports with booked volume still follow the existing constraint checks.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev611 - 2026-12-23

- High-precision heat cells no longer sum each face's cell moments over its quadrature points a second time. They now come from the face projection, which has just been solved from the same moments. Ordinary cells don't change.
- In a sample of 40 high-precision cells from the saved mesh of the second interval, on one core, the median time to build all 40 was 4.501 seconds instead of 4.573 (1.6% less), and the median processor time 4.398 seconds instead of 4.516 (2.6% less). There were six runs per version in three ABBA blocks against dev610. This is weak evidence of a small gain. The ranges overlap, and dev610 was faster in one of the six neighbouring pairs. The means differ by 6.5%, but two slow dev610 runs account for most of that.
- For all 720 high-precision cells in the saved first and second interval meshes, built at a conductivity of 3.1, the stiffness and cell moments keep the same bytes. Results can still differ by rounding. On four small regular grids forced to high precision, about 44% of the stiffness entries changed. The largest absolute difference was 8.9e-16. The summed error against a 400-bit reference rose on three grids, at most from 9.6e-14 to 1.7e-13 over 57,132 entries.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev610 - 2026-12-23

- When the thermal mesh joins pieces into cells, it now uses the exact volumes, moments, face centroids and area vectors that assembly has just calculated. It used to read most of them back from their text records and multiply each centroid by its volume again.
- Assembling and joining the pieces of every eighth saved support from the end of the second interval (556 of 4,446) took 7.043 seconds on one core instead of 7.739, or 9.0% less, and 9.2% less processor time. These are means of six runs per version in three ABBA blocks against dev608. Joining alone took 1.630 seconds instead of 2.377. The slowest new run was faster than the fastest old one, and all twelve runs gave the same cells and faces.
- A separate comparison on all 4,446 supports also gave the same cells and faces, and showed the memory cost. Private memory rose by 1,053 MB during the step instead of 956, and its peak memory reservation was 2,909 MB instead of 2,574. The kept values are released once the pieces are joined.
- Both comparisons leave out the collar cells and measure this step alone. They give no whole-mesh or interval timing, and no interval memory peak.
- Six line links in the shared engineering index pointed to the wrong line and are corrected.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev609 - 2026-12-23

- After witness refinement the differential thermal mesh can send work to workers once 64 eligible supports are waiting. The parent keeps support order, handles supports without booked material and computes missing replies locally. Workers close before face matching.
- Replaying the second pass over 4,446 saved supports from the end of the second interval took 15.74 seconds on average with six workers and a parent, down from 34.88 seconds in serial on dev608 (54.9% less). One ABBA comparison gave two runs per version. Workers handled all 926 eligible supports. All four runs produced the same 17,534 pieces in order and used 19,512,296 work units. The replay used preloaded supports and a warm pose cache. It included worker startup and shutdown and excluded face matching. It measures this step alone and gives no whole-mesh or interval timing.
- The faster replay used more processor time and memory. Recorded parent and worker CPU time totalled about 48 seconds per run against 35 in serial. Sampled peak resident memory across the processes rose from 876–877 MB to 1,742–1,746 MB and private memory from 845–846 MB to 1,474–1,477 MB. Peak memory reservations rose from 367 MB to 5,142–5,154 MB. The replay used a 31 GiB work budget with the manual resource setting of seven cores and 8 GiB.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev608 - 2026-12-23

- High-precision heat assembly no longer multiplies each local solve's matrix by its answer. That product is the solve's own right-hand side, apart from 160-bit rounding, so the right-hand side is used instead.
- An instrumented copy of the assembly gave the same stiffness bytes with and without the product for all 486 high-precision cells of the saved second-interval mesh and all 234 of the first interval's. The starting mesh has none.
- Regular grids can differ by rounding. On four small test grids forced to 160 bits, the largest stiffness difference was below 1e-47 on three and 8.88e-16 on the fourth, where the largest entry is 59.8. The heat step was solved on two of the grids, and its temperatures and fluxes were unchanged.
- Building 40 high-precision cells of the second-interval mesh on one core took 4.593 seconds instead of 4.763, or 3.6% less, and 3.4% less processor time. These are means of six runs per version in three ABBA blocks. Individual times overlapped slightly, and all twelve runs gave the same stiffness bytes. This times the cell builds alone and shows no memory, stage or interval saving.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev607 - 2026-12-23

- Pressure wall cuts now visit the twelve edges of a box directly. They no longer project eight corners back into local coordinates and search all 28 pairs for neighbours. The public vertex order and the rule for pressure on a coincident face are unchanged.
- In a single-core synthetic `wall_polygon` benchmark against dev606, mean wall time fell from 1.5973 to 1.2272 seconds (23.17%) and mean CPU time from 1.5911 to 1.2135 seconds (23.73%). Three ABBA blocks gave six runs per version, each with six passes over 1,152 cases (194 non-empty cuts per pass). The recorded vertices and cuts matched byte for byte across all twelve runs. Peak budget use was 253,952 bytes for both versions, with no outstanding reservations. Process memory ranges overlapped. This benchmark measures the function alone and establishes no memory saving or whole-stage or interval speed-up.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev606 - 2026-12-23

- The thermal mesh now skips blocks of grid tiles that miss a component's radial layer, below its inner radius or beyond its outer one, before cutting them. It used to cut out and measure every tile, then drop the ones that missed the layer. The kept pieces and their order don't change.
- Where only one half of a split can reach the layer, only that half is cut.
- Compared with dev605, mean time for the mesh's loop over supports fell from 10.394 to 8.648 s (16.8% less, 1.20× as fast). Every new run was faster than every old one, and mean CPU time fell by 16.9%.
- The replay ran `_support_cells` on the same 1,112 of 4,446 supports as for dev605, with the same grid, supplied saved volumes and single core, in three rounds of old, new, new, old. All 12 outputs matched, and each cell's volume error equalled the saved mesh's. Other grids, measuring the volumes, the rest of the mesh build, workers, a full stage and a whole interval were not timed.
- In the replay, counted work fell by 27.6% and peak booking by 19.3%, or 61,974,528 bytes. Bookings include a charge for counted work. Peak process memory showed no saving: the two versions' ranges overlapped. A component with nothing to skip counts slightly more work, for the test.
- `clipped_tiles` takes the layer as an optional argument. Callers that don't pass one get the same tiles, work and bookings as before.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev605 - 2026-12-23

- When a component is cut into the thermal mesh's grid tiles, each split now makes one cut that gives both halves. It used to cut the same polyhedron twice, once for each side. Pieces and their order don't change.
- Compared with dev604, mean time for the mesh's loop over supports fell from 11.809 to 10.284 s (12.9% less, 1.15× as fast). Every new run was faster than every old one, and mean CPU time fell by 12.7%.
- The replay ran `_support_cells` on every fourth non-empty support of a saved second interval (1,112 of 4,446), with the saved end mesh's own grid, booked cells and volumes. It used one core, one thread and the GMP kernel, in three rounds of old, new, new, old. All 12 outputs and work counts matched, and each cell's volume error equalled the saved mesh's. Measuring the volumes, the rest of the mesh build, workers, a full stage and a whole interval were not timed.
- One half stays booked while the other is walked, so peak booking can rise. In the replay it rose by 203,776 bytes (0.06%). Peak process memory stayed within the spread between runs.
- Work counts are the same for a completed walk. A walk that is closed early or refused can count more work than before, because both halves are paid for before the first tile.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev604 - 2026-12-23

- Differential geometry and interface exclusion now use the cone predicates' exact interval arithmetic. When at least one interval stays on one side of zero, two endpoint products give the bounds instead of four.
- Compared with dev603, mean time for 843 calls to `_variable_cone_inside_inner_ball` fell from 4.703 to 2.957 s (37.13% less, 1.59× as fast). The calls yielded 134 proofs. Mean time for 1,016 distinct level-zero `_constraint_boxes` misses fell from 0.271 to 0.224 s (17.46% less, 1.21× as fast).
- The replay sampled every 40th non-empty support from a saved second interval (112 supports) on one core with one thread, in old, new, new, old order. All four output streams matched byte for byte, including decisions, box bounds and 148,975,200 work units. Peak booked memory stayed at 70,454,216 bytes and all bookings were released. Mean peak working set and commit rose by 0.24 and 0.26 MiB respectively, within the spread of the two baseline runs.
- These timings cover only the function calls. The replay cycled through faces, calling the cone test once per component, and evaluated each distinct constraint and duration once. How often a full run reaches either operation is unknown. Interface exclusion, workers, complete stages and whole intervals were not timed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev603 - 2026-12-23

- Keep each constraint's whole-interval box between supports in the existing 256 MiB geometry table, matched by the constraint's content and the duration. Screening the walls of neighbouring supports used to work out the same boxes again for each support. Results and work counts don't change.
- Compared with dev602, mean replay time fell from 4.608 to 4.015 s (13%) when all six faces of each cell were asked for, and from 1.644 to 1.398 s (15%) with one face per cell. Every new run was faster than every old one. Mean process time, with loading and warm-up, fell from 6.809 to 6.199 s and from 3.811 to 3.553 s.
- The replay used 300 consecutive non-empty supports from the middle of a saved second interval (12,966 and 2,161 wall queries). It ran on one core with one thread and the compiled clip (`compiled:numba-gmp`), in three rounds of old, new, new, old for each number of faces. All rows, wall IDs and work counts matched, with the same 707 and 120 unresolved positions. Screening stopped before integration (`_screen_only=True`). Workers, a full stage and a whole interval were not timed.
- The kept boxes took 2.25 MB of the table with six faces and 1.82 MB with one. Peak booked memory is the same, all bookings were released, and mean peak process memory changed by less than 0.4 MiB, so no memory saving is claimed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev602 - 2026-12-23

- Keep each wall face's shell cut and constraint clips while the walls of one support are screened, so cells that share a face reuse them. The clips use the support's existing memory limit and are worked out again when they don't fit. An empty face no longer has its area measured. Results and work counts don't change.
- Compared with dev601, mean wall screening time fell from 2.050 to 1.324 s (35%) when all six faces of each cell were asked for, and from 0.598 to 0.507 s (15%) with one face per cell. The first dev601 run with six faces was 13% slower than the second. Against the second alone, the saving is 31%.
- Mean replay time fell from 2.218 to 1.479 s and from 0.665 to 0.565 s. Mean process time fell from 4.667 to 3.860 s with six faces. With one face it went from 3.041 to 2.874 s, which is too close to the variation in start-up time to count as a saving.
- The replay sampled every 40th non-empty support from a saved second interval (112 supports, 5,058 and 843 wall queries). It ran on one core with one thread and the compiled clip (`compiled:numba-gmp`) in old, new, new, old order. All rows, wall IDs and work counts matched, with the same 114 and 22 unresolved positions. Screening stopped before integration (`_screen_only=True`). A real run may ask for any number of faces per cell, and neither a full stage nor a whole interval was timed.
- Peak booked memory fell from 8,737,565 to 7,458,205 bytes with six faces and from 6,739,347 to 5,970,075 bytes with one, and all bookings were released. Peak resident memory and peak commit changed by about 0.1% or less, so no process memory saving is claimed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev601 - 2026-12-23

- Reuse the decoded layer, cell and motion for consecutive parent walls of one support within the same memory budget. Hash direct interval flux rows with the canonical JSON encoder when scratch space is available and stream them otherwise.
- Compared with dev599, the candidate cut mean wall screening time from 2.295 to 1.778 s (22.5%). The replay sampled every 40th non-empty support from a saved second interval (112 supports, 5,058 wall queries). It ran on one core with one thread and the compiled clip (`compiled:numba-gmp`) in old, new, new, old order. Mean replay time fell from 2.476 to 1.893 s and mean process time from 5.174 to 4.592 s.
- All four runs matched on 4,944 wall IDs, row hashes and work counts, with the same 114 unresolved positions. Screening stopped before integration (`_screen_only=True`). The replay asked for all six faces per cell, so it may reuse more geometry than a full run. Neither a full stage nor a whole interval was timed.
- Peak booked memory rose by 6,476 bytes and all bookings were released. Mean peak resident memory rose by 1.746 MiB and mean peak commit by 1.436 MiB. These process peaks include loading and warm-up, so the cause of the increases is uncertain.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev600 - 2026-12-23

- Keep each constraint an end volume is matched on, with its token text and width, between supports in the existing 256 MiB geometry table. Saving an end volume and looking one up both used to work these out again for every support, and look-ahead for every cell. Answers, refusals and memory bookings are the same.
- On 741 supports (1 in 6) and 10,366 calls from a saved second interval, timed on one core in the order old, new, new, old, the average time for this work fell from 7.51 to 1.63 s: saving from 3.08 to 1.14 s and look-ahead from 4.42 to 0.50 s. Every answer, refusal and booking matched dev599. The kept constraints took 19.3 MB of the table. The replay asked about every cell, while a real run skips some, and used a stand-in grid id and a recorder in place of the memory budget. It does not show the effect on process memory. No interval run has been timed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev599 - 2026-12-23

- Keep each cut's plane and each exact ray form between zero-area checks on moving interfaces, in the existing 256 MiB geometry table. Within one check, later steps now reuse the forms from the first step. Answers, work counts and memory bookings are the same.
- On 2,618 checks from a saved second interval, timed on one core in the order old, new, new, old, the average time inside the check fell from 5.11 to 2.23 s, or 56%. Every answer and work count matched dev598. The geometry table grew from 17.1 to 36.2 MB, within its limit, and process peak memory did not rise. The sample was 1 in 12 of the saved interfaces, one side of each. The gain depends on repeated cuts: a trial with 149 checks saved about 8%. No interval run has been timed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev598 - 2026-12-23

- Bound a rotating direction over a time span with whole numbers over one denominator, reduced once at the end. `_wp23_bernstein` used to reduce a fraction after every product and sum. The exact answers are the same, and calls for a single instant are unchanged.
- On 123 saved second-interval fixed walls, timed on one core in the order old, new, new, old, the average fell from 27.06 to 19.91 s, or 26%. The closest old and new runs were 26.32 and 19.95 s. Every record matched, including work counts, and peak memory was about the same. The sample leans towards slow walls. This was measured on dev595, and no interval run has been timed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev597 - 2026-12-23

- Partition workers can reuse angular proof results from other workers through bounded batch messages when memory permits. Local calculation remains available when sharing is unavailable.
- In one four-worker IV2 prepare comparison, prepare took 62.486 s before and 56.844 s after. Summed worker CPU fell from 112.031 s to 94.391 s. Sampled peak process-tree RSS rose by about 35.5 MiB. All 5,966 rows produced a byte-identical support log. This measured the change in isolation on dev587. Combined and full-interval performance remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev596 - 2026-12-23

- Partition assembly now adjusts the parent's opening share to leave one batch per admitted worker where possible. The queue thresholds and two-batch-per-worker cap are unchanged.
- In one synthetic IV2 sparse restart comparison with six workers, 512 missing rows left six initial batches instead of four. Prepare took 47.815 s before and 46.244 s after. Both arms wrote identical segments for 1,281 new rows. Dense starts and full intervals were not timed in this comparison.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev595 - 2026-12-23

- Added a keyword-only `exact=False` flag on `moving_face_moments._rotated` and `_normal` (`+17` net production lines total across both geometry files) so `world_jet` exits early when the order-0 pose is non-point, avoiding discarded `_cross` calls and higher-order jet expansions while keeping zero-factor interval collapse (checking the order-0 cross product on `moving-ray-edge`), `not exact` cache isolation, and the exact full-interval/IV1 routes unchanged. In `moving_interface_moments` (`exact_coefficients` and `numerator_exact`), `world_jet(('interface',))` is now checked before `world_jet(name)` so dead plane calls are skipped when the face is non-point.
- **No full interval run has been timed.** In `3× ABBA` paired medians on the `build-r2` code (`dev592` base, production files unchanged here), the `6` chosen IV2 jobs measured `-6.18%` (`6.2%`) wall (`0.9382`) and `-6.14%` CPU (`0.9386`), while the `4` chosen IV1 jobs were flat (`1.0032` wall, `1.0000` CPU). Across the `43` replay parity jobs, `18/18` IV1 jobs were byte-identical including `work_units`, and `25/25` IV2 jobs were byte-identical excluding `work_units` (`-1.10%` from face-first ordering). `WorkBudget` ledger peaks were equal; physical process RSS was not measured.
- Added `tectonics/tests/integration/geometry/test_world_jet_short_circuit.py` covering point-jet parity, non-point early exit, zero-factor interval collapse, early-exit `IM.integrate` output parity, and `exact=False` rotation cache behaviour.
- Updated shifted line links in `docs/SHARED_ENGINEERING.md` (`moving_face_moments.py#L2384`) and `docs/SYSTEMS_REFERENCE.md` (`moving_interface_moments.py#L1939`).
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev594 - 2026-12-23

- When current pressure regions are built from an indexed state, use each cell's differential support ID directly. The code used to search the mesh's support table for that ID, twice per cell, to read back the content hash. A support's ID is that hash.
- Expect about 2.6 s less in the second interval, from an earlier profiled run. The first interval showed no time here. On two saved meshes every cell gave the same answer, and one pass over the larger mesh fell from about 2.6 to 0.2 s. No run has been timed, and results don't change.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev593 - 2026-12-23

- When the regional collar takes over the heat result, it reads each mesh cell's name, kind and grid index. It now reads only those, through `CompactMesh.cell_logical_id` and the cell's tag, instead of decoding the whole cell twice with its exact volume and centre.
- Expect a small saving. In an earlier profiled run these reads took about 0.26 s in the second interval and 0.19 s in the first. On two saved meshes opened from their stores, the same reads fell from 40.6 to 0.5 s and from 45.1 to 0.6 s, with equal answers, but a normal run doesn't spend that long on them. No run has been timed, and results don't change.
- The pressure save test now also checks these three values against the mesh's own rows.
- Correct a line link in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev592 - 2026-12-23

- Pressure-wall workers no longer encode their shared inputs again to compare them with the bytes Atlas wrote. The main program no longer does the same with each worker's answer, or checks its shape again. Atlas writes both sides, and an answer is read only once its worker has marked it complete. Values that can't be decoded still leave the wall to the main program.
- This is mainly less code. On made-up inputs of 2.4 MB, the removed input comparison took about 17 ms, beside about 190 ms to read and decode them. No run has been timed, and results don't change.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev591 - 2026-12-23

- Before wall pressure starts, the indexed route looks up each outside mesh cell twice: once for its name and once for the supports it belongs to. Each lookup decoded the whole cell, including its long exact volume and centre. `pressure_indexed_patch.py` now reads only the name and the supports, through the new `CompactMesh.cell_support_ids`.
- On two saved interval meshes opened from their stores, these reads took 1.0 s instead of 44.4 s (1,224 cells) and 0.9 s instead of 40.3 s (934 cells). They returned the same names, order and supports. Other work was running at the time. In an earlier profiled second interval, the same reads took about 19 s, so expect a saving nearer that. No whole interval has been timed.
- The pressure save test now also compares the regions from the indexed and ordinary routes, not only their densities.
- Remove `spatial_indexed_patch.exterior_ids`, which nothing called.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev590 - 2026-12-23

- Correct meter ordering for large solves in `hho_k2_solver.py` (`_solve_schur`, flexible `l2-sa-fgmres` route): call `METER.tick(budget)` when due with an active meter scope before automatic `z_disk` selection (matching `v_disk`) whenever `_Z_THRESHOLD is None or _V_THRESHOLD is None`. Explicit overrides for both thresholds perform zero ticks; the existing 25% `effective_threshold` rule and `16 MiB` floor are unchanged.
- Add `tectonics/tests/integration/test_heat_krylov_spill.py` covering `METER.tick` ordering (including the 25% rule, explicit `_V_THRESHOLD`, and dual-override zero-tick branches) and `V`-on-disk multi-chunk parity, cancellation, and tight-budget OOM unwinding.
- No measured elapsed-time, peak-memory, or spill reduction is claimed: neither saved `aiv565` interval used this route.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules; runtime behaviour changes only for solves entering this `_solve_schur` branch in `hho_k2_solver.py`.

## 0.1.0.dev589 - 2026-12-23

- Lower the LOW heat worker's memory estimate from 48 to 40 KiB per cell or face, because dev587 cut what the worker holds. The estimate decides whether the worker may start. On a saved second-interval mesh, with made-up temperatures and heat capacities and no boundary values, it falls from 1,664 to 1,435 MiB including the 128 MiB margin. The worker's committed memory peaked at 860 MiB. Results don't change.
- Peak memory grew by about 37 KiB per cell or face between the saved first- and second-interval meshes. It also depends on the length of the exact numbers, so larger meshes may grow faster. Revisit the estimate if `workers_peak_bytes + CHILD_MARGIN` approaches the booked child memory in IV3 or later.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev588 - 2026-12-23

- Moving-wall batch workers in `integration/parallel/dispatch.py` (`_complete`) now reuse the `0.1.0.dev583` level-0 wall-box owner (`_WallBoxOwner`) across wall queries on the same held support and ledger sharing one constraint set, bounded by the existing 2 MiB worker cache and free-memory limits. Reuse checks include the owner's retained bytes so cached boxes do not trigger spurious `gc.collect()` passes. The owner drops with the held support tuple; deterministic close is not claimed when external references or tracebacks keep it alive.
- In synthetic single-batch `_complete` slices with rotating multi-component zero-wall supports (12 and 8 distinct zero walls sharing one constraint set), median body time fell from 37.747 to 28.012 ms (-25.8%, 1.348×) and from 17.778 to 13.293 ms (-25.2%, 1.337×). Constraint-box evaluations dropped from 84 to 7 and from 40 to 7; ledger peaks rose by +59,720 B and +24,012 B. Raw outputs, receipts, and arena work units were identical. Whole-stage wall-time and RSS savings were not measured (expected IV2 stage impact is small).
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev587 - 2026-12-23

- For each inside face and fixed-temperature face, the low-order heat solve kept the conductance three times: once by itself and twice as signed weights. These are very long exact fractions. One weight always equals the conductance, so the two now share it. The solve also no longer keeps each face's distances, which nothing read after the conductance was made.
- On a saved second-interval mesh with made-up temperatures and heat capacities, the worker that runs this solve peaked at 843.6 MiB of memory instead of 1,203.5 MiB. Its result file was byte for byte the same. The memory it books hasn't changed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev586 - 2026-12-22

- The low-order heat solve needs each matrix entry only to 80 digits, but it added long exact fractions first and then rounded the result. It now adds them with 320-bit lower and upper bounds. When both bounds round to the same 80 digits, the exact sum must round to them too. Any sum the bounds can't settle is still added exactly.
- The same solve then checks each cell's heat balance exactly. It used to work out every face's transfer separately and add them all. It now adds up the conductances of faces that join the same two cells, or that sit on one cell at the same wall temperature, and applies the temperature difference once. The exact totals are the same. This needs GMP; the Python route is unchanged.
- One complete low-order solve on a saved second-interval mesh took 16.8 s instead of 98.6 s, with every output identical and about the same peak memory. The two versions started side by side, with made-up temperatures and heat capacities. The bounds settled all 5,676 entries that have more than one term. The effect on a whole interval hasn't been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev585 - 2026-12-22

- A moving partition now also starts its workers when its read-ahead queue is full and holds at least 320 missing rows. Before this they started only at 768. Unchanged cells take places in the same 2,048-entry queue, so on a mesh with many of them 768 missing rows might never fit, and the parent worked out every row itself. The results are the same either way.
- The saved second-interval case reaches 768 missing rows early, so this doesn't change it. No timing gain is claimed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev584 - 2026-12-22

- Heat assembly now uses available cores for 160-bit local stiffness cells when threading is estimated to save time over empty-dispatch overhead. In manual mode it caps threads alongside an active low-order child process, reports the reduction once per state change, and restores the requested width once that child finishes without re-sampling load. In adaptive mode it re-samples every 10 seconds. Results match serial Python bit for bit.
- In one stage-only indexed second-interval `heat-hho-assemble` pair (`manual,cores=7,memory_gib=8`, `low_beside=false`, 1,224 cells / 486 high-precision), heat assembly fell from 82.2 to 56.7 s (-25.4 s, -31%), stiffness calls from 30.9 to 7.5 s (-23.4 s, 4.1×, 485 of 486 high-precision cells pooled on 6 threads), processor time rose from 81.9 to 87.4 s (+6.7%), peak RSS rose 0.12% and commit 0.15%, with byte-identical products. This does not measure IV1, `LOW` overlap, adaptive re-sampling or a whole interval.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev583 - 2026-12-22

- Checking whether a fixed wall has zero area needs an enclosure of each of its support's constraints over the whole interval. The box is the same for every wall of that support, but it was worked out again for each one. It is now kept after the first time, until the support or the interval length changes. The same 2 MiB and free-memory limits apply, and a box that doesn't fit is worked out again as before. Each wall still records the same amount of work, so certificates and saved rows are unchanged.
- In one pair of second-interval replays with seven cores set and six wall workers each, the main process spent 84.6 s instead of 102.0 s on uncached wall queries it resolved by an exact zero-flux or zero-area proof. The whole fixed-wall phase took 219.6 s instead of 239.5 s, but about 3 s of that difference is in work this change doesn't touch. All 163,905 wall rows were identical. Peak RSS was 0.1% higher.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev582 - 2026-12-22

- For cells that need 160-bit arithmetic, the direct heat assembly now finishes the local stiffness in compiled code. It works out each entry on its own and stores it as binary64, instead of building the whole matrix from Python numbers and converting it afterwards. The operations and their order are the same, so the stiffness matches bit for bit. If the reviewed MPFR library isn't available, or the arithmetic raises an exceptional flag, the Python expressions run as before.
- On one saved second-interval mesh, with one thread, heat assembly took 78.2 s instead of 104.3 s with byte-identical results. Mesh setup also ran about 6% faster in the second run, so the comparison cannot isolate the exact saving from the code change. Peak memory was about the same. The heat stage as a whole has not been timed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev581 - 2026-12-22

- A moving partition now decides whether to use workers from its own requested count. Before this it used the number of interface workers that fitted at launch. If only one fitted, the partition ran without workers and wrote no message, even when it had room for them. In one second-interval replay on dev579, with seven cores set and about 8.4 GB of free memory at launch, the parent worked out all 5,966 rows itself. The partition's own processor, memory and ledger limits still decide how many workers start. This applies with a manual setting and without one. In tests with real workers, the partition and its saved rows matched a serial run. No timing has been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev580 - 2026-12-22

- The moving-partition assembly repeats less work on each row a worker answers or a save restores. It books the row from the bound already taken from its bytes, instead of measuring every object in it. It also puts one voxel's rows in order by decoding each distinct constraint once, instead of once per row. The order, the partition, its identifiers and the saved file are unchanged.
- Ordering those rows also left their decoded rotation histories in memory until the assembly next computed a row itself, or ended. That memory was never booked. It is now dropped after each voxel.
- In one pair of IV2 replays with six partition workers each, the prepare step took 61.5 s instead of 69.3 s, and the peak memory of all its processes was 1,955 MiB instead of 2,243 MiB. The step's saved files were identical.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev579 - 2026-12-22

- With `ATLAS_RESOURCES=manual,...`, a busy processor no longer reduces the workers a pass may use. Before this, other work on the machine could take one or more away: with seven cores set on an eight-core machine, a pass that asked for six workers could get five. Free memory and the ledger can still reduce the count. When they do, or when workers can't start, wall, interface, volume and pressure passes record how many were asked for and what stopped the rest. A moving partition writes the same message to the run log. In either mode, a heat reconstruction that gets fewer workers names the reason, including when it restarts them after a failure.
- With that setting, from the second interval on, the pressure width recorded at launch is the pressure stage's own instead of the moving-interface count. Adaptive runs still step down when the processor is busy. Results are unchanged. No timing has been measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev578 - 2026-12-22

- Kept wall and interface passes, and volume passes other than end-only ones, no longer wait for a fixed amount of queued work before starting workers under the standard settings (20 seconds for walls, 120 for the others). They start when the saving they expect exceeds the cost of starting a worker and handing over a batch. Where that cost has not been measured yet, the largest figure measured for another pass is used, or 3 seconds for a new worker, 0.5 for a waiting one and 0.05 for a hand-over. These stand-ins are never saved as measurements.
- Interface passes now count workers already waiting from an earlier pass when they judge that cost. End-only volume passes keep their 8-second minimum. Custom minimums, including 0, and one-shot workers behave as before. In one first-interval enclosure replay against dev577, both runs specified seven cores and an 8 GiB limit, with six workers each for endpoint volumes and fixed walls. Moving interfaces went from parent-only execution to six reused workers. Interface time fell from 57.22 to 32.49 seconds and enclosure time from 152.01 to 128.50 seconds (15.5%). Fixed walls took 1.92 seconds less and endpoint volumes 2.70 seconds more. All 10,392 ordered certificates and physical results matched. Peak sampled resident memory across the process tree rose from 1,826.3 to 2,217.8 MiB (+391.5 MiB) and peak committed memory from 1,776.9 to 2,076.4 MiB (+299.5 MiB). The second interval remains unmeasured on this version.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev577 - 2026-12-22

- A moving partition can now compute its missing supports in worker processes, under the worker policy already used for endpoint volumes. The assembly still walks the grid, issues supports and saves rows in the original order, and it computes any row a worker doesn't answer. Workers start only once 768 missing rows are waiting, so restoring a finished partition starts none. The partition, its identifiers and the saved file are the same as before. Each worker spends a few seconds starting and filling its caches, so a small partition gains little: on dev572, one of 1,747 rows took 14.1 to 14.5 seconds without workers in three runs, 14.4 to 14.5 with two workers in three runs, and 11.1 and 11.4 with five. Each worker keeps its own copy of the inputs and proof caches, so more memory is booked while they run. In one second-interval replay against dev576, both runs used a seven-core setting and an 8 GiB memory limit. Five of six requested workers started, with no cache resets. Force preparation fell from 86.8 seconds in serial to 69.4 seconds with workers, saving 17.4 seconds (20%). Supports, saved rows, partition and contact certificates matched. Peak sampled resident memory during preparation rose from 538 to 1,958 MiB. Across the replay through the end mesh, peak sampled resident memory fell 0.2% and peak committed memory rose 0.15%. We have no first-interval measurement.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev576 - 2026-12-22

- The moving-partition assembly keeps the outcome of each angular proof with the exact texts it depends on. It now holds each text once and books it once, however many proofs use it. On a moving test partition of 1,747 candidate supports, the serial assembly's peak booked memory falls from 205.8 to 143.6 MB with an identical result. No speed-up is claimed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev575 - 2026-12-22

- The periodic search for new processes under each batch worker now takes one read of the system's process list, shared by workers due at about the same time. The full search runs only when that list shows a process the parent does not own yet under one it does. Each worker's memory and deadline checks, the 0.25-second search interval and the stop and exit checks are unchanged.
- Halves the process-tree reads the parent makes while watching its workers and removes about 17 s of monitor CPU in the IV2 pair. Elapsed was lower in that pair, but most of the difference came from scheduling, so no speed-up is claimed.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev574 - 2026-12-22

- During end-only volume measurements, workers finish the current query and return unstarted queries for redistribution when the batch reaches its time target. Kept workers default to a 4-second target and an 8-second minimum projected workload. In one instrumented second-interval pair on dev572, the end-mesh stage took 90.5 seconds instead of 106.8. Parent waiting rose from 9.8 to 15.1 seconds. The first arm started under higher background load and the order was not reversed. These timings cover the end-mesh stage alone.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev573 - 2026-12-22

- Exterior walls queued before their class had a time estimate can now be screened once it has one, up to 32 waiting positions before each wall the parent handles. Screening a class now also earns credit for the full calculations it finds. Until now it was credited only for walls proved zero, so it could stop while it was finding expensive ones. Walls and their results are unchanged. In one matched pair of second-interval replays, the wall pass took 236.5 seconds instead of 244.6. The parent's own full calculations took 58.5 seconds instead of 80.4, while screening took 30.2 instead of 22.0 and waiting for workers 11.1 instead of 5.0. Peak booked memory was slightly lower, and no memory figure rose by more than 1%. Both runs carried light timing instrumentation. The order wasn't reversed, and the first run, without this change, started with slightly more background load. The interface and end-mesh stages also took less time, but nothing ties that to this change, so it isn't counted. Other intervals and complete runs weren't measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev572 - 2026-12-22

- Building a thermal mesh no longer compares the same two polygons again once they are known not to overlap. Most polygons lie on a plane twice, once from each side, so such a pair could be compared up to four times. The mesh is unchanged, and overlapping cells are still refused with the same evidence. Skipping comparisons also skips their work charges. In one matched pair of second-interval replays, matching the faces of the end mesh took 45.8 seconds instead of 66.3, and the whole end-mesh build took 264 instead of 284. Comparisons fell from 170,285 to 52,451, and both runs found the same 604 overlaps. The finished mesh was identical. Peak resident memory was about the same, while peak committed memory and the booking peak rose by 0.01% or less. Both runs carried light timing instrumentation. The order wasn't reversed, and other intervals and complete runs weren't measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev571 - 2026-12-22

- Reading supports ahead for endpoint volumes no longer writes out each small support's full JSON only to discard it. This applies to partitions held in memory. Whether a worker can take a support is decided from a safe upper bound on its decoded size. Supports too large for that bound, and saved partitions, keep the exact route. The requests offered and the results are unchanged. In two pairs of second-interval replays, run in opposite orders on dev567, reading ahead took 13.4 and 10.9 seconds less. The enclosure and end mesh together took 34.1 and 16.5 seconds less, but part of that comes from worker timings that vary between runs. Each pair missed one agreed limit. In the first, the enclosure's booking peak was 0.3% higher. In the second, the enclosure took 4.5% longer, mostly in wall work that this doesn't change. The change wasn't timed again on this version.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev570 - 2026-12-22

- Building a thermal mesh no longer issues faces between two pieces of the same physical cell. They were measured, hashed and sorted, then dropped when the pieces were merged. Identical polygons on the two sides of a plane now count as covering each other without being clipped. The merged mesh is unchanged, and overlapping cells are still refused with the same evidence. In one matched pair of second-interval replays, matching the faces and merging the pieces of the end mesh took 85.1 seconds instead of 109.6, and the whole end-mesh build took 311 instead of 339. Peak resident memory during matching and merging fell from 3.02 to 2.71 GB. The finished mesh was identical. The second replay started while the machine was busier, so the pair gives no whole-interval figure. Other intervals and complete runs weren't measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev569 - 2026-12-22

### Documentation

- Explain when geometry rules out material exchange between touching regions.
- Describe how Atlas matches thermal boundaries and assembles the heat equations.
- Explain how startup work, memory limits and ordered results affect worker availability.
- Describe how a restart reads saved arrays and reuses partition constraints.

## 0.1.0.dev568 - 2026-12-22

- A restarted interval now recognises the constraints of saved partition rows by name and region when it counts pair queries. Before this, each decoded row looked new, so its plane keys were worked out again and kept. Decoded rows also skip a conversion that never changes them. In one matched pair of second-interval replays that restored all 5,966 saved rows, preparing the forces took 47.8 seconds instead of 60.7, and peak resident memory in that stage fell from 1.36 to 0.81 GB. The partition and pair counts were identical. Fresh rows take the same path as before. Fresh, partly restored, first-interval and full-interval runs weren't measured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev567 - 2026-12-22

- Fresh intervals can prepare the default leaf kernel cache alongside the record and width kernels when two compiler processes fit. In a four-run comparison, mean compiled-route setup on the first cold start of a new build fell from 51.2 to 34.1 seconds. Mean peak resident memory during compilation rose by about 235 MB. Warm starts showed no clear change.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev566 - 2026-12-22

- When a kept worker's end-of-batch report can't be read, the parent now measures that verified, live worker directly. Before this, a lost report restarted a healthy worker as if it were too large. The restart limit is unchanged, and a worker that has gone or can't be measured is still restarted. The lost report's timings stay missing. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev565 - 2026-12-22

- During a cold root's initial component measurements, a finished batch returns its 496 MiB process booking as soon as its worker's next batch is registered. Later batches can use that room, so a slow early batch no longer leaves workers idle once 15 batches (with five workers) are waiting. The byte ceiling, serial claim order and results are unchanged. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev564 - 2026-12-21

- Each direct heat call's guard record now includes its correction-step count, coarse solver and Krylov basis storage. The solver calculations are unchanged. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev563 - 2026-12-21

- Moving faces clipped by complementary cuts can now prove zero area before integration. The scheduler counts successful proofs as shortcuts. Individual moving-interface saves advance to v3. Whole-enclosure saves remain at v1.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev562 - 2026-12-21

- Restart snapshots now open and validate their segment index once per multi-array read instead of once per array. Every chunk is still authenticated. Component timing and live IV2 performance remain UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev561 - 2026-12-21

- Exact GMP clipping and splitting now reuse untouched face rings from nondegenerate boxes and cleaned cut outputs. Changed rings still undergo cleanup. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev560 - 2026-12-21

- High-precision heat assembly now reuses the nonzero gradient and Hessian coefficients of the polynomial basis. The binary64 route retains its dense operations. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev559 - 2026-12-21

- The heat solver factors a disposable symmetric complement in place. If Cholesky fails, LU receives a fresh copy of the original complement. Live IV2 performance remains unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev558 - 2026-12-21

- Component volume queries reuse the support’s radial layer and Cartesian cell. Isolated workers also reuse bounded poses and rays, replay predicate work per query and release the cache before retrying a memory refusal. Live IV2 performance remains UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev557 - 2026-12-21

- Filter reservoir cuts by the first vertex’s exact plane projection before decoding the remaining thermal face vertices. Preserve cut order and reject partial overlaps even after a full match. Live IV2 build count and speed impact remain UNMEASURED pending matched comparison.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev556 - 2026-12-21

- GMP volume integration sums signed triangle contributions before dividing once by the common anchor denominator on polygonal faces. Triangles and integer anchors retain direct accumulation. The matched kernel comparison is pending. Live IV2 call share and wall-time impact remain UNMEASURED.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev555 - 2026-12-21

- Paged `CompactMesh.face_geometry` reuses rational pairs and integer offsets from row sizing. The two read batches leave carried pages reclaimable during scratch and row reservations on standalone calls. Scoped scratch including its dependency costs 15,552 B for four vertices and 27,840 B for twelve.
- Cached slices cost `size + 8,192` bytes for small columns or `2 * size + 8,192` bytes for native pages. The optional batch registry costs 270,336 B. Active pages can still limit headroom during decoding.
- UNMEASURED. Hold locally pending the §7.2 performance and memory pressure comparison against dev554.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev554 - 2026-12-21

- `MimeticGeometry.from_compact` batches paged metric reads during sizing and on each side of the row reservation. Removed unused compact metric delegates. Carried pages can reduce available memory for direct allocations under tight budgets. Runtime and peak memory remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev553 - 2026-12-21

- `CompactMesh.face_geometry` batches paged column reads per face so repeated lookups can reuse verified pages. In-memory reads are unchanged. Full-mesh timings, live IV2 time and peak memory remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev552 - 2026-12-21

- Convert trusted indexed heat metrics directly from integer pairs to `mpq` on published and reopened meshes, avoiding a second reduction through `Fraction`. Live IV2 time and peak memory remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev551 - 2026-12-21

- Decode compact face coordinates directly into exact rationals for HHO heat assembly. Skip unused identifiers and support records while keeping the same polygon calculations for compact and plain inputs. Live IV2 time and peak memory remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev550 - 2026-12-21

### Documentation

- Explain when Atlas can combine earlier rotations and reuse exact geometry across intervals.
- Describe heat solver scaling, memory limits and how to interpret overlapping times in a resumed diagnostic run.
- Clarify how Atlas stores mesh data and identifies completed outputs when continuing a saved job.

## 0.1.0.dev549 - 2026-12-21

- Convert standard `Fraction` values with Python `int` components directly to `mpq` in `functionals_kernel.mq`. Keep the GMP requirement and the existing two-argument conversion for other inputs. Live IV2 time and peak memory remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev548 - 2026-12-21

- Reuse the ordered lower and upper rows of each MPFR factorisation across the columns of a high-precision heat basis solve. Preserve pivot order, rounding and cancellation polls.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev547 - 2026-12-21

- Count distinct byte values when choosing a palette for signed and unsigned byte arrays. Skip palettes that cannot beat the raw size. Ordinary and interval stores retain the same codec order and wire formats.
- Cover signed ordering, packing boundaries, run-length selection and Boolean encodings. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev546 - 2026-12-21

- Convert heat solver residuals and other standard `Fraction` values with Python `int` components directly to GMP rationals. Preserve the existing conversion for saved integer pairs and other representations.
- Cover signed and wide values, alternative integer types and the Python backend. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev545 - 2026-12-21

- Keep exact conductances for the low-order heat solve, then send the binary64 values used by the parent. Preserve exact values on conversion overflow so the passthrough path can still finish.
- Cover rounding, overflow and both arithmetic backends. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev544 - 2026-12-21

- Apply signed heat transfers to each cell’s load before adding its exact solver residual once. Skip zero transfers during inward correction.
- Cover exact stocks, fixed boundary transfers and refusal of unprescribed nonzero outward power. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev543 - 2026-12-21

- Format canonical rational pairs directly when a produced compact mesh is bound to its published segment. Reopened segment views still normalise fractions.
- Cover byte identity, segment ownership and test fixture cleanup. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev542 - 2026-12-21

- Reuse the compiled record emitter when reading eligible in-memory supports from a produced differential mesh. Keep the existing streamed reader when compilation is unavailable or the workspace cannot be reserved.
- Check source freshness after successful compiled emission, including single-block supports during packing. Multi-block source supports still stream during packing.
- Cover dispatch, fallback, byte identity, cancellation and budget release. Live IV2 time and memory savings remain unmeasured.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev541 - 2026-12-21

- Stream and copy compact mesh support bytes without decoding unused JSON objects. Keep the raw bytes charged while in use and reserve decoded storage when a caller requests a support object.
- Check byte identity, reservation lifetimes, source-check failures and the static support copy during mesh publication.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev540 - 2026-12-21

- Compute directed Q2 flux bounds with a separable Bernstein transform when `gmpy2` is selected. Return the extrema as exact fractions and retain the existing Python calculation.
- Compare the bounds and their integer numerators and denominators against the Python calculation on full, partial and degenerate rectangles.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev539 - 2026-12-21

- Skip known zero coefficients in the Taylor series used to bound directed Q2 fluxes. Division and square root still evaluate the leading interval before skipping higher terms.
- Test divisors containing zero and invalid square roots. Compare encoded bounds and leaf counts with the dense calculation for six flux polynomials.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev538 - 2026-12-21

- Sum exterior cell inventories with GMP rationals when selected, keeping Python fractions as the fallback. Live inventories and saved balance reports still receive exact Python fractions.
- Test both inventory modes with empty inputs, wide denominators and exact cancellation.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev537 - 2026-12-21

- Skip the unused identity calculation when opening spatial recipe records without a proof collector. With a collector, the reader still streams each recipe once to collect its identity and field widths.
- Test both paths against a published recipe and compare the rebuilt record with its published identity.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev536 - 2026-12-21

- Reuse the reduced numerator and denominator when loading fractions in LOW heat transfers and face reconstruction. The private pickler preserves registered handlers for other types, including GMP rationals.
- Test exact round trips without repeating the greatest common divisor calculation, including when the worker loads GMP after the heat module.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev535 - 2026-12-21

- Raise the LOW heat worker's memory estimate from 16 to 48 KiB per cell or face to cover the observed IV1 and IV2 peaks. This safety adjustment can send LOW work inline when memory is tight.
- Cover the free-memory and ledger limits in an IV2-sized test. Revisit the estimate if `workers_peak_bytes + CHILD_MARGIN` approaches the booked child memory in IV3 or later.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev534 - 2026-12-21

- Route oversized coarse heat matrices to the multilevel solver. Widen sparse indices when needed and budget for temporary conversions. Cell counts, pair ranks and direct leaf solves retain their 32-bit limits.
- Compile sparse row merges, group packing and aggregation on demand for the index widths in use. Keep reference loops and use the same scaled norm for grouping in both paths.
- Let the decrease in row count determine hierarchy depth. Limit repeat K-cycle corrections according to the cumulative reduction in rows.
- Cover mixed index widths, cancellation, near-tied group choices and deep hierarchies.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev533 - 2026-12-21

- Read each primary case once in the 14 single-campaign I01 tools and the closures, transitions and melt segregation checks. Bind the receipt to the same bytes the tool parses, including when decoding fails.
- Check imported module paths directly in four tests and remove six obsolete helpers that recomputed evidence digests.
- `atlas-shared` remains at `0.1.49`. The version bump to `0.1.0.dev533` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev532 - 2026-12-21

- Combine adjacent rotations with identical angular velocities and positive durations in carried geometry. Keep the current interval separate and use the same rotation history when saving and restoring endpoint constraints.
- On the first interval resumed from a pre-dev532 save, an uncollapsed `end-carry` chart can miss once with `chart_containment_mismatch`. The interval recomputes the affected geometry safely.
- Cover multi-interval chart reuse, changing rotation rates, zero durations and agreement with the original geometry.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev531 - 2026-12-21

- Process high-precision heat assembly matrices in blocks of 16 rows so the caller can check cancellation and worker memory between blocks. Preserve the order of each dot product and release rows after conversion to binary64.
- Test that changing the block size preserves the assembled values and that cancellation releases the reserved workspace after cleanup.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev530 - 2026-12-21

- Estimate low-order heat predictor frame sizes before serialising rows. Reserve memory for each parent write and release the buffer before the next meter reading. This avoids serialising the entire mesh before splitting large frames.
- Cover uneven row sizes, oversized single rows, retry buffer release and refusal before allocation.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev529 - 2026-12-21

- Fix the interval producer crash during heat counter registration. Resolve `metric_identity` through the indexed runtime already loaded by the joined heat consumer. Exercise the complete stage and counter lists in the serial heat test.
- Assign voxel owners from grid spans while preserving first matches. Build material and geometric ALE graphs from the selected volumes without solving a second fixed circulation. Keep geometric output bounds independent of the input.
- Skip the preliminary dimensions scan for explicit material and body-force arrays. Preserve scalar expansion for boundary and surface-pressure inputs. Remove the unused joined heat plan validator.
- `atlas-shared` remains at `0.1.49`. The tectonics version changes W12 execution identity under the `0.1.0.dev428` continuation rules.

## 0.1.0.dev528 - 2026-12-20

- Complete `tectonics/tests/` lint cleanup (IT-11) across 105 test modules. Resolve all remaining `B905` calls using explicit `strict=True` on equal-length iterables (with `boundaries[:-1]` at `test_new_world_thermal.py` to enforce exact interval count) and explicit `strict=False` with inline comments on 33 intentional adjacent-pair slices (`zip(seq, seq[1:])`), replace side-effect `import scipy.special` preloads in `test_precursor_scaling.py` and `test_constitutive_execution_r3.py` with `importlib.import_module('scipy.special')`, drop unused `head` in `test_i02_persistence.py`, and drop unused binding `ref=` while preserving the `self.store.reference(...)` call in `test_storage_profiles.py`.
- Remove three remaining unused imports (`pathlib.Path` from `checkpoint_consumer.py` and `math` and `RegionalMechanicalSnapshot` from `restored_binding_ram_context.py`) and update the resulting shifted line anchors in `docs/SHARED_ENGINEERING.md` and `tectonics/docs/how-it-works/06-physical-integration.md`.
- `atlas-shared` remains at `0.1.49`. The version bump to `0.1.0.dev528` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev527 - 2026-12-20

- Update nine I01 receipt guides to describe the single source binding before controls run. Correct example commands for the relocated check, report and reconstruction tools.
- Extract shared CLI, exclusive LF JSON-receipt writing, single-pass source-digest binding, deadline, positivity, and requirement helpers into `tectonics/tools/check/check_i01_common.py` (outside source-bound `tectonics/src/` and covered by `test_digest_line_endings.py`'s `check_i01_*.py` glob) across 14 single-campaign `check_i01_*.py` CLI scripts and 5 helper-sharing scripts (`breakup_closure`, `closures`, `melt_segregation`, `transitions`, `water_gpe`). Adopting scripts include `tools/check/check_i01_common.py` (preserving `"tectonics/"` prefixes on the 4 prefixed scripts) in their own `bindings()`/`source_binding()`/`binding()`/`NEW_FILES` maps; `breakup_closure` and `water_gpe` expose `bindings()` for tests without a CLI receipt, and `elastic_core` imports `finish` via `water_gpe` rather than adding `check_i01_common.py` to its own map. Index `check_i01_common.py` in `docs/SHARED_ENGINEERING.md`.
- Remove the redundant second `bind()` call and unconsumed `source_unchanged` field/pass gate from `run_control_cli` and the three touched multi-control receipt writers (`check_i01_closures.py`, `check_i01_transitions.py`, `check_i01_melt_segregation.py`), carrying `source_sha256` once while preserving exclusive creation, policy checks, deadlines, cancellation, and scientific control pass conditions.
- Repair 27 stale relative documentation links across 9 docs (`I01_BREAKUP_CLOSURE.md`, `I01_ELASTIC_MEMORY.md`, `I01_FINITE_ADMISSION.md`, `I01_INITIATION_DECISION.md`, `I01_INITIATION_VERIFICATION.md`, `I01_PHASE_PRESSURE.md`, `I01_THERMO_PROVIDER_CONTRACT.md`, `REGIONAL_MECHANICS_3D.md`, and `W07_REGIONAL_MECHANICS.md`) to their current `tools/{check,report,run}/`, `tests/integration/`, and `src/atlas_tectonics/{mechanics,integration,codecs}/` paths, and remove the now-stale `before/after` wording on the edited `I01_ELASTIC_MEMORY.md` CLI line.
- `atlas-shared` remains at `0.1.49`. The version bump to `0.1.0.dev527` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev526 - 2026-12-20

- Use `angle_scalar` for the endpoint branch of `strength._point_arc_distance` to reduce small-angle cancellation. This can change missed-face classification near the belt boundary. Mesh construction and the balance calculation for inputs admitted by both versions are unchanged.
- Use the arithmetic in `projection_numerics.py` for grouped heat accounts, checkpoint reads and restored bindings. Remove the duplicate implementation in `issuer_resources.py` and reuse one `_LedgerArithmetic` class for cold reads. Resource diagnostics can now retain the highest-ranked equality witness.
- Retire `tectonics/src/atlas_tectonics/_private/integration/heat/rational_decimal.py`, repoint its sole remaining caller (`mpfr_sparse_core.py`) to `rational_decimal_kernel.dec(..., _gmp=G)`, and record the retirement in `docs/RETIRED.md` and `docs/SOURCE_MOVES.tsv`.
- `atlas-shared` remains at `0.1.49`. The version bump to `0.1.0.dev526` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev525 - 2026-12-20

- Remove the discarded `item.lstat()` parent-directory loop from `atlas_shared.execution.save_points.plain_path` while preserving leaf `path.lstat()`, symlink/junction refusal, and `directory` kind checks (updating shifted `#L` anchors in `shared/docs/execution.md` and `docs/SHARED_ENGINEERING.md`).
- Bump `atlas-shared` to `0.1.49` and update the `tectonics/pyproject.toml` dependency pin. The version bump to `0.1.0.dev525` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev524 - 2026-12-20

- Deduplicate the remaining 9 byte-identical JSON twins (`68,589` B total: `i01_{closures,column_heat,finite_strain,motion_coupling,separation_decision,separation_feasibility,separation_law,thermomechanical_motion,weakening}_v1.json`) from `tectonics/cases/` onto the unchanged packaged copies under `tectonics/src/atlas_tectonics/_fixtures/cases/` (closing `DC-03` after `0.1.0.dev491` and `H3`; `14` of `17` `PF-05` twins are deduplicated across `H3` and this change, while `tectonics/docs/I01_SEPARATION_{DECISION,FEASIBILITY,LAW}.md` stay in `tectonics/docs/` separate from the frozen Plan39 `_fixtures/docs/` copies whose relative links resolve at `tectonics/docs/` depth).
- Keep all nine case SHA-256 digests in `tectonics/verify.py:source_inventory()` per `0.1.0.dev491` precedent, migrate the 12 tools (`check_i01_*.py` and `i02_column_workflow.py`), `tectonics/tests/fixtures/{i04_strength_fixtures,i05_fixtures}.py` and `tectonics/tests/integration/test_i01_separation_law.py`, update active documentation pointers across `tectonics/docs/{I01_BASAL_CLOSURE,I01_CLOSURE_MATRIX,I01_COLUMN_HEAT,I01_FINITE_STRAIN,I01_PHYSICAL_CONTRACT,I01_SEPARATION_DECISION,I01_SEPARATION_FEASIBILITY,I01_SEPARATION_LAW,I01_THERMOMECHANICAL_MOTION,I01_WEAKENING,I03_SPHERICAL_NETWORK}.md`, and record all nine moves in `docs/RETIRED.md` and `docs/SOURCE_MOVES.tsv`.
- Preserve `tectonics/cases/i02_column_workflow_v1.json` (`cases/i01_*` logical keys, `MaterialCohort.origin`, `materials.state_id` and numerical outputs), while updating `tectonics/tools/run/i02_column_workflow.py:SOURCES` path strings to `src/atlas_tectonics/_fixtures/cases/i01_*_v1.json`; because `i02_column_workflow.identities()` hashes each declared source name alongside its unchanged bytes, this changes `source_id`, while existing I02 projects continue cleanly (recording the continuation build in `continuations` from its first newly kept step and retaining the creating identities in the project and ledger).
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev524` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev523 - 2026-12-20

- Retire six zero-consumer orphaned case JSONs (`anderson_r4_4.json`, `nonlinear_start_r4_4.json`, `preconditioner_reuse_r4_4.json`, `source_verification_r4_4.json`, `sparse_velocity_reuse_r4_4.json`, `w01_regional_forcing.json`) and six doc-only design, historical review or archived assumptions JSONs (`i01_melt_route_v1.json`, `precursor_r2_scaling.json`, `regional_transport.json`, `stokes_r4_1_review.json`, `thermochemical_review_r4_2.json`, `w01_acceptance.json`) from `tectonics/cases/` (`33,942` B removed from tracked and copied payloads), recording them in `docs/RETIRED.md` and updating references in `tectonics/docs/FOUNDATIONS.md`, `tectonics/docs/W01_REGIONAL_WORKFLOW.md` and `tectonics/docs/I01_MELT_ROUTE.md`. Retain `i01_junction_reorganisation_v1.json` (referenced by `i01_closure_matrix_v1.json`), `w08_subduction.json` (digest-bound predecessor of `w08_subduction_r2.json`) and `boundary-input-{original,prototype}-r1.json` (updating the tool and replay command paths in `tectonics/docs/NEW_WORLD_LAYOUT.md` to `tools/check/assess_boundary_kinematics.py`).
- Deduplicate the five byte-identical `i03_controls_v{1,2,3,4}.json` and `i04_controls_v1.json` copies (`134,460` B removed from tracked and copied payloads) from `tectonics/cases/` onto the unchanged packaged copies under `tectonics/src/atlas_tectonics/_fixtures/cases/`, keeping all five digests in `tectonics/verify.py:source_inventory()` per `0.1.0.dev491` precedent, reusing `F4.CASE['part_b']` in `tectonics/tests/fixtures/i04_strength_fixtures.py` (dropping the duplicate read and JSON parse), updating `tectonics/tests/integration/test_i04_family.py`, docstring pointers in `test_i04_controls.py` and `test_i04_feedback.py`, and active references in `tectonics/docs/I03_SPHERICAL_NETWORK.md` and `tectonics/docs/I04_CAUSAL_START.md`, and recording the moves in `docs/RETIRED.md` and `docs/SOURCE_MOVES.tsv`. The remaining nine `i01_*.json` and three `I01_SEPARATION_*.md` duplicate copies stay in place until the `tectonics/tools/` consumers are migrated.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev523` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev522 - 2026-12-20

- Remove the discarded `resolve(key)` call from `atlas_tectonics._identity.as_path` together with the unused `resolve` function (aligning the module and `as_path` docstrings) and remove the discarded `input_shape(value, "result")` call from `atlas_tectonics._validation.frozen`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev522` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev521 - 2026-12-20

- Retire the unreferenced New World B2 fairing prototype `tectonics/tools/run/new_world_boundary.py` and the 17 zero-external-caller standalone check/timing scripts (`check_i01_gibbs_provider.py`, `check_regional3d.py`, `check_regional_evolution3d.py`, `check_tectonic_history.py`, `check_underthrust.py`, `check_w07_coupling.py`, `check_w07_mechanics.py`, `check_w07_surface.py`, `check_w07_workflow.py`, `check_w08_magmatism.py`, `check_w08_shortening.py`, `check_w08_transform.py`, `check_w08_transport_lifetime.py`, `check_w09_erosion.py`, `check_w09_water.py`, `check_w11_guards.py` and `measure_w01_plate_shapes.py`), recording each retirement in `docs/RETIRED.md` and `docs/SOURCE_MOVES.tsv`.
- Retain `tectonics/tools/check/check_evolving_inputs.py` because `tectonics/tools/check/check_w11_scale.py` imports it (`load_backend()`) and hashes it in `source_binding()` (tested by `tectonics/tests/integration/test_w11_scale.py`), and update stale references and broken links across `docs/ATLAS_ROADMAP.md`, `docs/SHARED_ENGINEERING.md`, `tectonics/README.md`, `tectonics/docs/how-it-works/04-new-worlds.md` and the affected specialist documents.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev521` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev520 - 2026-12-20

- Return immediately after the initial `hho_k2_solver.solve` recovery sweep (`k=0`) when all convergence tolerances pass and the face-residual column `state.r[:,0]` is identically zero, avoiding a duplicate `_sweep` pass on the unchanged solution while preserving the `k=1` compensated refinement whenever `state.r[:,0]` is nonzero; `k_used` records `0` on those zero-residual exits.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev520` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev519 - 2026-12-20

- Enforce bounded sentinel byte limits and literal `NaN`/`Infinity` rejection (via `parse_constant`, without the no-op `pairs` dict-copy hook; numeric overflow such as `1e999` is unaffected) in `run_prepared_restart.pinned_json`, checking SHA-256 once on external profile loads (`RestartProfile.read`, `FreshProfile.read`; dropping duplicate `RestartProfile.verify` and `ordinary` inside `pinned_json`) while skipping full receipt re-hashing on internal `run_fresh_interval.py` `run.json` reads (`verify_pin=False`). Stream-hash external historical database copies in `_copy_original` (`_copy_bound_file(..., verify_pin=True)`, dropping the redundant `_sha` pre-check and attempting best-effort destination cleanup under `suppress(OSError)` on mismatch or error) without hashing internal producer/checkpoint copies in `reopen_prepared_restart.py`.
- Reuse `save_points.plain_path` (converting `SavePointRefused` to `RestartRefused` while retaining ordinary resolved Windows path spelling without extended-length prefixes; leaf symlinks/junctions are now refused consistently with save points) and `resources.canonical_json` in `run_prepared_restart.py`, reject Windows drive-relative and anchored paths (`not rel.anchor`) before `lstat()` in `runtime_compatibility.py` and `historical_input_contract.py` (constructing `Path(relative)` once), and remove dead `canonical_absolute` and unused imports across `run_prepared_restart.py`, `materialise_endpoint.py` and `reopen_fresh_restart.py`.
- Remove dead stubs, unused parameters, obsolete scratch charges and redundant internal checks across `native_transfer._digest`, `workflow_transfer.py` (`compact_references_verified` and both callers, `if original_store is not None: pass`, discarded `compatibility.get(name)` probes, `runtime_admission._record` from `bind_migrated_base._decode_allocation`, `MigratedWorkflowBase.verify`, `result.verify()`, `verify_migrated_workflow` and unused `cast`), `compact_restart_patch.postpublication` (removing the `compact_references_verified` import and call while retaining compact change-token adoption), `regional_workflow.py` (uncalled `CollarWorkflow._verify` and migrated-root refresh no-op), `patch_heat._field_restore_stored` (`expected` and its dead `sizes` dict in `material.py`) and `material.bound_moving` (plus `ledger._bound_moving` and dead calls and unused local `material` imports in `pressure_coupling.py`, `spatial_pressure.py`, `patch_heat.py` and `thermal.py`). The `compact_restart_store.py` `compact_references_verified` descriptor key remains unchanged as a historical record label.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev519` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev518 - 2026-12-20

- Remove redundant internal-boundary validation, re-hashing, recomputation and dead self-checks alongside their coupled negative-control tests across ocean checkpoints (`codecs/spreading_checkpoint.py`), geological case restoration (`history/geological_case.py` — reconstructing via `object.__new__` with `_CATALOGUE_SPECS` lookup reuse while preserving nested layer/component and profile-point budget reservations), basal coupling (`integration/coupling/basal.py` — preserving `absent` zero-fill and attached-window bounds), column-assembly product reads (`mechanics/assembly.py` — dropping `expected_context`, `product_id` re-hashing and `ExecutionContext` allocation while retaining snapshot existence checks in `verify_product`), and magmatic context re-verification (`thermal/magmatic_transfer.py`); isolate the reader work budget in `test_retained_balance.py`.
- Remove redundant internal verification across public W12 and generated-world tools and adapters: drop internal report/case cross-checks, zero-byte commit `store.get` reads, adapter self-hashes and post-close lease self-checks in `read_tectonics.py` and `view_tectonics.py` while keeping completed-report status checks and passing observed commit-marker metadata `(product, marker)` from `view_tectonics._catalogue` into `read_tectonics._result` (looking up `checkpoint_id` metadata on standalone reads without reloading commit or payload arrays, comparing saved build labels by equality only, and clarifying the `selected_output_full_verification` compatibility flag in `loading`); drop internal receipt/stage/descriptor cross-checks, frozen-code refusals and spin-up snapshot loads in `analyse_convection_r4_4.py` (loading only ordered `keep_indices` states while preserving the end-of-read `RUNNING.lock`/head guard and recording run provenance separately from `analysis_source`); drop AST/code-object compilation policing, live mid-run source drift checks, canonical re-encode checks, staging copy read-back, full-prefix/output scans on `new_world_job.py` internal paths and `check_initial` calls on resume/read while retaining external-bundle validation (`strict=True` / `_prepared_by`) for `new_world_bundle.py`, crash-orphan canonical recovery (`_orphan`) and horizon bounds; and remove W12 graph adapter drift checks, post-execution output self-checks and worker commit re-verification (leaving `ArrayStore`, `w12_store.py` and `tools/verification-checks.json` unchanged).
- Update affected line references and contracts in `docs/SHARED_ENGINEERING.md` and `tectonics/docs/W12_ASSEMBLY.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev518` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev517 - 2026-12-20

- Enforce `belongs(api, process, job)` in `windows_workload_job.verify_current_membership`.
- Refuse non-qualifying CLI `--peak-record` inputs in `start_gate.stage_peaks`, bind `route2_gate._measured` `gate_evidence.key` to the requested command key (allowing the producer `PYTHONDONTWRITEBYTECODE='1'` environment setting), refuse sentinel reads exceeding `MAX_RECORD` before parsing or hashing alongside nonfinite-JSON rejection without duplicate-key hooks or internal snapshot re-checks on Atlas-written peak evidence, and reuse `resources.json_sha256` directly in `route2_gate._profile_digest`.
- Enforce sentinel byte limits before parsing, hashing or `exec()`, SHA-256 pins, nonfinite-JSON refusal and root/workspace containment on external historical evidence and validator sources before `exec()` (`historical_admission.py`, also deleting the dead `actual_names` tree scan) and user-authored input catalogues (`historical_input_contract.py`, dropping duplicate `_ordinary` in `_read_fixed`), and validate compatibility policies and declared `reviewed_changes[*].before` deltas in a single pass (`runtime_compatibility.py`, hashing only declared delta files on disk, refusing present additions without hashing, dropping `source_inventory`, redundant `regular` re-checks, runtime self-comparison and discarded key probes while keeping policy `execution_identity` checks; caller path preparation in `run_prepared_restart._compatibility` performs `lstat()`/`resolve()` without directory-kind checking or workspace containment on `policy_path`); keep `open_original_readonly` (unhashed pre-open) distinct from `open_successor_readonly` (pre-hashed by its caller).
- Remove dead stubs (`_sha`, `_digest`, `_path`, `_canonical`, `_positive`) and redundant SHA syntax checks alongside direct digest comparisons, and reuse `save_points.plain_path` (converting leaf link/junction refusals to domain errors while keeping ordinary resolved Windows path spelling without extended-length prefixes) and `resources.{canonical_json, json_sha256, is_sha256}` across `route2_gate.py`, `historical_admission.py`, `runtime_compatibility.py`, `historical_input_contract.py` and `prepared_interval_driver.py`; leaf symlink/junction paths are now refused consistently with save points.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev517` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev516 - 2026-12-20

- Fix live numerical, control-flow, and state defects in regional strength, forcing, and the I02 ledger: include tensile `np.abs(effective)` in `evaluate_dry_strength`'s normalisation scale, enforce `MotionReductionError` on missing point owners (`match`), unsupported atlas endpoint selection, endpoint adjacent-cell coverage failures in `_check_endpoint_side` (`shapely.covers`), and interior or unselected discontinuous faces in `PreparedRegionalForcing.faces` (removing dead `_line`, `_check_coverage`, and `_prepare_discontinuities`), and remove the dead metadata comparison in `Ledger._stored_exchange` so mismatched commits no longer raise `UnboundLocalError` (deleting `_declared_exchange`, deleting pass-through `_intact`, and dropping the parent store read and `_apply` replay from `Ledger._restored_exchange`, updating `test_i02_clock.py` and `test_i02_exchange.py` accordingly).
- Remove redundant and discarded work across preseal, migration transfer, support/material/transfer helpers, geometry validation/projection, damage regularisation, material library resolution, precursor execution, ALE/mesh remapping, planar exchange, and finite-stock closure (`bounded_preseal` using root `index.leaf_count` with historical page-walk fallback on missing `leaf_count`, removing `_descriptor_bound` segment re-opens, `roots`, `_local_descriptor`, `_leaf_present`, `array_inventory`, `publication_references`, `links`, `production_records`, `production_head_sha256`, `verify_references`, `before`, and `workflow` parameters with caller updates in `run_fresh_interval` and `run_prepared_restart`; `workflow_transfer` stopping `migrated_root_payload` rebuilds in `restore_migrated_root` and `open_migrated_root` via shared `_migrated_root_key` with `open_migrated_root` reserving scratch space for one `base.record()` decode and key derivation, removing publication `base.verify()` calls, correcting `is_compact_restart_store` docstring, removing `_sha`, `TYPE_CHECKING`, `_compact_migration_spatial` `iter_logical_json`/unused `persist`, and unused params on `is_compact_restart_store` with caller updates in `materialise_endpoint._working_copy` and `run_prepared_restart`; `materialise_endpoint._stream_stats`; slimmed `support.checked` with caller update in `sphere.py`, plus `row_fragments`; non-prism `_thickness_ratios`/`_check_reference_mass` early returns and `material._real`/`_number`/`_memory`/`_incremented` cleanup; `transfer._audited`/`_audited_mesh` discarded caps and `produced`; `SphericalAtlasIndex.query` `seen`; `geometry._validate_shape`; `SphericalGeometry.polyline`/`from_projected_wkb` cached `chart.identity` and `_validated`; `damage_regularisation.apply` residual; `material_library` and `precursor` `definitions`; `precursor_execution.accept`; `remap_materials` identity-grid short-circuit and `_boundary_values` dead calls in `remapping`/`reuse`; `planar_exchange` hoisted vertex sum; and `finite_stock_inventory._closure`), and update affected line references in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev516` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev515 - 2026-12-20

- Replace `tools/runs/runq.py` `Mutex` directory creation and 120 s `rmdir` steal with a persistent non-blocking OS file lock on `MUTEX` (`msvcrt.locking` on Windows, `fcntl.flock` elsewhere, unlocked and closed on exit, never unlinked), matching the `DirectoryLock` pattern without adding a `shared/` dependency so process exit or kill releases the lock immediately; update `tests/test_runq.py` to contend on a real held lock without sleeping; `save()` and `record_peak()` already delegate to `_write_json_atomic` with `flush`, `fsync` and Windows `PermissionError` retries.
- Deduplicate inline `_ident` helpers in `test_differential_mesh_support_reuse.py`, `test_mesh_mpq_migration.py` (keeping `hashlib`) and `test_wall_screen_cache.py` (dropping unused `sha256`) onto `differential_fixtures.ident`, and extract `differential_fixtures.assert_seeded_run` for `test_end_mesh_query_saves.py`, `test_interval_solution_saves.py` and `test_pressure_transport_saves.py` (dropping unused `subprocess` imports while retaining each `TestCase` and `test_seeded_run` method); keep `test_run_exact_r9.declared_grid` inline because its schema, plain IDs and cell metadata differ from `heat_fixtures.sheared_grid`.
- Update `docs/SHARED_ENGINEERING.md` to index `assert_seeded_run` and align `test_interval_solution_saves.py` and `tools/runs/runq.py` line anchors. Leave `shared/src/atlas_shared/execution/save_points.py` for the next `atlas-shared` release, `tectonics/tools/check/check_i01_*.py` for a dedicated tooling change, and `tools/native/rust_mi_kernel` / `atlas_mi_kernel.dll` unchanged (no Atlas caller passes aliased or partially overlapping buffers to the native kernel).
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev515` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev514 - 2026-12-20

- Restore PB2002 external byte-pin checks (exact length and streaming Git blob SHA-1) in `verify_source_bytes` using a module-level pin table.
- Remove the redundant pre-staging `verify_source_bytes` call and import in `tectonics/tools/check/prepare_plate_reference.py`, return the verified `PB2002Dataset` from `acquire()` after publication, and pass it directly into `reference_dataset_report` or `ReferenceUsePlan(..., _dataset=dataset)` on `--download` so each staged input is verified once and the dataset is parsed once while keeping `--verify-only` independent and preserving redirect, size, budget, cancellation, and all-or-none staging cleanup.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev514` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev513 - 2026-12-20

- Remove throwaway ledger decoding, redundant wrappers (`verify_live`, `validate_saved`), the `validate_collar` wrapper and unused `_grouped_account_records` parameters and dead unpacking in `joined_consumer.py` (updating `collar3d.py`), drop the no-op metadata decode in `checkpoint_consumer.validate_live_call`, defer `joined-heat:` dict construction in `spatial_owner.py` to the non-composed branch, and remove redundant binding/borrowed rechecks and uncalled helpers in `native_issuer.py` (fixing the stale comment in `mesh_patch.py`).
- Remove discarded rational formatting, unused `phase_volume_per_area` volume comprehension, overwritten `by_piece` area summing, unused `expected` in `field_restore`/`_restore_fields` (keeping `_field_restore_stored`'s `expected=None` until its caller drops it) and redundant `energy` zipping in `patch_heat.py`.
- Remove discarded exterior-face, base-observation and idle cancellation loops plus unused `count`/`observation` parameters in `finish_kernel.py` (updating `finish_kernel_owned.py`) and `functionals_kernel.py`, dead `projection_plan`, no-op `encoded_equal` calls, discarded `ar.neg`/`ar.less` work and unused `method` on `_verified_private` in `issuer_resources.py` (updating `native_projection.py` and retaining `ProjectionNumerics.inventory`'s `self.value` liveness access), the discarded historical duration decode and its wrapper (using `control.duration` directly in both prepared restart drivers and correcting the producer's gate description), unused imports in `native_issuer.py` and `initial_workload.py`, and update affected line references in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev513` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev512 - 2026-12-20

- Remove redundant internal validation, dead stubs and discarded checks across kinematics, spherical network building, radial-layer construction, collar coverage (renaming `_candidate_and_coverage` to `_intersecting_patches` and dropping unused envelope `RadialLayer` construction), history splits (leaving assertions exercised by existing tests in place), lateral heat node checks, compact heat-ledger finiteness scans, geological column bounds and non-test-coupled `ArrayStore` chunk/manifest/reference re-checks (dropping discarded `_publish_put` reference lookups, unused SQL length projections, private `put_incremental` descriptor digests while keeping `reference()` digests, releasing `put_incremental`'s parsed parent manifest before calling `put()`, keeping transient reference sizing and descriptor release inside `_read_scope(budget=budget)` in `_put_inputs` (covering both normal and history routes) while loading each reference description once under the stage reservation in `_prepare_put` alongside chunk verification in a single read scope, and aligning the `ArrayStore` docstring with `get()` aggregate admission).
- Remove internal closed-state assertions and unused `_sealed` write in `variable_flexure.py`, internal array checks and unused `name`/`positive` parameters in `execution3d._array` (updating all callers in `execution3d.py`, `radial_strength.py`, `collar3d.py` and `evolution3d.py`), discarded `_array` conversions in `evolution3d._fields` and `collar3d._exterior_bound` (plus its `native_transfer.py` call and now-unused `exterior_heat` parameter on `collar3d.RegionalCollar3D.restore`), non-test-coupled internal and post-solver screens in `finite_flexure.py` (dropping the unused `shape` parameter from `work_bytes()` and updating its test call in `test_w04_finite_region.py`, avoiding redundant `input_shape` pricing in `solve`, and limiting `reuse.cached_finite_flexure` load sizing to cache capture) and `magmatic_transfer.py` (deleting `_names`, `KINDS` and write-only `_active`, removing internal `nonnegative=True` screening on `MagmaticInventory`, reshaping `sol.y` once after termination, updating the variable-mass method label from `nonnegative-admission-DOP853` to `DOP853` which changes variable-mass plan/result identities, and preserving solver conditioning, exhaustion, step limits, termination status, phase selection, cancellation and existing test-exercised empty-donor/solid-remobilisation refusals), and dead `ChargeSpec.__post_init__` / `ContentCache._validate` stubs in `content_cache.py`.
- Update affected line references in `docs/SHARED_ENGINEERING.md` and `tectonics/docs/how-it-works/06-physical-integration.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev512` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev511 - 2026-12-20

- Remove redundant re-validation, unused parameters, empty no-op validation stubs (post-init hooks, dormant-source checks, differential certification checks, and text checks), discarded state-descriptor reads, and dead caller work across internal and store-backed regional coupling restores (`restore_exchange`, `RegionalBoundaryFunding.restore`, `PreparedRegionalOwner.restore`), `PreparedRegionalOwner.advance`, `regional_interval`, `collar_geometry.fund_full_cells`, `spatial_records_patch`, and `RegionalWorkflow`/`CollarWorkflow`, remove `validate_birth_stocks`, drop the discarded root restore in `RegionalWorkflow.open` (reusing initial root arrays on sequence-0 refresh), and drop redundant chain-link key presence checks on workflow refresh.
- Skip the cold-reopen support-inventory SHA-256 loop in `open_support_source` by carrying forward the persisted `SupportBinding`, remove the unconsumed segment manifest verification route (`SegmentBackend.verify` and `VerificationEvidence`) along with its discarded `persist_mesh` and link-record calls in `spatial_workflow_patch.py`, and drop redundant per-ID/count checks before publish hashing while keeping publish-side binding emission and partition opening unchanged for saved-format compatibility.
- Remove the dead live-store check in `heat_ledger_issuer_patch.require_candidate` (`fresh_interval_driver` and `joined_consumer` heat path), remove `TOKEN_ENTRY_CHARGE`, the discarded pending-token return, and four unused positional parameters (`file` in `open_pending` and `adopt_and_promote`, `requester_interval` in `resolve_manifest` and `resolve_chunk`) along with their caller arguments (`reopen_fresh_restart.py`, `snapshot_store.py`, `test_fresh_reader_core.py`, `test_retained_balance.py`) and `segment_store`'s requester helper, and remove redundant internal re-hash, re-walk, metadata and no-op stub checks in `interval_store_set.py` (with the matching `compact_restart_store.py` caller update) and `segment_store.py` (skipping the opening index walk when neither ancestor owners nor a lookup directory is needed, and replacing discarded seal manifest fetches with direct locator interval referencing), while keeping crash-completion checks and carried file digest computation, and update affected docstrings and `docs/SHARED_ENGINEERING.md` line references.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev511` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev510 - 2026-12-20

- Remove redundant internal re-validation, dead helper chains and unused arguments across interval catalog loading and publication (using digest-only reads during compare-and-swap), compact mesh and partition stores (avoiding duplicate manifest reads and publish read-back), and stored partition DAG loading (replacing full int64 offset-pool copies with a bounded O(1)-memory cancellation-aware span scan), while keeping atomic catalog replacement, decoding, keys, lookup and resource admission intact.
- Remove the unused `CaptureReader` path, its reader-only helpers, and the now-unused historical file identity helper while keeping atomic capture writing and path/regular-file checks.
- Remove redundant internal geometry, support, publication, transfer (dropping removed graph-build scratch charges and post-binding re-checks), batch-owner flags, trace and pressure checks (dropping the unused no-op call here) while preserving leaf work accounting, geometry cleanup, and saved-format compatibility, and update `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev510` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev509 - 2026-12-20

- Remove unused setup, validation, residual, radial-bounds, and local helper dead work across plate-driving, strength, and pressure-coupling modules (`edge_sum`, `motion_port`, `solve_radial_strength`, `_name`, `BeltMaterial.__post_init__`, `nonlocal_line`, and radial-bounds unpacking in `pressure_coupling` and `spatial_pressure`), and update affected line references in `docs/SHARED_ENGINEERING.md`.
- Remove redundant internal re-verification, runtime re-capture, decode/re-encode round-trips, unused worker `ExecutionContext('reference')` wrappers, and pass-through helpers across parallel dispatch bindings, worker completion, child polling, pressure batch completion, and execution (`_validate`, `JobBinding._read`, `JobBinding.__post_init__`, `JobBinding.record`, `JobBinding.verify`, `JobBinding._dispatch_token`, `worker_complete`, `_carried_record`, `_carries`, `_payload`, `BatchBinding._read`, `BatchBinding.verify`, `BatchBinding._verify_record`, `_owned_requests`, unused `binding`/`context` parameters on `_batch_worker_complete`, worker `ExecutionContext('reference')` wrappers in `worker_main`, `_batch_body`, `_kept_worker`, and `pressure_walls.batch_worker`, discarded `process.cmdline()` polling in `_Child._worker_record`, and duplicate parent ALE and remap checks in `KernelExecutor._stream`), carry issued `record_sha256` digests through `OwnedDispatch.result`, keep `OwnedBatchDispatch._result`'s conditional CPython size-bounded `_interface_facts` decode via `_interface_result` alongside `_measure_result`, and preserve the pressure-wall completion receipt echo and kept-worker collection.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev509` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev508 - 2026-12-20

- Remove the empty mechanical-operator scope on cache hits in `evolving_mechanics.evaluate` while keeping entry cancellation checks and solve-path leases intact.
- Remove redundant fresh-product validation (`product_sha`, `check_mode`, extra copies) and authenticated cache record/row re-validation in `w12_executor` and `w12_graph` (`check_encoded=False` on cache restore), preserving copy ownership across caller inputs and restore hooks; remove the orphaned `w12_snapshot.product_sha` helper while retaining `_product_bytes`; drop the redundant `expected_context` self-argument in `read_tectonics` and JSON round-trips on `assembly._context` / `PreparedColumnAssembly.context`; and share `lonlat_cartesian` projection in `reference_dataset` while removing duplicate endpoint validation, validation-only `lonlat_vectors` calls in `reference_use`, and `check_finite` scans on the internally assembled bands and RHS in `SurfaceProjection`.
- Remove the unmatched `test_w01*.py` glob and the unrelated `w01_workflow_fixtures.py` entry from `check_w07_workflow.sources()` (keeping the four executed W01/W07 fixtures; the retained `test_w07_geology.py` remains in the broader test inventory), eliminate duplicate dependency file reads in `new_world_evolution._adapter_binding`, remove repeated mapped wall-count/max-leaf consistency checks in `pressure_walls` worker opening while preserving per-ledger accounting, read settled `reserved_bytes` once from `budget.statistics()` in `_settle_workload_resources`, and update affected line references in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev508` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev507 - 2026-12-20

- Restore the pinned usage string in the initiation curve extraction tool so its raw file digest matches the frozen decision record without modifying the case file.
- Remove redundant consumer checks already established by their producers: support inventory binding re-comparison after opening, duplicate end-of-workload compact storage verification (still verified at finalisation, with the workload-end receipt checks updated accordingly), review-route record-identity re-canonicalisation (keeping full record-identity equality), redundant chunk offset and length checks in compact support, partition, and spatial-audit reads (keeping the support content digest check), and an unreachable vector shape re-check.
- Remove the redundant digest wrapper and duplicate fresh-product encoding in the W12 executor, move mode checking into the executed-producer branch, and update affected line references in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev507` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev506 - 2026-12-20

- Remove a discarded exact-fallback product loop, its unused primitive-row copy, its unverified column counter, and the stale algorithm label in both exact rank-reduction fallback paths while keeping exact column-identity outputs, target residual checks, and the modular path's original-row certificate intact. Remove an unused internal parameter and empty branch.
- Update the affected certification-kernel line references in `docs/SHARED_ENGINEERING.md` and `tectonics/docs/OPTIMISATION_REFERENCE.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev506` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev505 - 2026-12-20

- Restore closed-handle, closed-store and read-only pending-view lifecycle refusals, token binding on reopened and evicted interval handles, closing identity and nested-batch consistency checks on read batches, catalogue-identity, reason, normalised accepted-name, path, live-candidate and seal metadata checks on orphan quarantine, seal-token and candidate head-reference binding across candidate sealing, promotion and adoption, declared reference-closure enforcement on sealed resolution without per-chunk set allocation, and full single-pass pending-file, seal-digest, head-binding and reader-view-digest verification before adoption.
- Bound native chunk counts before decoding. Restore duplicate JSON key rejection, shared unsigned 64-bit integer and lowercase SHA-256 validation, UTF-8 text checks, accepted-head and retained-scope validation for segmented records, along with root schema, identity, reference, key and index checks, binding-page schema, bounds and SHA-256 verification, opening-walk Merkle branch and leaf structural validation, depth limits, pre-bounds entry shape checks, ordinal/coverage continuity and content Merkle root verification.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev505` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev504 - 2026-12-20

- Restore the documented basal-closure endpoint, open-base strip window and depth, exterior mapping, component-row, and whole-stock transfer admission checks so they match the reference checking tool's refusal rules.
- Verify layout, binary64 array typing, and expected result identity when restoring saved regional exchanges, verify that finite birth stocks reproduce their declared entries during validation, and verify expected result identity when restoring boundary inventory checkpoints.
- Remove discarded exact-geometry, array-fetch, exact-sum, descriptor-decode, hash, and empty-stub work across basal and regional coupling modules while keeping checkpoint-integrity decode and footprint radial-layer checks intact, and update the regional workflow line reference in `docs/SHARED_ENGINEERING.md`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev504` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev503 - 2026-12-20

- Restore full producer, guard, root, continuation, and finalisation validation in the prepared-restart reader: enforce exact integer guard limits matching the start-gate decision and available-bytes bound, ordinary non-linked paths, bounded duplicate-key-free JSON snapshots, single-read catalogue inventory pins, single pre-open non-compact checkpoint hashing for both store routes, canonical hex-rational pairs, spatial audit completeness, nine-group compact successor identities, reused root authentication, and existing retained-scope release validators.
- Share pre-advance heat gate capture and completed endpoint assembly between the fresh and prepared interval drivers while preserving lazy diagnostic report lookup under error-noting for prepared runs and removing duplicate logic and unused imports.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev503` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev502 - 2026-12-20

- Verify compact partition references, stored columns, support lookup order and the streamed partition identity when reopening a partition. Looking up an unknown support by ID now raises `KeyError`.
- Check uniform and palette payloads before decoding, reject missing or mismatched chunks and guard against chunk sizes smaller than one element. Check array references against their store and descriptor while preserving empty snapshots and high-dimensional arrays.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev502` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev501 - 2026-12-20

- Verify that a reopened partition support source matches its requested inventory binding before returning it, closing the opened partition on mismatch.
- Verify co-resident compact mesh alias references, returned reference equality and array descriptor digests during workflow array reads, require sealed matching-scope partition supports when constructing compact mesh contexts, and verify published v3 mesh stored references and canonical root bytes (both inline and moved-header layouts) directly from the publication path before binding.
- Reject stale current plan graphs when creating parent-geometry restart bindings, and remove the unused legacy record-patching helper referencing a retired internal module path.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev501` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev500 - 2026-12-20

- Validate nonnegative exact volume-width and positive integer leaf budgets before enclosing curved shell cells, and retain the root leaf's predicate-work charge across subdivision iterations.
- Verify replaced-boundary existence and plate owner order when constructing differential plate boundary lifts, and require solved plate identifiers and angular rates to match the audited interval.
- Enforce nonnegative absolute reservoir pressure on excluded support cells and verify that all declared source layers are covered during current differential pressure forcing.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev500` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev499 - 2026-12-20

- Reject invalid radial depths at construction. Enforce radial-layer typing, radial-layer requirement for angular clipping, and whole-recipient containment within the radial layer during exact cell overlap queries.
- Enforce nonnegative ordered enclosures, total-within-bounds checks, exact closure in bounded volume partitioning, and zero uncovered positive-volume residual in full-cell collar angular coverage checks.
- Enforce history-split group shape, non-empty face sequences, unique face and history assignments, typed single-per-cohort split sequences, single-group no-op refusal, and distinctness from the parent cohort history reference.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev499` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev498 - 2026-12-20

- Reuse ordinary-path checks in interval catalogue and capture transport files, enforce safe SQLite basenames and reserved-name checks, and restore catalogue size, schema, canonical-JSON, contiguity, duplicate-filename, parent-seal and reference-closure checks.
- Reject invalid expected SHA-256 values, duplicate header keys, unknown magic or oversized headers before reading, truncated reads and mid-read file changes, and enforce logical-byte and EOF bounds in capture reading. Refuse oversized headers before writing and remove an unused backend passthrough helper.
- Update the stale usage string in the initiation-curve extraction tool.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev498` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev497 - 2026-12-20

- Validate declared lateral-heat node face membership, 3-vector shape, finite nonzero direction and containment using each patch's issued spherical chart (including holes) with a shared vertex map, and drop unused contact pair tracking in the internal lateral network helper.
- Validate geological limit fields as nonnegative integers, enforce geological case limits, catalogue typing and uniqueness, selector geometry rules, snapshot array inventory and digest checks, and column layer-stack closure and resolvable-boundary checks, reusing shared SHA-256 validation.
- Remove unused private heat sizing/cancellation stubs, an unused import and parameter in the heat forward kernel, dead no-op blocks in mesh construction, shortening teardown and precursor execution policy, and redundant attribute/loop code in geological case assembly.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev497` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev496 - 2026-12-20

- Enforce vector dimensions across `Rotation`, `rigid_velocity` and `boundary_motion`, require a `Rotation` operand in `Rotation.then`, validate `Rotation.apply` backends, positive integer batch sizes, non-empty 3-vector shapes and stable capture shapes, restore the 16-epsilon unit-norm bound when rebuilding stored rotations, and raise `TectonicsError` on overflow or invalid operations in `rigid_velocity` and `boundary_motion` while removing redundant array wraps on returned boundary-motion tuples.
- Refuse spherical networks on construction and restoration that reuse face, plate or boundary identities already listed as retired in lineage.
- Enforce context-manager entry and active-owner guards on component-volume query batches so pre-entry, re-entrant, post-close and post-failure measurement calls fail with `RuntimeError`.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev496` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev495 - 2026-12-20

- Restore blockwise finiteness verification when constructing detached compact heat snapshots so non-finite floating-point entries raise `TectonicsError` instead of being admitted.
- Restore array descriptor, chunk coverage and SHA-256 content-hash checks on compact mesh support reads, validate compact mesh root metadata, key digests, packed support descriptors and array inventories (including refusing missing roots cleanly), and verify the caller's expected geometry identifier on open.
- Remove unused placeholder helpers from ocean checkpoint restoration, enforce schema, kind, plan, motion-plan, execution, float-clock and state-identity equality on restore, verify first-exit export counts, and pair exported accounts strictly.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev495` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev494 - 2026-12-20

- `atlas_tectonics.thermal.magmatic_transfer`: enforce thermodynamic conventions and phase rules on declared magma sources at preparation and in each published remainder, enforce execution-context and plan lifecycle checks against closed or re-entrant use (after cancellation checks), require unique node and component identifiers and supported magmatic node kinds, and refuse failed variable-mass integrations, self-transfers, empty pass-throughs, isolated empty heating, matrix and vector shape mismatches, unresolved clocks, mismatched declared end times and negative extensive transfer stocks.
- `atlas_tectonics.mechanics.finite_flexure`: validate uniform-plate boundary mode pairs and packed load shapes, refuse exterior loads and omitted-load bounds on plates with physical ends, refuse out-of-range continuous far-field responses, and remove a discarded boundary calculation.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev494` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev493 - 2026-12-20

- Basal coupling now raises `BasalRefused` (`REFUSED_INVALID_INPUT`) for undeclared or non-string material identifiers in incoming states and cohorts.
- Closed `VariableRigidityFlexure` plans refuse re-entry and further solves with `TectonicsError`. They cannot retain new factor storage after closure.
- Regional 3D inputs must have real numeric types, the expected shape and finite binary64 values. Viscosity must be strictly positive. Scalar inputs are checked before expansion, even for empty fields.
- `atlas-shared` remains at `0.1.48`. The version bump to `0.1.0.dev493` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev492 - 2026-12-20

- Record and refuse surviving admission workers, compare reopened record identities before reporting agreement, and check the reader verdict, runner pin, sealed entry, pending view and review approval before adoption.
- The version bump to `0.1.0.dev492` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev491 - 2026-12-20

- Retire the duplicate `tectonics/cases/plate_reference_use_policy.json`. Checkouts and installed packages now read the same policy beside `plates/reference_use.py`. Keep its bytes in the verification inventory, update five references in four tectonics documents and record the move in `docs/RETIRED.md` and `docs/SOURCE_MOVES.tsv`.
- The version bump to `0.1.0.dev491` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev490 - 2026-12-20

### Shared 0.1.48

- Prevent repeated entry and competing registrations of a revocable owner. Preserve shutdown failures and retry interrupted cleanup only on explicit exit.
- Reuse the Windows kernel bindings for module lookup and the counted-block allocator selection rule for metering.
- Ignore delayed burst cleanup from an earlier meter period so a borrowed mapping cannot release a new burst after a reset.
- Select profile source paths by length and then by name without preferring an obsolete snapshot.

### Tectonics

- Pin `atlas-shared[storage]==0.1.48`. Remove redundant record helper calls while preserving descriptor access, document the capture buffer requirement and pair history columns and blocks strictly.
- The version bump to `0.1.0.dev490` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev489 - 2026-12-20

- Keep the prepared MAGEMin worker available after a synchronised point refusal or a request encoding failure. Close it on detected transport, protocol or unpacking errors and on in-flight cancellation or timeout. Keep the previous metadata until the new point is assembled.
- Only `tectonics/tools/run/magemin_g25.py` changes in the adapter. The version bump to `0.1.0.dev489` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev488 - 2026-12-20

### Documentation

- Explain where compatible saved jobs resume after an Atlas update and how to preview a diagnostic restart.
- Show how to identify which build computed each output when a project spans several builds.

## 0.1.0.dev487 - 2026-12-20

- Remove nine redundant `__setattr__` methods in integration and private modules that forwarded assignments to `object.__setattr__`. The immutable owned bytes guard in `mesh_tables.py` and all other raising overrides remain in place. Update two source links in `docs/SHARED_ENGINEERING.md`.
- Nine modules across `tectonics/src/atlas_tectonics/{integration,_private/codecs,_private/integration}/` change (`shared/` is unchanged). The version bump to `0.1.0.dev487` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev486 - 2026-12-20

- Remove 17 redundant `__setattr__` methods that forwarded assignments to `object.__setattr__`. `LawResult.__setattr__` still refuses changes to constitutive results. Update six source links in `docs/SHARED_ENGINEERING.md`.
- Fifteen modules under `tectonics/src/atlas_tectonics/{crust,history,materials,planet,plates}/` change (`shared/` is unchanged). The version bump to `0.1.0.dev486` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev485 - 2026-12-20

- Remove 25 unused imports and six dead local assignments across 19 integration modules. Keep four workspace owners alive in escaping frames under the name `_failure_owner`. Retain the wall memo exports and both SciPy preloads. Update the checkpoint, transfer and heat references in `docs/SHARED_ENGINEERING.md`.
- In `differential_pressure._current_regions`, skip the discarded radial bounds calculation and its transient `i03-physical-volume` reservation per non-indexed cell. That reservation can no longer cause a budget refusal. The excluded-cell reconstruction at parent line 110 remains at line 108. This is partial work on GM-21, CD-25 and CP-16.
- Modules under `tectonics/src/atlas_tectonics/integration/` change (`shared/` is unchanged). The version bump to `0.1.0.dev485` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev484 - 2026-12-20

- Delete all `24` no-op `def __setattr__` pass-through overrides across the `18` `MD-25` domain modules in `mechanics/`, `regional/`, `subduction/`, `surface/`, and `thermal/` (`-66` net lines, `+0` added). Preserves `regional/transport3d.py:93-94`'s raising `__setattr__` override. `MD-25`'s immutability-restoration half remains D1/D3-gated. Updates shifted `#L` anchors in `docs/SHARED_ENGINEERING.md` (`variable_stokes_execution.py#L148 -> #L146`, `water.py#L139 -> #L136`, `hillslope.py#L218 -> #L215`) and `tectonics/docs/how-it-works/06-physical-integration.md:2871` (`collar3d.py#L592 -> #L589`).
- Eighteen modules under `tectonics/src/atlas_tectonics/{mechanics,regional,subduction,surface,thermal}/` change (`shared/` is unchanged). The version bump to `0.1.0.dev484` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev483 - 2026-12-20

- Remove 65 lines of obsolete string-based source patching from `geometry_transfer.py` (partial GM-22). The active collar and partition bindings in `differential_geometry.py` and both parent geometry graph calls remain unchanged.
- `tectonics/src/atlas_tectonics/_private/integration/geometry/geometry_transfer.py` changes (`shared/` is unchanged). The version bump to `0.1.0.dev483` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev482 - 2026-12-20

- Remove dead boilerplate left after check removal across eight integration coupling and workflow modules (`CP-19`, `-34` net lines, `+0` added). This removes eight no-op `def __setattr__` pass-through overrides (`PreparedExteriorOwner`, `PlateBoundaryLift`, `PreparedRegionalDriving`, `PreparedRegionalOwner`, `RegionalBoundaryFunding`, `PreparedW04Support`, `PreparedW07Workflow`, `PreparedW06Workflow`), two unread `self._sealed = True` assignments (`PreparedW04Support`, `PreparedW06Workflow`), and four empty `if`/`else: pass` branches (`drained_column_workflow.py`, `regional_evolution.py`, `regional_mechanics_workflow.py`). The two raising `__setattr__` overrides in `regional_evolution.py`, all cleanup `except BaseException:` handlers, and called emptied stubs remain intact. Updates `docs/SHARED_ENGINEERING.md` anchors `exterior_state.py#L221 -> #L218` and `spreading_and_margin_workflow.py#L198 -> #L194`.
- Eight modules under `tectonics/src/atlas_tectonics/integration/` change (`shared/` is unchanged). The version bump to `0.1.0.dev482` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev481 - 2026-12-20

- Delegate `i03_fixtures.angle` to `atlas_shared.formulas.sphere.angle_array` after conversion with `np.asarray(..., dtype=float)` (PF-09). The fixture alias and 24 direct `F.angle` calls across nine history modules and `test_i04_staircase.py` are unchanged. The comparison covers finite direction vectors and rows, including broadcasting. No caller supplies zero-dimensional scalars, which can now return an angle instead of raising `AxisError`.
- `tectonics/src/atlas_tectonics/_fixtures/tests/i03_fixtures.py` changes (`shared/` is unchanged). The version bump to `0.1.0.dev481` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev480 - 2026-12-20

- Rename `tectonics/tests/integration/check_native_transport.py` to `tectonics/tests/integration/test_native_transport.py` (`R100`, unchanged contents), simplify `tectonics/verify.py` `FULL_PATTERNS` to `('test_*.py',)` (dropping the redundant second `discover()` pass), update `tools/test_impact.py` to reuse `_runner.full_patterns(root)` per tree and `_runner.DEFAULT_FULL_PATTERNS` for legacy maps without `scope`, make `tools/run_tests_parallel.py`'s `--pattern` help tree-relative, and update `test_verification_profiles.py`, `test_verification_quick.py`, and `docs/DEVELOPMENT_TOOLS.md` (`IT-09`). `tools/run_tests_parallel.py` retains `DEFAULT_FULL_PATTERNS` (`test_*.py`, `check_native_transport.py`) and its fallback tests in `tests/test_development_tools.py` for older trees. `docs/DEVELOPMENT_TOOLS.md:394` retains its historical run record. For this module use `--only tests.integration.test_native_transport`. Discovery order changes. No speedup or execution parity is claimed.
- `tools/test_impact.py` and `tools/run_tests_parallel.py` change, so the development/tools binding changes. `tectonics/tests` renames one module.
- `IT-07` counts remain `4` package-qualified (`3` callers, `3` targets) and `4` broader (`3` callers, `3` targets), with `test_native_transport.py` replacing `check_native_transport.py`.
- Package sources in `tectonics/src` and `shared` are unchanged. The version bump to `0.1.0.dev480` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev479 - 2026-12-20

- Consolidate tooling source-digest checks (`check_source_digest`) and bounded canonical JSON encoding (`bounded_json_bytes`, `_plain`) in `tectonics/tools/run/new_world_contract.py` across the active `new_world_*` tools and `assess_boundary_kinematics.py`, removing unused `import json` in `new_world_native.py` and `import math` in `new_world_project.py` (`TT-16`). Unvalidated callers (`new_world_evolution`, `new_world_native`, `new_world_motion`) keep whole-record encoding before limit checks; read `OSError` propagates unchanged unless `missing_message` is supplied (`new_world_thermal`); `new_world_job` adds `new_world_contract` to its pinned `_LOADED`/`_HELPERS` set; and `new_world_boundary.py` remains untouched (`TT-14`).
- Share non-blocking file-descriptor locking (`lock_fd`, `unlock_fd` using mandatory Windows byte locks and advisory POSIX `flock`) in `tectonics/tools/report/read_tectonics.py` between `tectonics_job._lock` and `i02_column_workflow._held`, leaving `w12_store.py` self-contained inside `w12_graph._KERNEL`. Index all three shared helpers in `docs/SHARED_ENGINEERING.md`.
- Package sources in `tectonics/src` and `shared` (`0.1.47`) are unchanged. The version bump to `0.1.0.dev479` changes W12 execution identity under the `0.1.0.dev428` continuation rules; I02 `SOURCES` (`tectonics/tools/run/i02_column_workflow.py`, `tectonics/tools/run/tectonics_job.py`, `tectonics/tools/report/read_tectonics.py`), New World `job._sources()` (including `new_world_contract.py`), and the named New World adapter/assessment bindings change accordingly while W12 kernel identity and `tests/`/`tools/` development inventories keep their separate bindings.

## 0.1.0.dev478 - 2026-12-20

- Scope `pressure_walls.batch_worker`'s input-decoding `ExitStack` to each opened ledger and release each ledger's input reservation when that ledger is dropped on reset, exceptions including forced decline and partial opening failure, normal completion or `BaseException` (`CP-04`). A result declined for size can still reuse the healthy decoding for the next wall.
- `tectonics/src/atlas_tectonics/integration/coupling/pressure_walls.py` changes (`shared/` is unchanged). The version bump to `0.1.0.dev478` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev477 - 2026-12-20

- Disable `argparse` long-option abbreviations on `tectonics/src/atlas_runtime.py`'s profile/save-root parser, reject abbreviated `--profile`, `--profile-sha256`, and `--save-root` spellings (including duplicate-option pin/save-root overrides) in one linear pre-delegation scan stopping at `--`, and refuse `--save-root` on CLI `prepared` before profile hashing or runner import (`PF-04`). `_load_engine` is unchanged. Direct `_load_engine('reopen_fresh_restart', ..., save_root=...)` continues to relocate moved saves.
- `tectonics/src/atlas_runtime.py` changes (`atlas_tectonics/` and `shared/` are unchanged). The version bump to `0.1.0.dev477` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev476 - 2026-12-20

- Share failure recording and meter, budget and CPU accounting across the four prepared and fresh runners and readers in `run_prepared_restart.py` (CD-27). Only producers share `_close_workload_guard`. The fresh reader retains its scope release order and unconditional guard close attempt. The prepared reader checks for live children before checking and closing its guard.
- Index the helpers in `docs/SHARED_ENGINEERING.md` and update shifted references there and in `docs/SYSTEMS_REFERENCE.md`.
- Package sources in `tectonics/src` change in the four `_private/integration` entrypoints. `shared` remains unchanged at `0.1.47`. The version bump to `0.1.0.dev476` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings. Full-interval and scientific acceptance remain on hold.

## 0.1.0.dev475 - 2026-12-20

- Share regional 3D Stokes verification builders (`pattern`, `quadrature`, `prepare`, `request`, `zeros`, `solve`), `_RegionalExecutionAssertions`, and `_process_memory` in `tectonics/tests/fixtures/regional_execution3d_fixtures.py` and index them in `docs/SHARED_ENGINEERING.md`. `test_optimisation_multigrid.py`, `test_regional_solver_selection3d.py`, `test_stokes3d_accuracy.py`, and `_DIRECT_PEAK` in `test_regional_execution3d.py` now import from the fixture directly, leaving all three caller modules with zero cross-test imports while retaining `cross_shear`, `RegionalExecution3DTests` subclassing in `test_regional_multigrid3d.py`, and `getTestCaseNames` checks in `test_verification_profiles.py`.
- Append `tests/fixtures/regional_execution3d_fixtures.py` to `check_regional3d.bindings()` alongside the existing regional 3D test paths. Earlier reports retain their original digests.
- `IT-07` remains partially open with `4` package-qualified imports (`3` callers, `3` targets) and `4` imports in the broader inventory (`3` callers, `3` targets), all `TestCase` subclass or class-inspection references (`check_native_transport.py`, `test_regional_multigrid3d.py`, `test_verification_profiles.py`).
- Package sources in `tectonics/src` and `shared` are unchanged. The version bump to `0.1.0.dev475` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev474 - 2026-12-20

- Share tectonic-history case builders, raw temporary store policy, constants, and array reader in `tectonic_history_fixtures.py` (with `strict=True` on its `zip` call). `test_validation_gaps`, `test_w12_ports`, `test_w12_publishing`, and `check_tectonic_history` now import the fixture directly. `test_tectonic_history.py` retains `evaluate`, `InterruptingStore`, and `TectonicHistoryTests`.
- Fresh `check_tectonic_history` `source_binding()` inventories now record `tests/fixtures/tectonic_history_fixtures.py` in place of `tests/history/test_tectonic_history.py` and no longer record the empty `tests/history/__init__.py`. Earlier reports retain their original digests.
- `IT-07` remains open with `6` package-qualified imports (`5` callers, `3` targets) and `7` imports in the broader inventory (`6` callers, `3` targets).
- Package sources in `tectonics/src` and `shared` are unchanged. The version bump to `0.1.0.dev474` changes W12 execution identity under the `0.1.0.dev428` continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev473 - 2026-12-20

- Share W07 workflow preparation, store policy and output signatures in w07_workflow_fixtures.py. W07 workflow tests, W12 ports and publishing tests now import the fixture directly.
- check_w07_workflow no longer imports any test module. Its sources() inventory replaces tests/integration/test_w07_workflow.py with tests/fixtures/w07_workflow_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 9 package-qualified imports (8 callers, 4 targets) and 10 imports in the broader inventory (9 callers, 4 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev473 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev472 - 2026-12-20

- Encode each W12 graph recipe, cached product and restored inspection source once per validation using parse_sha, product_sha and the existing snapshot.sha. Keep separate validation and isolated-copy hashing for live producer returns. UNKNOWN still validates its emission and encodes again for hashing only on a miss.
- Share the W12 binding verifier across adjacent registrations during parsing and completion. Keep every stage identity check and the checks around store and producer operations. Remove duplicate checks immediately around the executor and an extra copy of the inspection input. Each removed binding check saves one plan.verify() call and one adapter-source read. In the two-stage run_graph probe, binding-driven checks fell from 15 to 11 cold and from 11 to 7 warm. The native product reads are unchanged.
- The graph adapter, snapshot and executor changes update the cache namespace and managed-job source bindings. Old entries cannot satisfy the new namespace. Later hits require a successful write. Compatible earlier jobs can continue subject to existing input, verified native dependency and attempt limits.
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev472 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev471 - 2026-12-20

- Share the W07 geological binding fixture across regional geology and workflow tests. test_w07_workflow no longer imports another test module.
- Add w07_geology_fixtures.py to the maintained check_w07_workflow.sources() list. The existing test_w07_geology.py entry remains for continuity. Earlier reports retain their original digests.
- IT-07 remains open with 11 package-qualified imports (8 callers, 5 targets) and 12 imports in the broader inventory (9 callers, 5 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev471 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev470 - 2026-12-20

- Move W03 workflow and initialisation fixtures into w03_workflow_fixtures.py. Ten test callers and check_evolving_inputs import the shared fixture directly. Seven test modules lose their last cross-test import.
- Fresh check_evolving_inputs, check_tectonic_history and check_w11_scale source inventories now record w03_workflow_fixtures.py in place of test_w03_workflow.py and no longer record the empty tests/integration/__init__.py. Earlier reports retain their original digests.
- IT-07 remains open with 12 package-qualified imports (9 callers, 6 targets) and 13 imports in the broader inventory (10 callers, 6 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev470 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev469 - 2026-12-20

- Share predictor views, temporary save folders and the kernel harness in heat_save_fixtures.py across predictor, finish, HHO checkpoint and restored-pool tests. Keep heat and budget imports local. The resumed finish test now uses the full harness with a single callback patch. The saved pair bypasses preparation and predictor stages. The predictor interruption now shares the finish tests' Stop(RuntimeError) base. ExitStack unwinds partial patch setup.
- No explicit tools/check source list or dedicated source_binding() caller tracks these five Python files.
- IT-07 remains open with 22 package-qualified imports (16 callers, 7 targets) and 23 imports in the broader inventory (17 callers, 7 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev469 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev468 - 2026-12-20

- Move W01 planar and spherical workflow cases, cohort definitions, cohort values and reservoir boundaries into the indexed w01_workflow_fixtures.py. W01 acceptance and W07 geology no longer import other test modules. The cold restore subprocess imports boundaries directly from the fixture.
- check_w07_workflow.sources() now includes tests/fixtures/w01_workflow_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 22 package-qualified imports (16 callers, 7 targets) and 25 imports in the broader inventory (19 callers, 9 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev468 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev467 - 2026-12-20

- W12 graph execution records ordered dependency ports once and copies each independently only when a stage runs. The executor validates a producer return before copying it, checks the mode on both cached and computed products, and hashes the isolated stored product once. It retains the row without another copy and skips traversal of empty cache extras. Exact mapping types, nesting limits, independent store and restore copies and all verification calls remain in place.
- Product validation and hashing still encode separately. Adapter verification still reads the adapter source. The w12_executor.py change updates the graph cache namespace and job source bindings. Old namespace entries cannot satisfy new lookups. Later hits require a successful write. Continuation requires compatible inputs, verified native dependencies and remaining attempts.
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev467 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev466 - 2026-12-20

- Move shell supports, enclosures, meshes, polynomial and directed radial heat references to the indexed shell_heat_fixtures.py. Curved sliver heat no longer imports any tests. Direct HHO imports wall_measures._decode directly. No test imports test_enclosure_known_answers or test_heat_curved_sliver_accuracy. The HHO dependency on test_heat_finish_saves remains.
- No explicit tools/check source list or dedicated source_binding() caller tracks these three modules.
- IT-07 remains open with 24 package-qualified imports (18 callers, 8 targets) and 27 imports in the broader inventory (21 callers, 10 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev466 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev465 - 2026-12-20

- Move Stage-6 W01 forcing, networks, planar and spherical sections, reductions and store limits to the indexed w01_forcing_fixtures.py. Nine callers switch without line shifts, including the cold restore subprocess. test_w01_workflow, test_w01_workflow_geometry and test_w03_workflow no longer import other test modules.
- check_w07_workflow.sources() includes tests/fixtures/w01_forcing_fixtures.py alongside w01_geology_fixtures.py. Fresh check_evolving_inputs.py and check_tectonic_history.py source_binding() inventories replace tests/regional/test_w01_regional_forcing.py and tests/regional/__init__.py with the new fixture through test_w03_workflow.py. Earlier reports retain their original digests.
- IT-07 remains open with 24 package-qualified imports (18 callers, 8 targets) and 29 imports in the broader inventory (22 callers, 12 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev465 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev464 - 2026-12-20

- Move the synthetic heat finish problem into a shared fixture for serial and save-point tests. Both use the same results with one exterior branch, one time-step conversion and no redundant energy copy or unreachable neighbour fallback. No explicit tools/check source list tracks these tests.
- IT-07 remains open with 33 package-qualified imports (21 callers, 9 targets) and 38 imports in the broader inventory (25 callers, 13 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev464 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev463 - 2026-12-20

- Move manufactured heat references and scoring helpers into heat_fixtures.py. Accuracy, curved sliver and direct HHO tests alias the public fixture names. Curved sliver imports the rational decoder directly. Both relative imports of test_heat_accuracy are gone.
- The explicit gmpy2 import in reference is local to the cosine branch. The fixture adds no top-level gmpy2 import. The existing mimetic_heat to exact_arithmetic backend import path remains unchanged. No tectonics/tools/check source list names the four changed Python files.
- IT-07 remains open with 33 package-qualified imports (21 callers, 9 targets) and 39 imports in the broader inventory (25 callers, 14 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev463 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev462 - 2026-12-20

- Share the W04 coupling policy, source, elastic parameters, cell IDs and surface inputs through w04_regional_fixtures.py. All nine callers stop importing test_w04_workflow. Acceptance and variable workflow tests reuse PERIODIC. The separate 12 Pa workflow policy retains its authored source.
- check_tectonic_history.source_binding() no longer records tests/integration/test_w04_workflow.py because history now imports surface directly from the fixture. It still records tests/fixtures/w04_regional_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 33 package-qualified imports (21 callers, 9 targets) and 41 imports in the broader inventory (25 callers, 15 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev462 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev461 - 2026-12-20

- Move PLASTIC, prepare, initial, advance and full_stocks to regional_evolution3d_fixtures.py. The multigrid, solver selection and time accuracy tests and the regional evolution checker now use the indexed fixture directly. This removes ten cross-test imports and leaves time accuracy independent of other test modules. The advance helper builds empty stocks only when not supplied and preserves the same results.
- check_regional_evolution3d.bindings() and check_regional3d.bindings() now include tests/fixtures/regional_evolution3d_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 42 package-qualified imports (21 callers, 10 targets) and 50 imports in the broader inventory (25 callers, 16 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev461 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev460 - 2026-12-20

- Share initial and regional_case through w01_geology_fixtures.py and index both builders. All seven callers stop importing test_w01_initial_sampling. Compaction columns, plate cooling and thermal support now import no other tests. Build defaults only when not supplied, preserving identical states and explicit overrides.
- check_evolving_inputs.source_binding() no longer records tests/planet/test_w01_initial_sampling.py because the W03 workflow tests stop importing it. It still records w01_geology_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 51 package-qualified imports (21 callers, 11 targets) and 60 imports in the broader inventory (26 callers, 17 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev460 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev459 - 2026-12-20

- Share the evolving flexure source, periodic policy, supplied rigidity and absolute reference load in w04_regional_fixtures.py. Evolving flexure, history codec, history and validation gap tests use the indexed helpers directly. This removes the three imports of test_evolving_flexure and its unused class imports. Evolving flexure still imports test_w03_workflow and test_w04_workflow.
- check_tectonic_history.source_binding() no longer records tests/mechanics/test_evolving_flexure.py because the history tests stop importing it. It still records w04_regional_fixtures.py. Earlier reports retain their original digests.
- IT-07 remains open with 58 package-qualified imports (24 callers, 12 targets) and 67 imports in the broader inventory (29 callers, 18 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev459 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev458 - 2026-12-20

- Share W01 declarative geology records and case builders through w01_geology_fixtures.py, indexed in docs/SHARED_ENGINEERING.md. All 12 callers now avoid importing test_w01_geological_description. Material library, initial sampling, plate layout revision and regional forcing tests now import no other tests. Drop the unused local YOUNG and avoid rebuilding the regional network to identify its type in rich().
- check_w07_workflow.sources() now includes the extracted fixture alongside the existing top-level tests/test_w01*.py glob, which misses nested planet tests. This binds the extracted inputs without guaranteeing coverage of every indirect W01 dependency. Historical reports retain their original digests.
- IT-07 remains open with 61 package-qualified imports (24 callers, 13 targets) and 70 imports in the broader inventory (29 callers, 19 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev458 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev457 - 2026-12-20

- Move mixed into i05_fixtures.py and index both callers in docs/SHARED_ENGINEERING.md. I04 feedback now uses the fixture directly without constructing a PropertyPorts test case. This removes its only cross-test import and the last incoming import of test_i05_properties. No tools/check source list names that module.
- IT-07 remains open with 73 package-qualified imports (28 callers, 14 targets) and 82 imports in the broader inventory (33 callers, 20 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev457 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev456 - 2026-12-20

- Share variable-rigidity profiles and accuracy settings through w04_regional_fixtures.py across W04 variable workflow, evolving flexure, history codec, history and validation gap tests. This removes all four imports of test_w04_variable_workflow. Evolving flexure still imports test_w03_workflow and test_w04_workflow. Update the shared engineering index.
- check_tectonic_history.source_binding() records loaded tests.* sources dynamically, including w04_regional_fixtures.py. Historical reports retain their original source digests.
- IT-07 remains open with 74 package-qualified imports (29 callers, 15 targets) and 83 imports in the broader inventory (34 callers, 21 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev456 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev455 - 2026-12-20

- Share Euler plate-coupling fixtures across direct and multigrid tests. Q is now read-only. The new regional_plate_coupling_fixtures.py entry in docs/SHARED_ENGINEERING.md links both callers. This removes the sole import of test_regional_plate_coupling. Multigrid still imports test_regional_execution3d and test_regional_evolution3d.
- The check_regional3d.bindings() list is unchanged. It computes the digest of test_regional_multigrid3d.py at runtime and never listed test_regional_plate_coupling.py. Historical reports retain their original digests.
- IT-07 remains open with 78 package-qualified imports (29 callers, 16 targets) and 87 imports in the broader inventory (34 callers, 22 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev455 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev454 - 2026-12-20

- Share steady 2D W07 Stokes helpers (pattern, prepare, inputs and solve) across regional execution, rheology and W12 port tests. This removes both imports of test_regional_execution. Rheology now imports no other test module. The reference fields and existing Stokes fixtures are unchanged.
- Index w07_execution_fixtures.py in docs/SHARED_ENGINEERING.md and include it in check_w07_mechanics._sources(). The check_w07_coupling.sources() list is unchanged. Earlier W07 reports retain their historical digests and cannot serve as --prior-report for the two-control supplement under the changed source map. The existing check rejects mismatches without repinning.
- IT-07 remains open with 79 package-qualified imports (29 callers, 17 targets) and 88 imports in the broader inventory (34 callers, 23 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump to 0.1.0.dev454 changes W12 execution identity under the 0.1.0.dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev453 - 2026-12-20

- Share W04 finite-region flexure settings and exterior loads across regional, combined acceptance, variable-rigidity and evolving flexure tests. This removes all three imports of test_w04_regional_workflow. The callers still import other test modules.
- Index the fixture in docs/SHARED_ENGINEERING.md. The history measurement tool records the new fixture among its loaded sources. IT-07 remains open with 81 package-qualified imports (30 callers, 18 targets) and 90 imports in the broader inventory (35 callers, 24 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev452 - 2026-12-20

- Share evolving regional mechanics inputs and prepared plans across mechanics, history and codec tests. Neither history test imports the evolving mechanics test module now. Use the registered test layout with tectonics on the import path.
- Index the fixture in docs/SHARED_ENGINEERING.md. The history measurement tool records loaded test sources, including the new fixture. IT-07 remains open with 84 package-qualified imports (30 callers, 19 targets) and 93 imports in the broader inventory (35 callers, 25 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev451 - 2026-12-20

- Share the W03 material and local compensation parameters between the
  thermal support and workflow tests. No test now imports
  `test_w03_thermal_support`. Both modules still import W01 tests.
- Index the shared fixture in `docs/SHARED_ENGINEERING.md`. The cooling
  models remain local to each test module. IT-07 remains open with 86 package-qualified imports (30 callers, 20 targets) and 95 imports in the broader inventory (35 callers, 26 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev450 - 2026-12-20

- Share the raw seeded-world settings builder across admission, solution save
  and Stokes tests. This removes both cross-test imports of
  `test_seeded_world_admission`. The solution save tests now import no other
  test module. Stokes accuracy still uses `.test_regional_execution3d`.
- Index the fixture in `docs/SHARED_ENGINEERING.md`. IT-07 remains open with 87 package-qualified imports (30 callers, 21 targets) and 96 imports in the broader inventory (35 callers, 27 targets).
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev449 - 2026-12-20

- Share spherical octant fixtures across W01, optimisation kernels and the New World builder. Remove the remaining imports of test modules from tectonics/tests/fixtures and index the shared builder in docs/SHARED_ENGINEERING.md. IT-07 remains open for other test modules.
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev448 - 2026-12-20

- Share synthetic underthrust fixtures between subduction, history and codec tests and index them in docs/SHARED_ENGINEERING.md. Both imports of the underthrust test module are removed. IT-07 remains open for other modules.
- The history measurement tool records loaded test sources, including the new fixture. Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev447 - 2026-12-20

- Move W05 extension and W08 finite-stock workflow fixtures into the shared test directory and index both in docs/SHARED_ENGINEERING.md. W12 now uses them directly, removing four cross-test imports and three W05 test case constructions. This completes the W05 and W08 portion of IT-07. Other subsystems remain open.
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev446 - 2026-12-20

- Share runtime relocation, adaptive rheology and result array fixtures across four R4.4 test modules. Remove both remaining imports between R4 tests and index the helpers in docs/SHARED_ENGINEERING.md. IT-07 remains open outside R4.
- Keep tectonics/src, shared and the W07 mechanics binding to stokes_fixtures.py unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev445 - 2026-12-20

- Share I03 history, bridge, junction, thin-face area and transient fixtures across 12 test modules. Remove all nine direct imports between I03 tests and both continuation script imports of sibling tests. Other IT-07 subsystems remain open.
- Load each v2, v3 and v4 control file once per interpreter for these 12 modules. Preserve the area calculation's zip truncation with explicit strict=False and index the fixtures in docs/SHARED_ENGINEERING.md.
- Package sources in tectonics/src and shared are unchanged. The version bump changes W12 execution identity under the dev428 continuation rules. Development, tools and test inventories have separate bindings.

## 0.1.0.dev444 - 2026-12-20

Share the R2 precursor test fixtures for spatial priors, execution policies
and sourced material states. Remove four imports from test modules and the
need to instantiate a test class to build a state. Resolve the material library
when needed so tests can still replace it. Add the fixture to the shared
engineering index. This completes the R2 precursor part of IT-07 only.
Other cross-test imports remain open.

Package source files are unchanged. The version bump changes W12 execution
identity under the dev428 continuation rules. The W07 workflow check binds
test_precursor_scaling.py directly, so earlier reports refer to its earlier
source. Public tooling binds the root development, tools and tests separately.

## 0.1.0.dev443 - 2026-12-20

Move shared W06 cooling, history and margin test helpers into the existing
workflow fixture module (IT-07). Remove nine imports from spreading test
modules so checkpoint, workflow and W12 consumers can use those fixtures
without loading the spreading test classes. Preserve truncation in four
moved zip calls and update the shared engineering links. This completes only
the W06 part of IT-07. Cross-test imports outside W06 remain open under IT-07.

Package source files are unchanged. The version bump changes W12 execution
identity under the dev428 continuation rules. Public tooling bindings cover
the root development, tools and tests directories separately.

## 0.1.0.dev442 - 2026-12-20

Complete the MD-24 helper consolidation with the preceding dev441 changes.
Use json_sha256 for ordinary spatial records while preserving graph and restore
identity handling. Hillslope now shares the erosion record and array hash.
Subduction uses frozen_asarray for its non-scalar arrays, avoiding a separate
contiguous copy for non-contiguous inputs. Update the three affected shared
engineering links. Keep the 3D transport cancellation helper local because it
calls a callable token first even when the token also provides is_set.

The version changes W12 execution identity under the dev428 continuation
rules. Separate recursive package source inventories apply to the W07 mechanics
and workflow, W08 shortening, I01 delivery, evolving inputs, tectonic history,
W11 scale and underthrust checks.

## 0.1.0.dev441 - 2026-12-20

Share the regional vertex reconstruction between rheology and dry strength
(MD-24). Keep the existing strength import and the same cell-centred stencil
with linear extrapolation at exterior edges. Use json_sha256 in mechanics
assembly, preconditioner reuse, finite stock and tectonic history, and regional
execution. This removes five duplicate definitions while preserving the
regional hash alias and material encoding errors. Update the shared engineering
index with the reconstruction and corrected binary64 quanta link.

The version changes W12 execution identity under the dev428 continuation
rules. Separate recursive package source inventories apply to the W07 mechanics
and workflow, W08 shortening, I01 delivery, evolving inputs, tectonic history,
W11 scale and underthrust checks.

## 0.1.0.dev440 - 2026-12-20

Reuse the shared longitude and latitude conversion and import it once for
plate reference edge validation (MF-16). Convert only the two endpoints for
curve closure while retaining all source coordinates and the existing threshold.
The separate MF-13 parser work remains open. Optional plate layout plots now
use the shared chord angle. Sampling and interpolated coordinates may change
after the comparison JSON has already been written.

SurfaceProjection retains the solve callable returned with its factorisation
routine. VariableRigidityFlexure still uses banded_solvers on demand to avoid
extra plan state for a cached import. Consider both callers when changing
banded_solvers.

The version bump changes W12 execution identity under the dev428 continuation
rules. The W07 mechanics, evolving inputs and W11 scale checks bind package
source digests separately.

## 0.1.0.dev439 - 2026-12-20

Build the belt declaration map once per non-empty boundary report (CP-15).
Reuse the temperature, depth and damage grids when publishing Picard and
Anderson solutions (MD-19). This saves one reconstruction per successful
nonlinear solve. Rejected refinement attempts already exit before that step.
The returned fields still determine the final rheology and certification.
Both changes preserve the arithmetic and leave the separate validation
questions open.

The version bump changes W12 execution identity under the dev428 continuation
rules. The W07 mechanics, evolving inputs and W11 scale checks bind package
source digests separately.

## 0.1.0.dev438 - 2026-12-20

Reuse the latest evolving mechanical response for an identical request (MD-07).
A repeat can now succeed with too little headroom for transient inputs. It returns
the same immutable result without rebuilding forces or entering the solver.
The evolving plan uses the private PreparedRegionalStokes2D._operation context
for ownership, lifecycle and cancellation checks. Changes to that context must
also account for evolving_mechanics.py. Capture each regional input shape once.
Exercise force cancellation and budget refusal on changed boundary inputs.

The version bump changes W12 execution identity under the dev428 continuation
rules. The W07 mechanics, evolving inputs and W11 scale check scripts bind
package source digests separately.

## 0.1.0.dev437 - 2026-12-20

### Integration, codec and fixture cleanup (audit IT-11)

- Removed 38 unused imports and marked or narrowed 10 loop bindings in 26
  test and fixture files. The heat jump test retains the selected stencil key.
  The precursor test still loads SciPy before recording thread pool limits.
  Other lint findings remain outside this partial cleanup.
- The version bump changes execution identity. The W12 continuation rules
  from `0.1.0.dev428` still apply. No package source changed.
- `check_w07_workflow.py`, `check_i01_column_admission.py`,
  `check_i01_melt_segregation.py` and `check_i01_water_flexure.py` bind
  reports to test files changed here. Earlier reports cannot be paired with
  the new test files.

## 0.1.0.dev436 - 2026-12-20

### Unused imports and loop variables in five domain packages and their tests (audit MF-18)

- Removed 86 unused imports and marked 17 unused loop bindings across crust,
  history, materials, planet and plates. The constitutive execution test still
  loads SciPy before recording thread pool limits.
- This covers part of MF-18. The geological case stubs and the plate layout
  measurement script are unchanged. Two shared engineering links now follow
  the moved source lines.
- The version bump changes execution identity. The W12 continuation rules
  from `0.1.0.dev428` still apply. Separately, `check_w07_mechanics.py` binds
  reports to source files, so earlier W07 reports cannot accompany these sources.

## 0.1.0.dev435 - 2026-12-20

### Coupling and workflow cleanup (audit CP-18)

- Removed 37 unused imports from 13 modules. Workflow exports no longer
  follow the base array chain for each field and discard the result.
  They still store the supplied array and its field metadata.
- Updated four documentation links to the corresponding source lines.
- The version bump changes execution identity. The W12 continuation rules
  introduced in `0.1.0.dev428` still apply. Separately, `check_w07_mechanics.py`
  binds reports to source files, so earlier W07 reports cannot be used with
  the changed sources.

## 0.1.0.dev434 - 2026-12-20

### Unused imports, locals and loop variables removed from 23 domain modules (audit MD-32)

- In the mechanics, regional, spreading, subduction, surface and thermal
  packages: 17 unused imports and one unused array (`ends` in
  `regional/forcing.py`) removed, and 22 unused loop variables resolved. Most
  are renamed with a leading underscore; `zip` loops keep their traversal.
- Four policy checks (`anderson`, `adaptive_inner`, `preconditioner_reuse`,
  `variable_stokes`) loop over field names only. The bounds paired with those
  names have been unused since `0.1.0.dev90`; each field is still converted
  with `scalar`, and nothing that release removed is restored.
- In `subduction.py` the nonlinear loop counts with `step` and sets
  `iteration = step` first, so the error record, statistics and result read the
  same count. Parity is by inspection; no new check was added.
- The version bump changes the package's execution identity (source edits
  alone do not); the W12 continuation rules introduced in `0.1.0.dev428` still
  apply.
  `check_w07_mechanics.py` hashes every source file, so earlier W07 reports
  cannot be paired with these sources (intended binding). One link in the
  physical-integration guide follows the moved line.

## 0.1.0.dev433 - 2026-12-19

### Unused imports and locals removed from ten geometry modules (audit GM-27)

- 24 unused imports and 2 dead locals removed from `differential_coupling`,
  `differential_ale`, `differential_geometry`, `dual_measures`,
  `spatial_records_patch`, `spatial_transfer`, `partition_adapter`,
  `partition_routing_patch` and `material_start`. In `exact_gmp.py` one
  binding is renamed `_failure_owner`: the workspace owner it keeps alive in
  the escaping frame, and the call, stay.
- `material_family_pose.py` changes only from CRLF to LF line endings;
  `material_start.py` changes to LF and also loses its unused `zero`. Both
  became CRLF in `0.1.0.dev90`; nothing that release removed is restored.
- Not changed: the eight unused imports in `differential_pressure.py` (audit
  GM-21) and the three `wall_measures.py` names that tests read.
- The version bump changes the package's execution identity (source edits
  alone do not); the W12 continuation rules introduced in `0.1.0.dev428` still
  apply. Two links in `docs/SHARED_ENGINEERING.md` follow the moved lines.

## 0.1.0.dev432 - 2026-12-19

### Unused imports and variables removed from 16 test modules (audit MD-33)

- Test files only (`tectonics/tests/` mechanics, regional, spreading,
  subduction and thermal): 36 unused imports and one unused assignment removed,
  and four loop lint findings resolved. Three loop variables are renamed
  `_i`/`_k`. In `test_w08_subduction.py` the loop counts with `step` and sets
  `iteration = step` first, so the same post-loop check reads the same value.
  No assertion changed. `ruff --select F401,F841,B007` reports none in those
  directories.
- `tools/check/check_w07_mechanics.py` hashes `test_stokes_r4_1.py` and
  `test_variable_stokes_r4_3.py` as sources. A report made before this change
  therefore cannot be paired with these files for `--fe-controls-only`; that is
  the intended source binding, and historical reports are unchanged.

## 0.1.0.dev431 - 2026-12-19

### New-world archives are bounded without private `zipfile` helpers (audit TT-07)

- Changed implementation. The new-world bundle and project readers now read a
  ZIP archive's declared end record (entry count, directory size and disk
  numbers, ZIP64 included) with `new_world_contract.zip_end_record` before
  `ZipFile` parses the directory, instead of CPython's private helpers. It reads
  the record as the pinned Python 3.12.14 does: a one-off comparison with that
  interpreter's private reader matched on 14 archives (plain, commented, short,
  shortened-comment, ZIP64 and corrupt ZIP64 cases), and the bundle still refused
  its four limit and damage cases before `ZipFile` was built. The limits, error
  codes and `infolist()` checks are unchanged. Repeat the comparison before
  moving Atlas to another Python.
- `new_world_contract.py`, `new_world_bundle.py` and `new_world_project.py`
  change their loaded source digests; bundles and projects saved by earlier
  versions continue as described for `0.1.0.dev423` and `0.1.0.dev426`.
- Audit PF-09, TT-18 and IT-09 are not changed here: PF-09's fixture lives in
  `tectonics/src`, TT-18's script is pinned by a frozen case, and IT-09's rename
  would churn many references for no functional gain.

## 0.1.0.dev430 - 2026-12-19

### Three repeated or unused calculations removed (audit TT-17, MD-08, MD-26)

- `regional_plate_coupling.py`: `PreparedPlateBoundary3D` encodes its mapping
  record once and hashes those bytes for `mapping_id`, instead of encoding it
  twice. Because the record includes the adapter's own source digest,
  `adapter_sha256` and `mapping_id` change with this edit, as with any edit to
  that file.
- `regional/execution3d.py`: `PreparedRegionalStokes3D` no longer builds an
  unused rigid-motion basis (left behind when its rank check was removed in
  `0.1.0.dev90`), so each construction skips one `(nodes, 3, 6)` array and three
  cross products. Work budgets are unchanged.
- `subduction/subduction.py`: the heat solve projects the velocity to nodes once
  rather than twice under `supg`, and no longer evaluates an unused per-edge
  coordinate array.
- Across dev429 and dev430, all 36 recorded result arrays were byte-identical
  for `PreparedSubduction(24)`, cases 1a and 1c with SUPG and Galerkin. The
  package version bump changes the execution identity. The W12 continuation
  rules introduced in dev428 still apply.

## 0.1.0.dev429 - 2026-12-19

### Chain restart works where Windows gives a folder a short (8.3) name

- Fixed. `chain_restart.py` failed with `not inside …` when the temporary or
  save folder was reached by its 8.3 short name (as on GitHub's Windows runners),
  because some paths were expanded to the long name and then compared with the
  short one as text.
- Changed behaviour. Staged and recorded paths now keep the save's own spelling
  rather than a long-expanded one. Paths are still resolved where a link could
  hide something: the Atlas package found by this Python, and the protected save
  trees. The given spelling is kept only when it names the same folder. Short and
  long names are compared only in long form.
- A journal's `written_with` holds one entry per folder however it is spelt.
  Earlier holders of that folder are kept, in order, in `written_before`, in
  every spelling they were written in, so a later move still maps a path
  recorded under either name; a `written_before` with nothing to keep is no
  longer left in the journal.
- Checks: `tests/test_iv1_chain_resume.py` under a normal and a short `TEMP`;
  existing tests now also cover a junction under, or as, the folder an imported
  file is read from, and both journal cases above.

## 0.1.0.dev428 - 2026-12-19

### A W12 save or managed job made by another version is read and continued

- Changed behaviour. `read_tectonics.py`, `view_tectonics.py`,
  `run_tectonics.py --resume`, the W12 worker and `tectonics_job.py resume`
  now accept a W12 save made by an earlier or later Atlas. The installed
  build computes the first unfinished output; `case.json`, a job's
  `request.json`, earlier outputs and earlier reports stay byte-identical.
  Fields, completed-output markers and native dependencies are still
  verified in full. A source change while a managed job runs still fails
  with `SOURCE_MISMATCH`.
- Three package sites keep a saved build label instead of requiring the
  current one: `regional/forcing.py` (`load_regional_forcing` restores the
  saved samples' `execution_id`, so saving again writes the same record),
  `regional/workflow.py` (`load_regional_workflow` reads the state's saved
  `execution_id`) and `integration/workflows/prescribed_support_workflow.py`
  (`_check_current` requires a well-formed label, not the current one).
  Labels must be lowercase 64-hex digests; they are format-checked, not
  cryptographic build authentication. No change to `codecs/storage.py`,
  `mechanics/assembly.py` or `shared/`.
- Which build made what: `case.json` `example_sources` names the case's
  creator (`provenance.source_match`); a product's `execution_id` names the
  runtime that computed it (`provenance.runtime_match`; the native state's
  `execution_id` is inherited lineage and can name an earlier build); a
  report carries `continued_sources` only when its writer's two
  example-source digests differ from the case's, so a package-only change
  shows in `runtime_match` alone; a managed job's `status.json` carries
  `continued_sources` and `continued_execution_id` for the last build, other
  than the request's, seen computing an output (`computed_outputs > 0`),
  judged on all its worker sources and runtime, and drops them when the
  request's own build computes one. Continuing needs a compatible plan:
  outputs are found by plan and output index. `verified.source_runtime` is now
  `source_match and runtime_match`, with `verification_scope` explaining it;
  the section geometry no longer requires it.
- A stop after an output's records are written but before its completion
  marker (output 1 or later) recovers on the first attempt under a build
  with a changed execution identity: its product and completion keys differ
  (they include that identity), and the earlier build's records stay in the store
  untouched and unreferenced by any marker. Before output 0, a stop before
  any conflicting write may proceed; a conflicting dependency or product
  refuses cleanly, keeping committed records.
- A fresh managed job captures its sources and runtime once for its request;
  the after-execution source comparison remains.
- Tests changed in place (no new test files, classes or methods):
  `test_w01_regional_forcing`, `test_view_tectonics`,
  `test_w12_section_geometry`, `test_w12_job_worker`, `test_tectonics_job`
  and a comment in `test_w12_graph_kernel`.

## 0.1.0.dev427 - 2026-12-19

### An interval-chain save is data: it continues on the recipient's own Atlas and Python

- Changed behaviour. `chain_restart.py --source-journal JOURNAL` with no
  `--config-template` now takes the save as data only. It continues on the
  Atlas this Python imports (or this checkout's, or `--package-root`) and
  on this Python, wherever the save is, also where it was written. Nothing
  the save carries or names is run: not its package, its Python, its
  delivery materialiser, its layout tool or its CHECK3 reader. The run is
  branded not scientifically permissible (`data-only-import`), with the
  delivery and layout checks recorded as not checked.
- An owner restarting an unmoved, unchanged save with the package and
  Python it names now passes `--trust-owner-runtime`. That keeps the
  earlier behaviour. It refuses when the save has moved, when it is run by
  another Python, or when the package, version or interpreter has changed
  since the save was written; the message says to rerun without it.
- An unfinished save made by an earlier version continues from its first
  unfinished step on the updated build. Completed steps are kept as they
  are and the change is recorded (`cross_version_upgrade`). Completed-work
  leftovers are discarded unless `--keeps-json` names them.
- A save updated more than once in the same folder (a second and a third
  checkout or Python, or back on the first) keeps its completed steps: the
  journal records each installation the folder held (`written_before`).
- The configuration beside the journal is read once and must be the one
  the journal was written with (its `config_sha256`); another is refused.
  A journal from before that field existed is taken with the
  configuration beside it, unbound, as before.
- A save that carried its own package (workspace = the save) continues on
  a checkout or a packaged install elsewhere. `relocate_profile` in
  `atlas_shared.execution.save_points` moves such a profile onto the
  recipient's package; its query folder and historical inputs stay named
  in the save. `atlas-shared` stays 0.1.47, so its version number does not
  tell whether an installed copy has this change.
- New `--successor-grid PATH` names the issue record's pinned grid on this
  machine, beside `--issue-record`. A missing grid is refused at staging.
  The chain checks the grid against its pin before an interval producer.
- Limit, kept on purpose. A finished save is extended (`--extend-to`) as
  data only on the package tree it was written with, in a packaged install
  that holds the resource admission modules. On a changed package, or on a
  checkout, it is refused unless a reviewed package change is supplied.
  Redoing an adopted interval on the updated build (`--earliest-affected-step`)
  is not refused.
- Limits of layout. The recipient's `atlas_tectonics` must be a checkout's
  `tectonics/src` or a folder of its own named by one `.pth` file; one in
  the interpreter's shared `site-packages` is refused. The recipient's
  Python must be able to import `atlas_shared` from inside its own tree or
  the package folder. An old profile still names its modules by file path
  and a fixed set of keys (`run_fresh_interval.py`), so a later move of
  those source files will refuse old saves at the first step.
- Not shown. No real older save was continued through a step. On a
  stripped copy of a real finished save the driver's start checks and the
  next producer's dry run passed with nothing launched; a step was run
  only on stand-in steps in the tests.

## 0.1.0.dev426 - 2026-12-19

### A saved world's structure and motion made by an earlier version continue on this one

- Changed behaviour. `generate_motion` refused to fit initial motion to
  a saved structure made by another build, and `save_project` refused
  to save a world whose structure or motion another build made
  (`SOURCE_MISMATCH`). Both now accept them. A new motion over an
  earlier structure carries this build's binding and execution
  identity and the structure's own `structure_id`; a world saved again
  keeps its structure and motion exactly as they were. Nothing is
  rebound and no earlier code is run.
- What is checked instead. At these three places the saved binding
  must be the two-digest record (`STRUCTURE_REFUSED`, `MOTION_REFUSED`
  otherwise), and every existing agreement check between plan, layout,
  structure and motion is unchanged. A structure record with no
  binding at all is now a controlled refusal everywhere; it was a raw
  `KeyError`.
- Still refused, `SOURCE_MISMATCH`: adapter code that changed while it
  was loaded. Each of the three places reads the loaded code once on
  entry, and `generate_motion` again before it returns. A save is not
  watched while it writes.
- Unchanged: opening a saved world, bundles, evolution jobs and the
  assessors, which accepted earlier bindings already and accept
  exactly what they did. No record gains a field; a world made and
  saved by one build is byte-for-byte what it was.
- Limits. Direct Python calls only: the desktop session has no command
  that fits motion to an opened structure. Saving a world that has
  motion needs its full layout report, as before; opening such a
  world returns only the report's receipt, so saving an opened one
  again needs the report from elsewhere (a save of the same world
  made before its motion carries it). Which build made a part is
  read from that part's own binding. A world saved again with the same
  parts and title has the same `project_id`; another title, or an
  inline report saved again as a receipt, gives another one. Results
  of a new motion are this version's.
- `docs/SHARED_ENGINEERING.md` records the rule, and corrects one
  line of the `0.1.0.dev425` fixture row (`ledger_plan` uses
  `merged_face` only).
- No package source or shared package changes, and no new tests:
  existing tests were extended in place.

## 0.1.0.dev425 - 2026-12-19

### Check inventory, shared test fixtures and test hygiene

Test and inventory upkeep. No package source, shared package or tool
changed; no test was added or removed and no result figure changes.

- `RD-11`, `tools/verification-checks.json`. Fourteen rows gave a bare
  dotted test name as their entry point. Each now gives the command to
  run, `python -B -m unittest <target> -v`, from the repository root:
  the four selected heat controls, the four spatial reader and proposal
  rows, the three heat-pair restart rows and the three restart receipt
  rows. The two rows still marked `UNDETERMINED`,
  `atlas.snapshot.column.owned-prefix-revalidation` and
  `atlas.snapshot.history.fresh-producer-validation`, are classified
  `DEBUG_ONLY`, each with its own reason: both removed calls rechecked
  a result its producer had just issued. Their recorded states, links
  and every other row are unchanged.
- `IT-07`, integration fixtures outside W12. Test modules imported
  helpers from one another. `merged_face` and `remesh` now live in
  `tectonics/tests/fixtures/i05_fixtures.py`, whose `ledger_plan` no
  longer imports a test module; the transport, heat, properties and
  ledger tests use them from there. A new
  `tectonics/tests/fixtures/differential_fixtures.py` holds `ident`,
  `qenc`, `octant` and `end_octant`, used by the pose-rounding,
  END-mesh, endpoint-carry, mesh-save and selective-bounds tests. It
  holds no tests. `docs/SHARED_ENGINEERING.md` lists both.
- `IT-11`, test hygiene outside W12. The seven remaining unused local
  names (`F841`) are removed, with ten unused imports (`F401`) in the
  same modules and those freed by the fixture move. Twenty-one `zip`
  calls over equal-length inputs now pass `strict=True`, and two
  neighbour pairings use `itertools.pairwise`: 23 `B905` findings in
  all, across 15 integration test modules.
- Deferred: `TT-04` part 2 waits for a check against a live Julia
  runtime and is not in this version.
- Note. The version is part of `ExecutionContext.identity`, so that
  identity changes with this version although no source file did.

## 0.1.0.dev424 - 2026-12-19

### I02 column projects made by an earlier version continue on this one

- Changed behaviour. `tools/run/i02_column_workflow.py` refused to
  `load` or `advance` a project made under another source or runtime
  identity (`SOURCE_MISMATCH`). It now loads it and continues it from
  its committed head with the build now loaded. Completed steps, the
  saved folder and the creating identities in the project record and
  ledger are unchanged; nothing is rebound and no earlier code is run.
- What is recorded. The project record gains `continuations`, one
  `{from_step, source_id, runtime_id}` entry for each later build, by
  the step its own commits begin at. It is added only after that build
  has kept a step, is carried through `save` and `load`, and is absent
  from a project no other build has continued, whose files are
  unchanged. `status` answers carry `continuations` (empty when none).
  `capabilities.advance` no longer depends on the identity;
  `identity_matches_current` still reports it.
- Visible while a run by another build is active or stopped: its
  status holds `run.pending_identity`. After a stopped run the entry is
  added by the next `advance` or `save`, so `save` may first complete
  the project's own record, and until then `status` shows the history
  one build short while the steps exist.
- New error code `PROJECT_UNWRITTEN`: the steps are committed but the
  project record could not be updated; the next `advance` or `save`
  completes it.
- Still refused, `INVALID_STATE`: a project record whose identities
  are not those of its ledger root, a malformed history or one beyond
  the committed head, a malformed pending note. Digests in project and
  status records must now be strings; a 64-digit number is refused.
- Limits. The case must be the same (`case_id`). State labels in the
  ledger are the creating build's; `continuations` is the account of
  later builds. A run is credited by its own commits; after a hard
  stop, by the head having moved, so steps from a writer outside the
  worker lock are not attributed reliably. Results after the change
  are this version's; agreement with the earlier version holds only
  while the column physics is unchanged. A W12 run or managed W12 job
  saved by an earlier version still refuses.
- `docs/SHARED_ENGINEERING.md` lists `_open_ledger` and the helpers.
- No package source or shared package changes, and no new tests: one
  existing test was renamed and rewritten in place.

## 0.1.0.dev423 - 2026-12-19

### New-world work saved by an earlier version continues on this one

- Changed behaviour. A new-world job, bundle, saved world or plan made
  by an earlier version was readable but could not be continued:
  `resume` and `read_output` answered `SOURCE_MISMATCH`. From this
  version the loaded build continues it. `resume` starts at the first
  output not yet committed; the request, the initial state and every
  committed output stay byte-for-byte as saved. Nothing is rebound and
  no earlier code is run.
- What is recorded. An output written by a build other than the one
  the request names carries that build as `continued_sources`. When
  another build does the first preparation, `prefix.json` names it as
  `prepared_sources` and the initial state carries its binding. Status,
  result and bundle answers carry `continued_sources` when the job's
  latest writer is not the request's build; a bundle with jobs reports
  the reading build once as `current_sources`.
  `continuation_compatible` is now always `true` and
  `continuation_refusal` always null; both fields stay for existing
  readers. A source record is limited to 16 KiB.
- What still refuses. Code that changes on disk during a call
  (`SOURCE_MISMATCH`), a changed input, a damaged or altered record, an
  unsupported schema, and a plan whose request the loaded contract
  resolves differently (`INVALID_PLAN`; a plan edited in place now
  answers this instead of `SOURCE_MISMATCH`). A job not yet prepared
  whose schedule is close to the prefix limit can answer `OUTPUT_LIMIT`
  when another build prepares it, because of the extra record.
- Recovery. An output that one build published and did not commit is
  adopted by the next when its content matches, and is credited to the
  build that wrote the bytes; it is never overwritten. For a status
  left by a stopped worker, only the latest writer is read from the
  committed files at once; its counters are the worker's last and may
  lag until the job is resumed. The initial state must carry the
  binding of the build the records say prepared it, on resume, on
  reading and in a bundle.
- Limits. Outputs added by this version are this version's results; no
  equality of figures with the version that started the job is claimed.
  Generating motion from a structure saved by an earlier version, and
  saving again a world whose structure and motion an earlier version
  made, still answer `SOURCE_MISMATCH`.
  The change covers the new-world route only. A W12 run, a managed W12
  job and an I02 project saved by an earlier version still refuse.
- `validate_hex_map`, `validate_evolution_binding` and
  `validate_saved_sources` replace the separate binding checks in the
  five new-world tools; `docs/SHARED_ENGINEERING.md` lists them.
- No package source or shared package changes, and no new tests:
  existing tests were changed in place.

## 0.1.0.dev422 - 2026-12-19

### W12 reader and viewer accept the runs the runner makes

- Fault repaired. `tools/report/read_tectonics.py` and
  `tools/report/view_tectonics.py` refused every W12 run made by the
  public runner, `INVALID_RESULT` and `VERIFICATION_FAILED`. The
  assembly gives a plan and a product an identity that leaves out the
  fields naming code; the reader recomputed the plan identity, and the
  viewer the product and plan identities, over the whole record, so
  they never matched. The tests that read a real run are skipped
  unless `ATLAS_UI_TEST_RUN` names one, and the viewer's synthetic
  fixture sealed itself by the viewer's own rule, so nothing failed.
- Both tools now use one helper, `read_tectonics._content_hash`, which
  hashes a record as the assembly does. The viewer's separate check
  that a product's runtime is the current one is unchanged, as are the
  checkpoint, catalogue and view identifiers. The fixture in
  `test_view_tectonics.py` now seals its plan and products as the
  assembly does and carries the runtime field in its definition.
- Limits, unchanged. The repair is for a run read by the version that
  made it. A run saved by an earlier version is still refused: the
  reader and the viewer both answer `VERIFICATION_FAILED`, and a run
  whose runner source differs answers `SOURCE_MISMATCH` first. Because
  `read_tectonics.py` is a bound source and the version is part of the
  execution identity, a managed W12 job, an I02 project and a
  new-world job saved by an earlier version also still refuse to
  continue. Continuing earlier saves on a newer version is separate
  work and is not part of this version. Nothing saved is rewritten.
- `docs/SHARED_ENGINEERING.md` lists the helper in the W12 row.
- No package source or shared package changes, and no new tests.

## 0.1.0.dev421 - 2026-12-19

### New-world jobs and bundles decode each saved output once during validation; run-queue writer and kernel32 tidied

- Compatibility first. `tools/run/new_world_job.py` is one of the
  sources a new-world job binds, and the version is part of the
  execution identity, so a job saved by an earlier version answers
  `SOURCE_MISMATCH` on `resume` and `read_output`. A bundle that holds
  such a job is still saved, inspected, loaded and read; the job is
  reported as not continuable. Whether a saved project's configuration
  is compatible depends on its plan alone and does not change. The
  refusal is a current limitation, kept as it was: continuing a job
  saved by an earlier version is separate work and is not part of this
  version.
- `new_world_job._prefix` hands each output to its caller as it
  verifies it, so validation decodes each saved output once.
  `read_output` decoded the chosen output a second time. In
  `new_world_bundle.py`, saving, inspecting and loading a bundle
  decoded each output of each job twice, and `read_bundle_output`
  decoded the chosen output a third time. Saving and loading still
  copy the files and read the archive as before. Results, refusal
  codes and the order of refusals are unchanged. A world mismatch
  takes precedence over a failed scientific result check after the
  output envelopes pass. While later outputs are decoded, the chosen
  result and the current record are held, not the whole prefix; that
  bounds how many records are held, not the memory one record uses.
- `tools/runs/runq.py`: on Windows the queue retries
  `PermissionError` from `os.replace` up to four times at 10 ms
  intervals. Other replacement failures propagate immediately, and
  the old file is kept. A CI attempt's `reconciled.json` is
  written by the same writer, with the same bytes as before. The
  queue mutex is not changed. The ancestry check uses the module's one
  kernel32 binding.
- `tools/runs/iv1_chain.py` makes its typed kernel32 binding once per
  process instead of at every process look-up.
- Five lint items: three pairings that now reject unequal lengths or
  use `itertools.pairwise`, one more in the bundle's command line, and
  an unused import in `test_new_world_job.py`. The reconcile fixture
  in `tests/test_runq.py` now loads the shared writer that
  `ci_reconcile` calls.
- `docs/SHARED_ENGINEERING.md` lists the output visitor and the
  writer, and two line anchors into `iv1_chain.py` are moved.
- No package source or shared package changes, and no new tests. No
  timing is claimed.

## 0.1.0.dev420 - 2026-12-19

### W12 and workflow tools: shared runner and reader set-up, less repeated checking and copying

- Compatibility first. `tools/run/run_tectonics.py` changed, and its
  hash is saved in the `case.json` of every W12 run. A run saved by an
  earlier version is therefore refused: the command line and the
  managed worker stop on resume, and the reader and the viewer answer
  `SOURCE_MISMATCH`. The W12 graph cache namespace also changes,
  because `w12_store.py` is one of its bound sources, and a managed
  W12 job or an I02 project saved earlier refuses to continue.
- The command-line runner and the managed worker now build the case
  record, source binding, native imports, store limits and report
  header from one set of helpers in `run_tectonics.py`. Each keeps its
  own rules for reading a saved case and writing a report. Importing
  the runner no longer changes the import path or the bytecode
  setting; the command line still sets both when it runs.
- The reader and the viewer share the checks on a numbered report and
  the temporary read-only store, in `read_tectonics.py`. The viewer's
  three refusal messages for a bad report name, changed sources and an
  unmatched report now read as the reader's do; the codes are the
  same. A report whose status is a list or an object is now refused
  by the viewer as `INVALID_REPORT`, where it used to be
  `VERIFICATION_FAILED`.
- `w12_store.py` checks each cache entry with one file-status call
  while it holds the store lock, where it re-checked every parent
  folder per entry. It compares and authenticates a saved record in
  place instead of building two further copies of it, and builds a new
  record once instead of twice. Refusals and their messages are
  unchanged, and each version reads the other's records.
- The managed worker verifies a native output once before publishing
  it, where it verified twice in a row; a restored final output is
  verified once.
- `w10_ocean.py` validates its 50-row table once per challenge. The
  I02 workflow reuses the project record `advance` has just checked
  when it builds its answer; it still recomputes the source and
  runtime identity for that answer. `new_world_session.py` writes the
  encoding it has already made for the size check. Four pairings in
  `w10_ocean.py` and `i02_column_workflow.py` reject unequal lengths
  or use `itertools.pairwise`.
- `docs/SHARED_ENGINEERING.md` lists the shared runner and reader
  helpers.
- No package source or shared package changes, and no new tests. No
  timing is claimed. The version is part of the execution identity,
  which therefore differs from 0.1.0.dev419; a new-world job saved by
  an earlier version can refuse to resume.

## 0.1.0.dev419 - 2026-12-19

### Tests: two changes intended to fix intermittent Quick Tests failures

- `test_heat_low_beside.py` counted leftover worker processes by
  listing the test's children and then reading each one's command
  line. A child that exited between the two steps raised an error. A
  child that has gone is now skipped. One that is still running but
  cannot be read still raises.
- `test_heat_worker_inner_loop.py` compares the reserved-bits peak of
  a fast and a slow basis. The basis reserves by the allocated size of
  each exact rational it is handed, and a rational can reuse a larger
  freed allocation, so equal values could reserve different amounts.
  The two bases now start from the same peak, and the multiply
  comparison hands both the same factor object.
- The second failure was not reproduced locally: 270 runs of the
  unchanged tests with freed wide rationals of varied number and size,
  and 144 with them freed just before the multiply comparison, all
  passed. This change is therefore intended to fix it, not shown to.
  The reservation rule itself is package source and is unchanged.
- No package source, shared package or tool changes, and no new tests.
  The version is part of the execution identity, which therefore
  differs from 0.1.0.dev418; a new-world job saved by an earlier
  version can refuse to resume. Nothing is claimed for saved motions,
  managed tectonics jobs or the W12 cache.

## 0.1.0.dev418 - 2026-12-19

### Tests: the sheared heat grid, the compact heat fixture and the small new-world plans and worlds become shared fixtures

- The sheared grid and the compact heat fixture built on it move from
  two test modules into `tests/fixtures/heat_fixtures.py` as
  `sheared_grid` and `heat_fixture`. Six heat test files import them
  from there. The grids, capacities, walls and geometry identity they
  produce are unchanged.
- The small new-world plan, written three times with seeds 0, 41 and
  42, and the arc-control sphere, point and world helpers move into
  `tests/fixtures/new_world_fixtures.py`. Seven new-world test files
  import them from there. The resolved plans, the atlas identity and
  the structure state identity are unchanged. The world helper loads
  the planet octants and the precursor fixtures only when it is
  called, so a test that needs only a plan no longer loads them.
- Test modules no longer import these helpers from one another, apart
  from the scoring helpers that stay in `test_heat_accuracy.py`.
- Four pairings now reject unequal lengths. The motion test uses
  `itertools.pairwise` to compare adjacent spans without copying a
  slice. Imports left unused by the moves are removed, with three
  that were unused before.
- `docs/SHARED_ENGINEERING.md` lists both fixtures, and its link to the
  cosine convergence study points at the current line.
- No package source, shared package or tool changes, and no new tests.
  The version is part of the execution identity, which therefore
  differs from 0.1.0.dev417; a new-world job saved by an earlier
  version can refuse to resume. Nothing is claimed for saved motions,
  managed tectonics jobs or the W12 cache.

## 0.1.0.dev417 - 2026-12-19

### One shared record hash in the drained-column workflow, an example store that appears only when complete, less repeated work in the convection audit

- `drained_column_workflow.py` hashes the W03 state record with the
  shared `resources.json_sha256`. Its local helper wrote the same
  canonical bytes, so `state_id` values are unchanged.
- `tools/run/prepare_precursor_example.py --save-store` now writes the
  store in a sibling folder and gives it the destination name only once
  it is complete. A save that fails leaves nothing at the destination,
  where before it left an empty or partial file that blocked every
  retry. An existing destination is refused as before, and the name is
  given only if nothing holds it, on Windows and POSIX. A linked
  destination, ancestor or sidecar is refused before anything is
  written. The parent folder is not synced. A run that is killed
  mid-save can leave a `.precursor-store-*` folder beside the
  destination.
- `tools/report/analyse_convection_r4_4.py` imports four checks once
  per run read, where it imported them for every step or stage, and
  builds the nonlinear policy once where it built it for every stage.
  The audit's results are unchanged. No timing is claimed.
- `tools/report/view_tectonics.py` loses an unused import. The viewer
  hashes its own source into the `view_id` of a section and into
  `provenance.adapters`, so both differ from 0.1.0.dev416.
- `docs/SHARED_ENGINEERING.md` now lists `byte_frames.publish` beside
  the durable move and replace helpers.
- No shared package changes and no new tests. The version is part of
  the execution identity, which therefore differs from 0.1.0.dev416; a
  new-world job saved by an earlier version can refuse to resume.
  Nothing is claimed for saved motions, managed tectonics jobs or the
  W12 cache.

## 0.1.0.dev416 - 2026-12-19

### Documentation

- Explain how Atlas bounds component volumes and reuses proof that a region is empty at an interval boundary.
- Describe how the heat predictor can overlap assembly and how the solver manages storage.
- Explain how workers return unfinished wall requests and how interrupted job submissions recover.

## 0.1.0.dev415 - 2026-12-19

### Tests and fixtures: one shared interrupting store, dead path lines removed, fixture pairings made strict

- The four copies of the test store that interrupts a publication, in
  the W05 to W08 workflow tests, are now one fixture,
  `tests/fixtures/workflow_store.py`. It interrupts before the commit
  or, for W08, after it. The message text of the injected cancellation
  is now the same in all four; no test reads it.
- Twelve integration test files no longer add their own folder to the
  import path. Nothing imported a test module from that folder by its
  bare name. Six imports left unused by this are removed.
- Twenty-four pairings in nine test fixtures now stop with an error if
  their two sides differ in length, where they used to drop the excess
  silently. Five unused imports in four fixtures are removed.
- `test_geometry_speed_equality.py` loses one unused import, five
  imports that repeated a module-level one, and a local copy of the
  module's vector helper.
- The profile sampler switch test no longer waits half a second in each
  of its five child processes. The two that start the sampler wait only
  until its folder appears, for at most half a second; the three that
  do not start it do not wait.
- No package source, shared package or tool changes, and no new tests.
  The version is part of the execution identity, which therefore
  differs from 0.1.0.dev414; a new-world job saved by an earlier
  version can refuse to resume. Nothing is claimed for saved motions,
  managed tectonics jobs or the W12 cache.

## 0.1.0.dev414 - 2026-12-19

### Tools and desktop: the checkout's own shared package, a slow-test registry check for any nesting, fewer repeated reads

- `tools/e4_collar_finite_adoption.py tectonics/src` now uses the
  `atlas-shared` of the same checkout. Before, an interpreter with an
  installed `atlas-shared` used that copy instead. A package parent
  that is not a checkout's `tectonics/src` is handled as before.
- `tectonics/verify.py` finds the module of a slow-test registry entry
  at any package depth, so a stale entry under a nested test package,
  directly under `tests`, or naming only a module is refused. Entries
  of the present shape behave as before.
- One read where there were two: the desktop storage-folder check, the
  desktop saved-port file, and the staged-candidate index listing in
  `check_before_commit.py`. When checking a chain against a combined
  patch, the paths step parses the combined patch once instead of twice.
- Three pairings of Git or compiler output in `check_before_commit.py`
  and `test_impact.py` now stop with an error if their two sides differ
  in length, where they used to drop the excess silently. Three unused
  imports and one unused variable are removed.
- No package source changes. The version is part of the execution
  identity, which therefore differs from 0.1.0.dev413; a new-world job
  saved by an earlier version can refuse to resume. Nothing is claimed
  for saved motions, managed tectonics jobs or the W12 cache.
- No timing is claimed.

## 0.1.0.dev413 - 2026-12-19

### Coupling and geometry: one exact 2D hull, one record-hash helper, one rotation-matrix builder

- The exterior mesh ring builder and the pressure-coupling wall polygon
  build their convex hull with one function, `volume_overlap._hull2`,
  on the existing hull-half helper. Both pass exact numbers only.
- Six modules (`volume`, `volume_bounds`, `volume_overlap`,
  `wall_measures`, `exterior_mesh`, `basal`) hash or encode their
  records through `resources.json_sha256` and a new
  `resources._permissive_json`, which writes the same bytes as before,
  non-finite floats included. No identity changes for any record and no
  record is newly refused. `basal`, `volume`, `volume_bounds` and
  `volume_overlap` no longer import `hashlib` or `json`, which would
  otherwise have become unused.
- `kinematics.Rotation` and the function that restores a saved rotation
  build the matrix with one `_rotation_matrix`. A restored rotation is
  still not renormalised.
- Nine package source files change, so the package source identity
  changes. Separately, the version change alters the execution identity
  used for reuse. Results from an earlier version are not reused.
- No timing is claimed.

## 0.1.0.dev412 - 2026-12-19

### Tools: one staging routine for visual reports, fewer cache encodes, two status and deadline repairs

- A repeated submission that finds its job already published, while
  holding the jobs lock itself, no longer mistakes its own lock for a
  live submitter. A job whose submitter was killed before any worker
  started is reported `interrupted` (resumable) where it was reported
  `preparing`. This is in both `tectonics_job.run` and
  `new_world_job.submit`; a status poll during a real submission still
  sees `preparing`. The request file is read once on that path.
- Initial-motion generation passes its wall-time limit into the arc
  and plate-kinematics steps, which already polled for cancellation,
  so a limit that expires inside them ends the call with `TIME_LIMIT`
  where it ran on to the next step. A caller's cancellation still
  wins over an expired limit. The limit remains cooperative: the
  reconciliation solve is not interruptible.
- The MAGEMin wrapper sends real numbers as builtin floats. NumPy 2
  scalars were printed as `np.float64(...)`, which the worker cannot
  parse. Integers now go on the wire as floats of the same value, and
  an integer beyond the float range is refused with `ValueError`
  before sending. The worker is still closed on any refusal.
- The W12 cache store encodes a value once per read and once per
  write, where a read encoded it three times and an unchanged write
  seven. Saved bytes, checks and their order are unchanged.
  `Store._read` is replaced by `Store._read_entry`.
- The five visual report scripts share one staging routine in
  `tools/report/_visual_staging.py`. Four of them now write their
  manifest as UTF-8 explicitly; all five still refuse non-finite
  values. `visual_variable_stokes_r4_3.py` reads its case file as
  UTF-8. Messages, output fields and exit codes are unchanged.
- Two unused names are removed (`tectonics_job` `sys`,
  `new_world_motion` `exc`).
- No package source changes and no timing is claimed.
- `new_world_job.py`, `tectonics_job.py` and `new_world_motion.py`
  changed, so jobs and motions saved before this version refuse to
  resume or re-check with `SOURCE_MISMATCH`. `w12_store.py` changed,
  so the W12 cache namespace changes and earlier cache entries are
  not reused. The version change alters the package identity that
  execution records carry.

## 0.1.0.dev411 - 2026-12-19

### Second copies removed; an empty list no longer crashes shape inspection

- The compiled heat enclosure uses the compiled dot kernel's
  `_store_i32` and `_product` in place of its own identical copies, so
  those are compiled once. `compiled_dot` itself is unchanged.
- The filtered cap hull in the exact GMP clip is built by the ordinary
  face-hull routine with a filter hook, in place of a second copy of
  that routine. The filter counters move as before.
- The pullback of a Q2 polynomial to the unit square and its Bernstein
  range exist once, in `native_projection`; `masked_native` uses them.
  The degree-32 rotating-ray series and its quotient jets exist once in
  `rigid_intersection`, shared by its two callers. There the interval
  endpoint of the time bounds is formed once per series and each tail
  bound once per coefficient, where both were formed repeatedly.
- `input_shape` returns `(0,)` for an empty list or tuple, as it
  already did for an empty array, where it raised `IndexError`. What
  a caller then does with an empty input is its own: `Rotation.apply`
  and `rigid_velocity` go on to refuse it with `TectonicsError`;
  `frozen([])` returns an empty array; the endpoint guess reader
  treats `[]` as "no guess"; and the fixed body-force and heat-source
  inputs of the differential coupling pass it to the array conversion
  as they already passed an empty array. Other callers were not
  examined one by one. dev90 removed a refusal at this line; that
  refusal is not restored.
- Three helpers in `_identity` that nothing called are removed.
- Results are unchanged. No timing is claimed.
- The version change alters the package identity that execution
  records and source inventories carry. A world job saved under an
  earlier version refuses to resume under this one; it has no
  migration option.

## 0.1.0.dev410 - 2026-12-19

### Tool reliability: run lock cleanup on set-up failure, flushed queue files

- The R4.4 convection runner releases its `RUNNING.lock` and restores
  the signal handlers when set-up fails after the lock is taken (for
  example a refused budget). Such a failure is now recorded as
  `FAILED_BEFORE_ACCEPTED_SAVE` in an invocation file and returns 1,
  where it raised and left a lock that blocked every later run. A lock
  held by another process is still never touched.
- When a run is cancelled or fails, the runner records the message as
  `first_error` before it saves, so a save that then fails does not
  replace it. This preserves the message only: it is present (often
  empty) on a clean cancel too, and `FAILED_BEFORE_ACCEPTED_SAVE` by
  itself does not show that no checkpoint exists.
- The run queue writes its queue and peak files through one helper that
  flushes and syncs a temporary file of its own before replacing the
  target. Stale-lock reclaim in the queue mutex and retries on a
  refused replace are not changed here and remain open.
- The convection visual export removes the output folder it created
  when the export fails part-way (best effort; not an atomic publish).
  The precursor example still leaves its store behind on failure; that
  remains open.
- `interval_result` imported as a package module uses the package's
  `read_tectonics`, where it loaded a second copy under a bare name.
  Running it as a script is unchanged.
- `verify.py` keeps one list of options and one test-flattening helper,
  and drops a dependency check that could not be reached. Selections
  and results are unchanged. Slow-test lookup for nested test packages
  is not changed and remains open.
- No change under `tectonics/src`. The version change alone alters the
  package identity that saved jobs record, so a job saved under an
  earlier version can refuse to resume, as with every release.

## 0.1.0.dev409 - 2026-12-19

### Repeated work and dead statements removed; six leases use the shared helper

- A pressure-wall worker joins its distinct input chunks once and
  reuses those bytes for the decoding bound and for every ledger it
  opens, where it joined them again on each open. An unread running
  size is gone, and the worker's description no longer mentions a
  digest check that was removed in dev90.
- The dual-measure audit opens the transport record twice per audit,
  not three times: its capacity estimate uses the record its caller
  already opened.
- Statements whose results nothing read are removed from the Zstandard
  backend (two pass-through attribute methods, a flag, a discarded
  sum), the dual-geometry record builder and the patch-contact
  builder. Two of them also refused malformed input as a side effect:
  parsing each row's end-volume bounds, and looking up each face's
  plate and ring vertices in the layout. Both read records the program
  issues itself, which remain trusted as before.
- Six places that retained a result under a budget lease now call the
  shared `_retain_result` helper in place of their own copy of its
  three statements. The helper also releases the lease if registering
  the finalizer fails; no such failure has been observed.
- Results are unchanged. No timing is claimed.

## 0.1.0.dev408 - 2026-12-19

### Compiled clip follows the exact-arithmetic setting; two small repairs

- The compiled wall clip takes gmpy2 from the selected exact backend
  and refuses to import under `ATLAS_EXACT_ARITHMETIC=python`. The
  interval producer already left it out in that case; a direct import
  no longer loads gmpy2 against the setting.
- The compiled clip declines `Fraction` operands that together exceed
  the GMP route's ceiling of 2**27 bits, and the Python statements keep
  the call, as for any other call outside what the kernel was proved
  on. Calls on gmpy2 rationals are unchanged: on the wall-measure
  route, which takes a lease before every clip, that lease already
  enforces the ceiling; a direct call to the kernel without a lease is
  not checked. Results within the ceiling are unchanged.
- A spatial transport step given no stocks no longer fails while
  releasing its working tables early.
- `atlas_tectonics` exports `PreconditionerReusePolicy` and
  `AdaptiveInnerPolicy` in `__all__`; they were importable but not
  listed. The package docstring drops an authorship line and the
  worldbuilding label.

## 0.1.0.dev407 - 2026-12-19

### Tools, desktop build and documents; no package source change

- Nothing under `tectonics/src` or `shared/src` changes, and
  `tectonics/tools/run/new_world_job.py` is byte-identical. The version
  number itself is part of the execution identity and of the desktop
  payload, so those change with this release as with any other.
- Desktop build: `--output` given with `..` in it could pass the check
  that the output does not overlap a copied source tree, because the
  path was compared uncollapsed. `desktop/build.py` now uses the path
  check and file hash of `desktop/prepare_python.py` instead of its own
  copies; the path is collapsed before the comparison, and a link or
  junction at any ancestor is refused whether it is named before or
  after a `..`. The refusal message for a linked build path is now
  `Linked input/output is unsupported: NAME`.
- A freshly downloaded Electron archive is hashed once, not twice.
- `runq small` rewrites the queue file while it waits only when a
  ticket's runner was found dead, as `runq status` already did.
- Opening a bundle parses each staged job prefix once. Inspection still
  parses every staged output twice. Requesting a result parses only the
  selected output a third time.
- The checks in `check_i01_gibbs_provider.py`, `check_w07_workflow.py`
  and `check_w08_shortening.py` no longer use `assert`, which Python
  drops under `-O`. No supported command runs them that way.
- Documents and three tool headers no longer carry the worldbuilding
  label `WORKING NON-CANON`; frozen method documents and saved formats
  keep it. Two `.gitattributes` rules for paths with no tracked file
  are removed. `docs/SHARED_ENGINEERING.md` lists `effort_paths`,
  `_replay_fsum` and the shared desktop path check, and one link in
  `docs/DIAGNOSTIC_RESTART.md` now points at its function.

## 0.1.0.dev406 - 2026-12-19

### Repeated work removed; one worker-stop routine

- Results are unchanged. Four places stop doing work whose result was
  never read or was computed again:
  - the mechanical heat source rows no longer keep a per-cell subtotal
    nobody reads;
  - a wall leaf projects its two shell cuts once instead of once per
    cone, side and flow direction, when the projection helpers are the
    package's own; a wrapped helper still sees every original call;
  - the exterior state reads each cell's volume once for its projection
    interval, and finds the wall rows that receive from a face through
    one index built per advance instead of scanning every row per face;
  - the spatial owner no longer fills two sets it never reads.
  No timing is measured for any of these.
- An interface worker session now attempts to stop every child before
  it reports a stop that could not be confirmed, as the batch session
  already did; both use one routine. Before, the first failure left the
  later children unsignalled.
- The direct heat step's meter test expected seven charges; since
  dev400 the step makes twelve (each resident sparse store is charged
  when committed and when filled, and the assembled blocks, local factor
  blocks and pair correction are charged). The test and its inventory
  entry now state the twelve.

## 0.1.0.dev405 - 2026-12-19

### Heat: the low-order predictor beside the high-order assembly

- The direct heat step's low-order predictor reads nothing the
  high-order operator produces. One child process now computes it while
  the caller assembles that operator, and is ended before the caller
  prepares and solves. It applies to a metered call with more than one
  heat worker set, on a mesh of at least 2,048 cells or 8,192 faces,
  when the ledger and free memory hold the child beside the assembly and
  no assembly observer is bound. Otherwise the caller computes the
  predictor as before and the step records why; that is not an error,
  strict heat workers or not. The two size cutoffs are provisional: no
  crossover is measured.
- Results are equal. On an indexed cube mesh of 9,261 cells and 29,106
  faces, two runs each way gave the same result digest, and the step
  took 37.72 and 37.14 s beside against 40.23 and 40.43 s before (7.19%
  less in total). These figures and the peaks below were measured on
  the first build of the file transfer, before its frames, check
  cadence and memory estimate were revised; they are not re-measured.
  The predictor (6.9 s) left the caller's path, but the assembly took
  16.0 to 16.4 s beside the child against 11.8 to 11.9 s alone. The cause of
  that 4.4 s is not established: contention between the two processes,
  the caller's looks at the child and the meter's extra process
  readings all remain possible. The largest sampled figure for caller
  and child together rose from 945 MB to 1,015 MB and the largest
  reserved figure from 1,214 MB to 1,471 MB. A child costs 1.3 s to start, which is why
  smaller meshes are left alone; at 4,096 cells and 13,056 faces the
  step took 16.36 and 16.40 s beside against 16.75 and 17.13 s before.
- Nothing is measured on an Interval 2 mesh. Its cells have about 46
  faces each and larger rationals than the cube's six; the saving there
  and the child's memory rise are unknown. The child's rise between two
  meter readings was 59 MB on the cube against the 128 MiB allowed, and
  a rise above that ends the call.
- A worker problem (the child does not start, is not set as the caller
  is, stops using processor time, leaves with an error, or one of the
  two files cannot be written or read) is recorded and the caller
  computes the predictor itself, without repeating the high-order
  work; with `ATLAS_HEAT_WORKERS_STRICT=1` it is an error. A
  cancellation, a memory refusal in the caller or in the child, or a
  child that cannot be confirmed ended always ends the call.
- The step still records `workers` 1. A new `low_beside` record on the
  step's diagnostics and on the guard's `f13_paths` row says whether a
  child was admitted and used, why not, and its start, run and wait
  times. When the child is used, the `prepare-issued-metric-low` and
  `heat-low-predictor` stage rows time the reading of its result, not
  the computation.

## 0.1.0.dev404 - 2026-12-19

### Development tools and tests

- `tools/test_impact.py` now names test modules the way the test runner
  does. Since the tests moved into folders, it had treated every changed
  test file as outside the suite, and when a change called for a whole
  test module it asked the runner for a module called `tests`, which the
  runner ignored without saying so. The tests that ran the changed code
  were still selected; the widening to whole modules was lost.
- Removed `test_heat_hc_r1.py`, a copy of five tests that also live in
  `test_heat_speed_r1.py`, and three tests that no longer checked
  anything since the refusals they were written for were removed
  (0.1.0.dev90): they only repeated a call other tests already make, or
  tested Python's own `math.fsum`. Removed one unused patch from the
  end-carry test.
- Documentation: six line links in `docs/SHARED_ENGINEERING.md` pointed
  at blank or comment lines and now point at the code they name; one
  changelog link in the coupling guide pointed at a heading that does
  not exist.

No program source changed.

## 0.1.0.dev403 - 2026-12-19

### Tectonics

- A worker given a batch of fixed-wall measures now stops starting new
  ones once the batch has taken its planned seconds, and hands the rest
  back. The schedule sends them out again or leaves them to the main
  process. Interface batches already worked this way. Before, one
  under-estimated wall batch could run for about a minute on one worker
  while the main process waited for it and other workers stood idle.
  Results are unchanged: only which process measures a wall can differ.

## 0.1.0.dev402 - 2026-12-19

### Tectonics

- The end-of-interval carry works out each support's constraints once
  and reuses them for every cell of that support while the support is
  being measured, when saving and when taking a saved proof. What it
  keeps is charged to the budget and released with the support.
  Look-ahead lookups are as before. The support's constraint table is
  also measured once for the workspace reservation, which is the same
  size as before. Saved frames are unchanged.
- Frames that no reader accepts are no longer written: unmet measures
  and a zero lower bound with room above it. Their later misses are
  counted as `missing_frame` instead of `stale_or_unmet` or
  `zero_proof_required`; hits are unchanged.
- The carry's statistics record the seconds spent saving and looking up.

## 0.1.0.dev401 - 2026-12-19

### Tectonics

- The direct degree-two heat solver runs the two per-pair passes of its
  Krylov preconditioner as compiled loops over the stored block tables,
  on both the direct and the multilevel coarse route. A nonfinite
  output replays the earlier per-pair loops. The order of floating-point
  operations differs, so last digits can change; the solver's acceptance
  criteria are unchanged.
- The first interval's run record now carries the heat memory meter
  report, as later intervals' records already do.

## 0.1.0.dev400 - 2026-12-18

### Tectonics

- The direct degree-two heat solver allocates its stiffness block store
  once, at an upper bound, or writes it to a file. The store no longer
  grows in memory, which stopped a regional interval at the memory
  meter. Three later allocations in the same solver are declared to the
  meter before they are made. Results are unchanged.

## 0.1.0.dev399 - 2026-12-18

### Tectonics

- Four cone and re-expression routines compute the cross product of a
  determinant once and reuse it as the first adjugate row. Results are
  unchanged.

## 0.1.0.dev398 - 2026-12-18

### Tectonics

- A boundary that both sides of a paired moving interface share is cut
  once by the geometric leaf, not once for each side.

## 0.1.0.dev397 - 2026-12-18

### Tectonics

- A component volume query splits a cell's longest side, and first cuts
  each cell back to the part its outer polyhedron still occupies. Issued
  volume bounds can differ within their requested width.

## 0.1.0.dev396 - 2026-12-18

### Tectonics

- A cell certified exactly empty at the end of an interval is carried to
  the start of the next, as cells with a positive lower bound already are.

## 0.1.0.dev395 - 2026-12-18

### Tectonics

- Heat recovery adds each cell's unchanging neighbour and wall terms once
  and continues every pass from that exact partial sum. Results are
  unchanged.

## 0.1.0.dev394 - 2026-12-18

### Tectonics

- On a rigid wall rectangle where the flow goes one way only, skip the
  other direction's clips and integrals and the live direction's velocity
  clips. Results are unchanged.

## 0.1.0.dev393 - 2026-12-18

### Tectonics

- Hash a grid box's id and build its face rows once for the exterior walls
  an enclosure pass keeps, instead of once per wall.

## 0.1.0.dev392 - 2026-12-18

### Tectonics

- Give the mesh's component volume queries the support's layer and box it
  has already built, instead of rebuilding both on every query.

## 0.1.0.dev391 - 2026-12-18

### Tectonics

- Unpack a paired moving contact's support once when both sides share it,
  and carry the box planes into the interface leaves and Taylor attempt
  instead of rebuilding them.

## 0.1.0.dev390 - 2026-12-18

### Tectonics

- Return a parent-computed exterior wall to the enclosure as its id and
  row directly, without issuing a measure and decoding it again.

## 0.1.0.dev389 - 2026-12-18

### Tectonics

- Pose only the supports the current cells name when the indexed pressure
  route builds its regions, instead of every support supplied.

## 0.1.0.dev388 - 2026-12-18

### Tectonics

- Strip the work counts from an enclosure's measure receipts in place
  instead of copying and booking the whole receipt table a second time.

## 0.1.0.dev387 - 2026-12-18

### Tectonics

- Skip the exact volume sum when partitioning a physical support only
  needs to know that a clipped piece of a proper box is non-empty.

## 0.1.0.dev386 - 2026-12-18

### Tectonics

- Use the fixed-vector interval cross product for the relative velocity
  in the moving-interface leaf.

## 0.1.0.dev385 - 2026-12-18

### Tectonics

- Leave a measure's identifier to the process that adopts it when a
  worker returns only the measure's bytes.

## 0.1.0.dev384 - 2026-12-18

### Tectonics

- Reuse the area the face clip already computed when the exterior mesh
  pairs opposite faces, instead of summing the polygon a second time.

## 0.1.0.dev383 - 2026-12-18

### Tectonics

- Book differential ALE output rows through the pass's one growing
  reservation instead of one reservation object per row.

## 0.1.0.dev382 - 2026-12-18

### Tectonics

- Count the rolling interface lookahead without looking up components or
  building its jobs.

## 0.1.0.dev381 - 2026-12-18

### Tectonics

- Stop smoothing the multilevel heat coarse transfers once a coarse matrix
  has more entries than the level above it, and keep the unsmoothed transfer
  for all deeper levels. Hierarchies whose levels shrink are unchanged.

## 0.1.0.dev380 - 2026-12-18

### Tectonics

- Leave a component volume root out of the refinement queue when it already
  meets the stop rule.

## 0.1.0.dev379 - 2026-12-18

### Tectonics

- Form the scalar term of each heat recovery with exact float sums, keeping
  the array form as the fallback.

## 0.1.0.dev378 - 2026-12-18

### Tectonics

- Round each component volume leaf's bounds once and pass the rounded pair
  to the refinement loop.

## 0.1.0.dev377 - 2026-12-18

### Tectonics

- Reuse the previous cell’s coordinate frame when consecutive basal-reservoir
  cuts share the same origin and basis.

## 0.1.0.dev376 - 2026-12-18

### Tectonics

- Compute the normal velocity on a rotating wall with one cross product
  and reuse the existing normal when integrating moving faces.

## 0.1.0.dev375 - 2026-12-18

### Tectonics

- Keep witness grid coordinates sorted as new points arrive and use one
  growing memory reservation for the witness cache. Reuse exact polygon
  areas when checking basal reservoir boundaries.

## 0.1.0.dev374 - 2026-12-18

### Tectonics

- Reduce simultaneous memory reservations during heat operator preparation.
  Stage each spectral basis in its consumed Neumann block and reserve the
  exact packed size before copying. Release incidence sorting space before
  building pairs and scale the Schur diagonal in place.

## 0.1.0.dev373 - 2026-12-18

### Documentation

- Explain when fixed-wall queries can reuse a proof of zero flux or zero area.
- Describe multilevel heat correction and how the solver checks the fine-scale equations.
- Explain how flexible GMRES uses disk storage when memory is tight and why the earlier regional timing excludes this option.

## 0.1.0.dev372 - 2026-12-18

### Tectonics

- Allow heat flexible GMRES to spill the Arnoldi basis when the remaining
  budget cannot cover the resident solve. Share one strip with preconditioned
  vector replay. Chunked reductions can change rounding within solver
  tolerances. Forward diagnostics report each basis in `krylov_basis`.

### Shared 0.1.47

- Transfer contiguous numeric slices directly on owned scratch files.
  Keep mapped access for adopted files and strided transfers.

## 0.1.0.dev371 - 2026-12-18

### Tectonics

- Size heat solve workspace from prepared cell and wall tables. Release
  temporary pair storage before coarse assembly and retain the original
  coarse matrix only when inner iterations need it.
- Release spent heat loads and corrections earlier and start flexible
  GMRES directly from its input without copying the initial residual.

## 0.1.0.dev370 - 2026-12-18

### Tectonics

- Reserve memory for fixed-wall heat stencils from the walls, rings and
  fits actually present, admitted before each growth, in place of fixed
  charges per face and cell. The fitted stencils are unchanged.

## 0.1.0.dev369 - 2026-12-18

### Tectonics

- Allow flexible heat solves to store the preconditioned Krylov vectors
  in a temporary file when their dense storage exceeds the spill threshold.
  Replay them in bounded strips with cancellation and memory accounting.

## 0.1.0.dev368 - 2026-12-18

### Tectonics

- Keep assembled heat cells in one flat table bound to the stiffness
  store, and find the cells within two faces of a fixed Cartesian wall
  only when its fallback stencil needs them. The assembly reservation
  no longer counts per-cell objects or neighbour sets.

## 0.1.0.dev367 - 2026-12-17

### Tectonics

- Store heat operator factors and face groups in flat arrays. Share
  local index layouts across cells and stream coarse neighbours while
  preserving directional face order and file-backed stiffness access.

## 0.1.0.dev366 - 2026-12-17

### Tectonics

- Count distinct columns before allocating sparse products in the heat
  coarse hierarchy. Reuse that count for numeric multiplication and
  reserve the output once, including retained storage after cancellation.

## 0.1.0.dev365 - 2026-12-17

### Tectonics

- Reserve heat assembly workspace for live faces and charge polygonal
  walls by size. Price local factors by eliminated modes and separate
  preparation stages. Insulated meshes skip boundary stencil reservations.
  These changes affect budget admission and can change spill decisions.

## 0.1.0.dev364 - 2026-12-17

### Tectonics

- Select up to four inner iterations automatically for multilevel
  heat solves with wider pairs. Live restore checks the recorded
  settings and rejects older algebraic saves that lack them.
  Direct factorisation and empty systems keep their existing records.

## 0.1.0.dev363 - 2026-12-17

### Tectonics

- Retain local low-energy modes when multiple heat modes per pair
  require a multilevel coarse solve. The regional memory fallback can
  use four explicit inner iterations. Automatic selection still uses
  one cycle. Linear storage growth on thin cells and Earth-scale
  memory feasibility remain open.

## 0.1.0.dev362 - 2026-12-17

### Tectonics

- Add an algebraic hierarchy and flexible GMRES for direct heat steps
  whose estimated coarse factor exceeds half the root memory budget.
  New direct heat records include the solver route, changing result IDs
  even when the default plan, call and numerical values stay the same.
  Live restores reject a changed policy or route where recorded.

## 0.1.0.dev361 - 2026-12-17

### Tectonics

- Reuse an exact zero flux or zero area proof from rolling wall screening
  when the issuing query matches and its budget admits the work. Pending
  proofs reserve up to 8 MiB on the pass ledger. Near the memory limit,
  temporary reservations and changes in cache use can affect admission.
  Unresolved walls still run the original proof and integration path.

## 0.1.0.dev360 - 2026-12-17

### Documentation

- Explain when geometry can rule out a transfer as a boundary moves between snapshots.
- Document the measured trade-off between memory and time when the heat solver reads data from disk.

## 0.1.0.dev359 - 2026-12-17

### Tectonics

- Reuse completed endpoint volume proofs at a shared interval boundary.
  A certified positive parent cell can keep its inherited chart and supply a
  matching START receipt before worker dispatch. Zero lower bounds and
  incompatible evidence leave the ordinary calculation in place. Carried
  STARTs appear in end-carry statistics instead of the query log.

## 0.1.0.dev358 - 2026-12-17

### Tectonics

- Bound the direct heat solver's sparse row and Schur value mappings.
  Keep column order and the 512-column error calculation independent of
  window boundaries. Reuse shared-face cancellation terms across loads.
  Coarse projection refuses mapped panels above the 16 MiB staging limit.

## 0.1.0.dev357 - 2026-12-17

### Shared 0.1.46 and tectonics

- Add bounded scratch mappings with explicit window ownership and budgeted
  promotion from a byte stream. Use them for the direct heat solver's local
  stiffness matrices. Shared in-memory templates retain their original offsets.
  Sparse indices and Schur data still use the existing whole-array allocator.

## 0.1.0.dev356 - 2026-12-17

### Tectonics

- Solve the physical Q2 boundary projection one velocity component at a time.
  Share the scalar face mass across matching masks and retain the global
  conditioning limit. Rounding can change trace identities and cause dependent
  solutions to be recomputed.

## 0.1.0.dev355 - 2026-12-17

### Tectonics

- Reuse voxel corners and ordered rigid planes between two endpoint
  volume proofs when the temporary storage fits. Reused calculations
  no longer add work units. The proof order and bounds are unchanged.

## 0.1.0.dev354 - 2026-12-17

### Tectonics

- Skip moving-interface integration when one voxel wall strictly excludes
  the entire two-ray sector throughout the interval. The proof includes
  walls through the origin for shells with a positive inner radius.
  Interface checkpoints now use v2. Earlier interface logs remain available
  for offline analysis.

## 0.1.0.dev353 - 2026-12-17

### Tectonics

- Use `atlas-shared` 0.1.45 for MPFR comparison keys, temporary numeric arrays and weighted graph ordering in the heat solver. Compiled self-tests compare numerical fields independently of binary padding.
- Poll cancellation while expanding large groups of faces between the same two cells.

## 0.1.0.dev352 - 2026-12-17

### Tectonics

- Accumulate the Schur backward-error denominator in one traversal of canonical sparse columns, retaining the 512-column grouping. The compiled path uses 12 bytes of scratch per row. Unsupported inputs and non-finite arithmetic use the existing SciPy calculation.

## 0.1.0.dev351 - 2026-12-17

### Tectonics

- Reuse exact wall geometry across pressure integration leaves. Each shell reserves space for its coefficients when available and otherwise computes them per leaf. The reservation can increase the minimum budget for integration.
- Evaluate fixed shell midpoints with scalar bounds when their rounding decisions are known. Ambiguous cases use the full derivative calculation.

## 0.1.0.dev350 - 2026-12-17

### Tectonics

- Reuse exact face planes when identifying thermal mesh boundaries and compute face normals alongside cell volumes. Release the matching tables before packaging the mesh.

## 0.1.0.dev349 - 2026-12-17

### Tectonics

- Screen partition regions and moving ownership fans with conservative bounds along ordered grid axes. Keep the exact box tests for surviving candidates and fall back to the full candidate list when mask storage is unavailable.

## 0.1.0.dev348 - 2026-12-17

### Documentation

- Add a plain English guide that follows a hypothetical coast from an initial map to a saved result.
- Add a systems reference linking physical quantities and equations to the calculations that use them.
- Clarify the tectonics chapters, diagnostic restart instructions and interpretation of interval results.

## 0.1.0.dev347 - 2026-12-17

### Tectonics

- Test a moving plate's ownership fans only when a grid box first needs fresh support for that plate. Reuse the selected fan indices for later regions in the same box, including an empty selection.

## 0.1.0.dev346 - 2026-12-16

### Tectonics

- Assemble the fine heat system directly in compressed sparse column format, avoiding a full conversion copy. Use 64-bit indices when the fine system needs them. Physical face identifiers and the coarse SuperLU system retain their signed 32-bit limits.

## 0.1.0.dev345 - 2026-12-16

### Tectonics

- Skip grid boxes outside all radial layers during partition assembly. Stream the empty-chart proof in its original order and retain native contacts and excluded subface identities.

## 0.1.0.dev344 - 2026-12-16

### Tectonics

- Use directed rounding for high-order heat geometry when both bounds give the same working value. Keep exact arithmetic for ambiguous cases and simple dyadic boxes. Reuse local blocks by their ordered quadrature inputs.

## 0.1.0.dev343 - 2026-12-16

### Tectonics

- Defer Taylor setup until the physical moving-interface bounds need refinement. Exact roots no longer reserve unused workspace.

## 0.1.0.dev342 - 2026-12-16

### Tectonics

- Prepare the projected first column and row of each local heat matrix once. Reuse them during recovery and residual checks without copying the full matrix for projection.

## 0.1.0.dev341 - 2026-12-16

### Tectonics

- Share read-only heat matrices between interior cells with identical local geometry, precision and conductivity. Allocate matrix storage as each distinct block is built.

## 0.1.0.dev340 - 2026-12-16

### Tectonics

- Build initial and moving partitions one grid box at a time. Keep contact details only for neighbours of native cells and budget for live geometry and output records as they accumulate.

## 0.1.0.dev339 - 2026-12-16

### Tectonics

- Solve regional heat transfers with a two-level iteration. Neighbouring cells share a small set of modes, so only the coarse system needs a global factorisation. Each solve checks the original equations before accepting the result. The final rounding of transfers can change.

## 0.1.0.dev338 - 2026-12-16

### Tectonics

- Order the direct heat solve by connected regions, placing faces between regions last. Physical face identifiers and transfer directions stay fixed. Changing the elimination order can change the last bits of the computed fluxes.

## 0.1.0.dev337 - 2026-12-16

### Tectonics

- Compute both words of each direct heat matrix product in a single pass over the matrix. The compiled path uses row scratch space and preserves the order of the four product blocks. Unsupported inputs and exceptional arithmetic use the existing NumPy and `math.fsum` calculation.

## 0.1.0.dev336 - 2026-12-16

### Tectonics

- Use a degree-two hybrid high-order heat solve and conservative inward correction for fresh composed steps with prescribed temperatures or insulated faces (#123). Release the direct factor before preparing the low-order ledger. A refused ledger stops the step before issue.
- Distinguish direct heat from pooled reconstruction and restored results. Existing predictor saves and nonzero outward power retain the previous route.
- Preserve the original temperature bound rule when packaging heat checkpoints. Restored composed records without a recognised rule still fail validation.

## 0.1.0.dev335 - 2026-12-14

### Tectonics

- Read radial hydrostatic coordinates as decimal fractions and mark corrected lifts as v2. Earlier stored chains predate this fix. Start a fresh chain for corrected results. The effect on dev319 remains unmeasured (#76, #88).
- Include cell pressure storage in automatic GMRES selection and evolution restart decisions. Enriched Q1-P0 pressure now refuses multigrid and uses GMRES in automatic mode only when it fits (#76).

## 0.1.0.dev334 - 2026-12-14

### Tectonics

- Mark the chain journal, final JSON and terminal log events as experimental even when the run passes. Both acceptance flags stay false (#76).
- Check directed decimal bounds, geometric sign filters and the order-32 face integrator against known answers. The numerical kernels are unchanged.

## 0.1.0.dev333 - 2026-12-14

### Tectonics

- Correct the pressure torque removed where a carved box ends on a plate wall (#76, #88). Adjacent boxes previously counted the shared wall twice. Wall and pressure saves now use v2 contracts. Recalculate from the start for a corrected seeded chain. For dev319 we estimate a 12.6% drop from the stored first-interval plate rate. Stored viscous heating may be about 31% above the corrected value. These are estimates pending a fresh run.
- Measure signed wall moments, regional time splitting and frozen-rate rotation errors (#76). The interval time step is unchanged.

## 0.1.0.dev332 - 2026-12-14

### Tectonics

- Measure regional Stokes accuracy, including plate boundary jumps, hydrostatic pressure and nonlinear material response (#76). Record the failed targets and solver refusals. The production solver and tolerances are unchanged.

## 0.1.0.dev331 - 2026-12-14

### Tectonics

- Measure implicit material transport against discrete and continuous solutions, and show how physical ordering can select different flows at the same minimum rebase cost (#76). Clarify the transport method and who checks geometric conservation. The solver is unchanged.

## 0.1.0.dev330 - 2026-12-13

### Tectonics

- Measure shell volume bounds, moving interfaces and delivered heat on curved cuts (#123, #76). The enclosure cases meet their requested bounds. On each of three heat meshes, 16 of 17 cases miss the flux RMS allowance. The solver is unchanged.

## 0.1.0.dev329 - 2026-12-13

### Tectonics

- Add an offline cosine refinement study for heat accuracy (#123, #76). Compare delivered cell temperatures and face fluxes with the continuous solution and the finite-step two-point prediction. Report where changes in face treatment prevent estimating a convergence rate.

## 0.1.0.dev328 - 2026-12-13

### Tectonics

- Use the interval solver’s energy residual target in the nine manufactured heat cases and report it with each result (#123). The affine temperature errors fall to zero at stored precision. Seven cases still miss at least one allowance, including the skewed-face flux cases. The solver is unchanged.

## 0.1.0.dev327 - 2026-12-13

### Documentation

- Add a branch guide to the current implementation, measured results and outstanding work.
- Document diagnostic restarts, saved-region inspection and interval balance reports.
- Update the shared engineering, optimisation and tectonics method guides to reflect the current routes and their limits.

## 0.1.0.dev326 - 2026-12-13

### Tectonics

- Measure delivered heat on 8- and 64-cell grids (#123). The two-point flux error on skewed faces persists under refinement. On the orthogonal cosine problem, errors fall with finer cells and shorter steps. Seven of nine cases miss at least one target. The solver is unchanged.

## 0.1.0.dev325 - 2026-12-13

### Tectonics

- Save exact retained mass and enthalpy totals in each fresh reader verdict by default (#76). Use the previous verified totals to report each interval as it finishes. An accounted imbalance stops adoption and leaves the residuals in the reader record.

## 0.1.0.dev324 - 2026-12-13

### Tectonics

- Require full workflow proof for non-diagnostic fresh readers and offer it for diagnostic trials (#76). Compare the reopened endpoint identities and all six array groups with the pinned producer. Reject incomplete full-reader evidence at finalisation. Both readers refuse an already adopted root or a stale catalogue digest.

## 0.1.0.dev323 - 2026-12-13

### Tectonics

- Report exact component mass and enthalpy balances across adopted finite-stock intervals (#76). The offline reader separates physical changes, projection accounts and the stored material-volume audit. It leaves the independent control comparison unresolved.

## 0.1.0.dev322 - 2026-12-13

### Tectonics

- Refuse ambiguous fallback flows when physical keys cannot order the free choices (#88, A-47). Both differential geometry selection and non-differential spatial closure retain unique solutions. Minimum-L1 selection rejects ties only among optima. Physically ordered selection is unchanged.

## 0.1.0.dev321 - 2026-12-13

### Tectonics

- Test that an identity override cannot enable previous-run reuse when either profile is non-diagnostic. Reuse between two diagnostic profiles remains ineligible for adoption (#76). Runtime behaviour is unchanged.

## 0.1.0.dev320 - 2026-12-13

### Tectonics

- Fix chain recovery after a producer exits successfully but the driver stops before checkpointing it. A restart sets those outputs aside and reruns the step with eligible saves. A one-worker launch is valid when every heat call restored a saved pair or finish issue and no pool call ran (#59, #91).
- Only the driver, tests, documentation and version metadata changed. The package sources match dev319. Its run evidence still describes those sources, but does not qualify the revised driver.

## 0.1.0.dev319 - 2026-12-13

### Tectonics

- Correct the P1 port and coding safety guides. Legacy cell means require explicit opt-in. Coupled feedback uses material-resolved trace support (#59). Runtime behaviour is unchanged.

## 0.1.0.dev318 - 2026-12-13

### Tectonics

- Correct the reader guide's description of diagnostic reuse, the identity override and when the caller must recompute (#76). Runtime behaviour is unchanged.

## 0.1.0.dev317 - 2026-12-13

- Replace runtime source editing in the initial spatial owner, continuation and both joined heat controls with explicit Python calls (#127). Fresh intervals and migrated restarts share the advance while retaining their own mesh, reread and transport handling. Restart reports now identify the selected interfaces instead of hashing generated text. When diagnostic capture is enabled and a focused artefact folder is set, the interval predictor now streams compact trace inputs through the continuation writer.

## 0.1.0.dev316 - 2026-12-13

- Document the END thermal mesh's flat facets, the effect of skew on two-point heat flux and the limits of the fitted flux measurements (#112). The heat solver is unchanged.

## 0.1.0.dev315 - 2026-12-13

- Derive the expected seeded pressure and transport test count from the test class so adding a case no longer breaks the parent assertion.
- Retain both pole and arc-angle implementations. Neither proposed change showed a consistent accuracy gain, and each missed the speed requirement on one route (#116).

## 0.1.0.dev314 - 2026-12-13

- Document why the radius and edge intervals passed to both pressure jet reciprocals exclude zero (#117). The arithmetic is unchanged.

## 0.1.0.dev313 - 2026-12-13

- Clarify which Phase A roadmap labels are historical and link the decisions on repository layout, command-line tools and development practices (#38).

## 0.1.0.dev312 - 2026-12-13

- Keep unchanged spatial graph bytes shared with joined finite-stock proposals (#115). Exterior and collar transport borrow the receipt table, resolving missing physical surfaces in one sparse lookup. Explicit exports retain the complete canonical record.
- Release resident differential bounds before transport when a committed enclosure backs them under the active checkpoint store. Later reads bind to the original bytes. Without that backing the bounds stay resident. No new temporary files or save format.
- A saved 87.5 MB bounds record (76.7 MB of receipts) stood in for a graph. Against dev311, shared read peak fell from 414 to 35 MiB and warm time from 1.4 to 0.20 s. The first call took 2.9 s including scanner compilation, paid once per process.
- Release removed 334 MiB from the reservation ledger. Reload reproduced the bytes in 0.08 s at a 167 MiB peak. Requesting a full decoded record after release raised peak memory from 414 to 497 MiB. These isolated peaks do not add together or predict worker capacity.
- Local comparisons cover bounds identity, transport checkpoints, stock finish and compact exchange. Whole-interval time, peak memory and cold worker admission remain unmeasured for this change (#59).

## 0.1.0.dev311 - 2026-12-13

- Restore saved LOW and HIGH heat predictors before preparing geometry or sorting cells (#91). A complete FINISH result still takes precedence. The pair uses the original face order and the same exposed boundary values as a cold solve.
- The issued-call fixture seeds the predictors with mocked solves. Resuming from the pair and correction reproduced the result identity, exact energy fields and array bytes through the real finish and projection. Full-chain parity and performance at Earth scale remain unmeasured.

## 0.1.0.dev310 - 2026-12-13

- Report checkpoint family write costs, pressure and transport outcomes, and thermal mesh saves and restores in the producer's `run.json`. A compact restore counts only after the mesh is usable (#91).
- Update the restart evidence and document the required release comparison between uninterrupted and resumed chains through IV2. Full-interval runs remain held (#66, #91).

## 0.1.0.dev309 - 2026-12-13

- Clarify which package entries belong in the chain configuration and what `RestartSources.check_paths` does. Distinguish the dev290 diagnostic chain from the dev309 wheel check in the packaging guides (#69).

## 0.1.0.dev308 - 2026-12-13

### Tools

- Check chain environment switch names against the selected package's list, introduced in `atlas-shared` 0.1.44 (#70). Older packages retain upper-case `ATLAS_*` support.
- Include the J3, width scan, record codec and heat support cache roots in the settings receipt.
- Accept the optional `diagnostic_captures` boolean and pass the flag to producers only.
- Ignore ambient `NUMBA_DISABLE_JIT`, inherit the cache directory unless overridden and include both effective Numba settings in resume comparisons.
- Keep saving units marked unproved after an outside stop without searching the package source for a retired declaration.

## 0.1.0.dev307 - 2026-12-12

### Tools

- Extend the opt-in installed IV1 test to regenerate a verdict, reject an altered verdict pin
  and recover after a lost adoption reply on a disposable copy of a completed sequential pilot (#71).
- Update the check inventory, shared engineering guide and coverage notes. The trial exercised the
  dev290 installation. Runtime code is unchanged.

## 0.1.0.dev306 - 2026-12-12

- Add `available_cores` in `atlas_shared.machine.resources_gate` (`atlas-shared` 0.1.43) so `launch_width`,
  `select_composed` and `_Automatic._resources` cap free cores by usable run cores, and update
  `docs/SHARED_ENGINEERING.md` and `shared/docs/machine.md`.
- Fix `Schedule.ran` scaling on unscreened low-share wall jobs, apply screened `offer` sight division only
  when `exact is None`, bound `_full_window` to `max(1, horizon - window_stride)` so large window strides do
  not starve dispatch, and refresh scheduler comments (#115).
- Size `_Rolling.cached` from `schedule_horizon` for kept wall workers, disable wall screening globally only
  when every screened class turns negative, share `_Rolling._expect_ceiling()`, release `_WallBoxOwner`
  scratch bytes when `WallParallelSession._screen` unwinds on limit errors, and clamp sub-ULP `wait_fill`
  elapsed time (#115).
- Share `_rounded` (forwarding `_gmp` to `dec`) across `endpoint_assembly` and `unit_owner_interval_assembly`,
  tighten `test_pressure_transport_saves` crash assertions around `EndpointCheckpoints` (#91), clean up dead
  list collection in `test_heat_wave2_narrow`, update `#115` status in `docs/CURRENT_STATE.md`, and align
  `tools/verification-checks.json` (`atlas.geometry.fixed-wall-lookahead`).

## 0.1.0.dev305 - 2026-12-12

- Check installed MI and WP10 paths and Windows library mappings before binding (#69).
- Reuse the launch environment already recorded by the fresh restart reader (#70).
- Require the adoption verdict pin and enforce restart JSON byte limits (#71).
- Match explicit desktop Python payloads to their prepared inventory during sealing (#73).
  Prepare older Python folders again if their receipt lacks an inventory.

## 0.1.0.dev304 - 2026-12-12

- Review fixes (#91, #126, #70). A log left by an earlier package is counted with the full scan's header, commit
  and final-write rules; intact frame bodies are not read, so damage confined to a body is not detected there
  (shared 0.1.42). `report interval export` works from a plain checkout, accepts a uniform temperature field, and
  names a missing output folder. A run records `ATLAS_DIAGNOSTIC_CAPTURES`. A layout flag with no value is refused
  cleanly.
- Note for 0.1.0.dev301: a package older than dev301 refuses a heat issue save written by dev301 or later, since
  that save no longer carries `result_id`; the newer package reads both.

## 0.1.0.dev303 - 2026-12-12

- Clarify which desktop files come from Git and link the separate Windows pilot installation guide (#73).

## 0.1.0.dev302 - 2026-12-12

- Desktop builds now select tracked tools, cases and requirements alongside the packages, excluding
  untracked files from those folders (#73).
- Document how to target the pilot interpreter when installing the Windows diagnostic wheels.
  The earlier `--target`-only install bound the console launcher to the installer's Python (#73).

## 0.1.0.dev301 - 2026-12-12

- Stop hashing save logs left by another runtime or contract when a store opens: they are never read, so their
  entries are counted from the frame headers. Stop writing an unused result id into the saved heat finish
  result; a save that carries one is still read. `atlas-shared` 0.1.41 (#91).

## 0.1.0.dev300 - 2026-12-12

- Reuse the execution identity validated when a journal enters the lineage and
  the parent adoption hash validated by the chain before each successor stage (#91).

## 0.1.0.dev299 - 2026-12-12

- Remove repeated and unreachable checks from the save and restart code. A saved item taken on a restart is no
  longer hashed a second time after the store's opening scan, and the restart tool hashes the package once.
  The store's opening scan still hashes every saved frame. `atlas-shared` 0.1.40 (#91).

## 0.1.0.dev298 - 2026-12-12

- Add an opt-in installed IV1 reader preflight test. Replay the accepted receipt
  and a changed hash against a disposable copy of the diagnostic inputs (#71).

## 0.1.0.dev297 - 2026-12-12

- Record the installed diagnostic wheel pilot, private promotion and desktop recipient trial.
  Distinguish the supported Windows layout from a public or cross-platform release (#69, #73, #126).

## 0.1.0.dev296 - 2026-12-12

- Update the desktop UI snapshot to show saved regional footprints on the initial plate globe
  beside a magnified parcel view. Compare saved times with fixed small-change or wide colour
  scales and inspect individual parcels. The calculation covers only the saved region (#126).

## 0.1.0.dev295 - 2026-12-12

- Save a world again after opening it on a different version (#126). A regional job made by other code or another
  runtime used to stop the whole save with `SOURCE_MISMATCH`; it is now carried into the saved file unchanged and
  still reported as not continuable. Resuming such a job is refused as before, and nothing is rebound.

## 0.1.0.dev294 - 2026-12-12

- Update the desktop UI snapshot so regional results with column limits can be displayed and
  compatible regional jobs can be saved and reopened with their world. If the original execution
  sources differ, the desktop can inspect saved results without resuming the calculation (#126).

## 0.1.0.dev293 - 2026-12-12

- Fix regional evolution in the desktop application: every Simulate region job failed with "The worker failed"
  because the evolution adapter imported its sibling adapters by bare name, which resolves only when the script's
  folder is on the import path. The desktop starts its workers with Python's safe-path setting, which removes it
  (#126). The adapters are now imported through their package, once instead of under two names.

## 0.1.0.dev292 - 2026-12-12

- Add `report interval`: export a small read-only summary of a finished interval from its store folder, and
  read a summary someone sent (#126). The file carries no engine, store, heat or query record; its schema string
  decides whether it can be read and the exporter version in it is provenance only. Opening a result in the desktop
  application and continuing a run from a received result are not part of this.

## 0.1.0.dev291 - 2026-12-12

- Fix desktop reuse of a prepared Python runtime (#73). Generated wheel RECORD files remain in the delivered build manifest and are excluded from the copied-input totals used by the Python receipt.

## 0.1.0.dev290 - 2026-12-12

- Resolve the MI and WP10 libraries in the selected Atlas package. Check the WP10 digest before loading the codec. Private compact-restart builds include their supplied WP10 library and notices (#69).

## 0.1.0.dev289 - 2026-12-12

- Refuse to finalise a reader when any of its three receipt pins is left out (#71). An omitted pin was read
  unpinned; the chain always supplies all three, so this affects hand launches only.

## 0.1.0.dev288 - 2026-12-12

- Reject a JSON receipt or record whose bytes differ from the SHA-256 supplied to the shared restart reader (#71). The reader reuses the digest from its existing file read.

## 0.1.0.dev287 - 2026-12-12

- Carry the five small pinned scripts a chain resume opens inside the save (#126): the delivery materialiser, the
  CHECK3 reader, the layout tool and its two pinned script arguments are copied into the attempt's
  `carried-scripts/` folder, checked against their pins, whenever a chain configuration is frozen (`run prepare`,
  restart and continuation staging), and the configuration names the copies. Pins are unchanged and the copies are
  read against them. One resume comparison changes: a reused step's CHECK3 record names the reader where it then
  was. When the reader in use is the carried copy (same pin, at its carried place, inside the save) of the
  selection journaled by the attempt that wrote that receipt, the resume expects the receipt to name that journaled
  place, and compares the receipt's own text with it untouched. Any other difference is refused as before, including a
  missing path or a writing attempt with no journaled selection. The layout
  interpreter and the Python payload folder are still supplied by the recipient.

## 0.1.0.dev286 - 2026-12-12

- Correct the moved-save guide (#126): the layout tool also reads a 409 MB Python payload folder and two more
  pinned scripts named in its arguments, so a recipient lacks seven outside inputs, not four. Record the
  adoption, cold-producer and layout-tool traces. `docs/DEVELOPMENT_TOOLS.md`. Documentation only.

## 0.1.0.dev285 - 2026-12-12

- Document what a moved diagnostic chain save needs from outside itself (#126): three pinned scripts and the
  layout tool's interpreter, opened by the chain driver; the caches and temporary files its steps create; and what
  is not needed from the sender. `docs/DEVELOPMENT_TOOLS.md`. Documentation only.

## 0.1.0.dev284 - 2026-12-12

- Include the optional x64 Windows MI kernel in the tectonics wheel (#69). The loader selects it on Windows x64 and keeps the existing Python fallback on other platforms.

## 0.1.0.dev282 - 2026-12-12

- A reader reports where its launch settings differ from its producer's (#70). The fresh and prepared readers'
  final records gain `run_settings_differing`: the names of the settings variables, and `sha256` for the
  settings-file digest, whose recorded value differs between the two run records; null when either record has
  no `run_settings` entry. Shared `settings_differences` in `atlas_shared.execution.run_settings`. It is a
  report: nothing is refused, and no key, binding or compared result includes it. Shared package 0.1.39.

## 0.1.0.dev281 - 2026-12-12

- A run records the settings it was launched with (#70). `tools/atlas.py run --settings` passes the SHA-256 of
  the settings file it applied to the runtime, and removes an inherited digest when it applies no file. The
  fresh, prepared and reopening runtime records (producers and their readers) gain a `run_settings` entry: the
  launcher-supplied digest and each settings variable present. A runtime started without `tools/atlas.py`
  records whatever digest its environment carried. Shared `read_settings` and `settings_receipt` in
  `atlas_shared.execution.run_settings`. The entry is an observation; no key, binding or compared result
  includes it.
- `chain_restart.py`: the refusal for a finished save no longer says that naming a step redoes it; on an unchanged
  package a named step reruns nothing (#91).
- Bump `atlas-tectonics` to `0.1.0.dev281` and `atlas-shared` to `0.1.38`.

## 0.1.0.dev280 - 2026-12-12

- Source archives (GitHub "Download ZIP", release source archives) leave out the tests, the two test runners, the
  desktop build tests and the CI workflow (`.gitattributes` `export-ignore`). `tests/test_development.py` stays,
  because the public development bootstrap binds and runs it. A clone is unchanged.
- `test_pressure_transport_saves.py` asserts that each grouped-save stage publishes its held rows before it ends
  (written rows equal misses for the pressure-support, trace and cut-torque logs, #115).
- Changelog: the dev277 entry called the cancellation poll before a save commit a "strict check"; reworded.
- Bump `atlas-tectonics` to `0.1.0.dev280`.

## 0.1.0.dev279 - 2026-12-12

- Restore the review tests and CI inventory entry removed in dev278.

## 0.1.0.dev278 - 2026-12-12

- Move the dev273–dev276 review checks out of the release tree and remove their CI inventory entry.

## 0.1.0.dev277 - 2026-12-12

- Save partition-support and trace-measure rows in groups (#115). Each completed row was committed on its
  own, after its own cancellation poll; the two logs now hold up to 64 rows, as the query log does, and each asking
  stage publishes what is held when it ends. Saved rows and resumed results are unchanged. A run that is
  interrupted inside a stage can lose up to 63 completed rows of that stage, which are then computed again.
- Bump `atlas-tectonics` to `0.1.0.dev277`.

## 0.1.0.dev276 - 2026-12-12

- Skip the rounding-tie midpoints in heat assembly when they cannot matter (#115, W5-7 part 4). An interval
  whose two ends round to the same Decimal can touch a tie only at an end, and a tie's reduced denominator is at
  most twice a power of ten; when both ends have larger denominators the two midpoints are no longer built and
  compared. One helper serves both heat assemblies. Every rounding outcome is unchanged. Measured on one cold
  IV2 row set through the unit-owner assembly alone, on a busy host: 11.5 s and 12.2 s inside rounding before,
  8.4 s and 8.7 s after, with all 506,872 outcomes identical; all 476,608 intervals took the shortcut.
- Bump `atlas-tectonics` to `0.1.0.dev276`.

## 0.1.0.dev275 - 2026-12-12

- Fix a pool's launch width under a core booking or core ceiling (#126). The load read at launch was taken off
  the booked cores, as if all other work on the machine ran inside the run's share: four booked cores on an
  eight-core host with 1.7 cores busy gave every pool a width of one, and the run went serial. The load is now
  taken off the machine's cores, with the booked or capped cores as a ceiling on what is left. Without a
  booking or ceiling the width is unchanged. A pool's own dispatch gate is unchanged.
- Bump `atlas-tectonics` to `0.1.0.dev275`, `atlas-shared` to `0.1.37` and the pinned dependency with it.

## 0.1.0.dev274 - 2026-12-12

- Improve fixed-wall scheduling during differential geometry (#115, W5-3c).
  The planner uses a confirmed integrator's conditional cost, keeps screening profitable wall classes
  and reuses one support's geometry within the existing scratch budget. During a worker wait the
  planner offers at most one further window per callback. Wall measurements exclude time spent
  preparing that window. The raw event buffer retains its existing limit.
- Bump `atlas-tectonics` to `0.1.0.dev274` and its pinned `atlas-shared[storage]` dependency to `0.1.36`.
- Update the copied-save recovery record (#126) with the named-step candidate run and the
  inferred-step completion on published code.

## 0.1.0.dev273 - 2026-12-12

- Bump `atlas-tectonics` to `0.1.0.dev273` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Heat assembly aggregates added once (`unit_owner_interval_assembly._assemble`, #115 `W5-7`):
  - Each operator and wall aggregate holds its faces' terms and adds them once as a balanced tree (`tree_sum`; the wall sums through the existing `endpoint_assembly._defer` / `_fold`) instead of a running sum that widens at every face. The terms are exact rationals, so every bound and every rounded word is the same value.
  - A face owned with sign -1 keeps its own bounds; the sums are subtracted at the end, so no negated copy is made. Zero contributions are skipped before the owner loop.
  - Measured on one cold IV2 row set (28,214 faces, 1,230 cells; 11,162 retained rows, the rest rebuilt from the retained mesh) through `_assemble` alone, old-new-new-old: 63.1 s and 65.2 s before, 28.8 s and 30.9 s after, with every exact bound and the result identical. This is an isolated timing of one function, not a whole-interval result.
  - `test_heat_wave2_narrow.py` compares every operator and wall aggregate, exact bounds and rounded words, with face-by-face running sums.

## 0.1.0.dev272 - 2026-12-12

- Bump `atlas-tectonics` to `0.1.0.dev272` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Documentation & packaging inventory (`docs/CURRENT_STATE.md`, `docs/CODING_SAFETY.md`, #69 Box 6, #38):
  - Sync `docs/CURRENT_STATE.md` to `remake` (`v0.1.0.dev271`), separating pre-`#111` `1542b8d7` optimisation selections under `## Historical optimisation selections` and recording current `#62`/`#68`/`#113` closures, `#115` open register, `#91`/`#124`/`#126` restart/portable saves, `#71`/`#69` CI/packaging progress, and `#73` desktop builder additions.
  - Add the authoritative `#69` Box 6 supported-routes and packaging-state table to `docs/CODING_SAFETY.md`.
- Chain resume test note (`tests/test_iv1_chain_resume.py`, #91):
  - Document why negative control 3 in `test_root_pause_heat_of_passed_step_and_failed_negative_control` is the sole control catching an `all` -> `any` regression in `Chain.heat_of_passed_step`, and trim one extra blank line before `GrownInterfaceLog`.

## 0.1.0.dev271 - 2026-12-12

- Bump `atlas-tectonics` to `0.1.0.dev271` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Chain restart & resume (`tools/runs/iv1_chain.py`, `tests/test_iv1_chain_resume.py`, #91):
  - Generalise `Chain.heat_of_passed_step()` to check all recorded `*-producer` steps (`bool(producers) and all(passed_in(step) for step in producers)`) instead of requiring `'interval' in step['step']`, so a clean pause after `1-root-producer` retains its `completed-heat/` whole-mesh saves unbranded and without false `partial_unit_ineligible` while still branding failed or unpassed producer steps.
  - Add root-pause `heat_of_passed_step` positive and negative-control regression tests and a stdlib AST parity test verifying `iv1_chain.INTERFACE_LOG` matches `tectonics/src/atlas_tectonics/integration/endpoint_checkpoints.py`.

## 0.1.0.dev270 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev270` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Portable saves (#126): `chain_restart` stages an unfinished save with no `--earliest-affected-step`, at its
  first unfinished step, so a recipient resumes a copied save by naming its journal alone
  (`chain_restart --source-journal <journal>`). The step is still required for a deliberate change: when the
  package differs from the one the save was written with, and with `--reader-files-only`. A finished save is
  refused with no step named (name one to redo it, or extend the save). Naming a step behaves as before.

## 0.1.0.dev269 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev269` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- CI tests (`tests/test_e4_collar_finite_adoption.py`, #71):
  - Wire `tools/e4_collar_finite_adoption.py` into `Repository-root tests` via
    `E4CollarFiniteAdoptionCliTests` (no workflow or runtime-source edits), verifying the isolated
    `-I -B` one-cell producer -> `PreparedRegionalCollar3D.transport_from_spatial` CLI path
    (`adopted_augmented_graph_id == producer_geometry_id != augmented_graph_byte_id`, 64-hex SHA-256
    outputs) and the missing-package-parent refusal negative control (exit `2`).

## 0.1.0.dev268 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev268` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Geometry parity tests (`tectonics/tests/integration/geometry/test_geometry_speed_equality.py`, #68):
  - Add `DifferentialGeometryResidentParity.test_three_sites_resident_parity`, verifying pure-Python `Fraction`
    fallback parity against live GMP (`B._resident() is B._gmp`) across all three `differential_geometry.py`
    `B._resident()` sites (`_angular_possible`, `partition_physical_support`, and `_component_volume_leaf` /
    `_component_cube_from_poly`), including pure-`int` `Fraction` fields, per-call `work_units` deltas,
    coordinate bit-count parity (`K._bits`, `V._keep_bytes`, and Site 2 refusal `coordinate_bits`), unrestricted
    `gmp_peak >= py_peak` ordering across all six measured fixtures, and `peak_reserved_bytes - 1`
    `MemoryLimitError` zero-leak unwind on both routes.

## 0.1.0.dev267 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev267` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Portable saves (#126, Slice A, partial): plumbing to resume a save from a folder other than the one it was written
  in, by lexical in-memory rebasing of its recorded paths. Shared `save_points.save_root`, `relocate` and
  `relocate_profile` (a query folder named relative to a source workspace is rebased too). An optional chain config
  `save_root` makes `iv1_chain` rebase the profile, earlier, ancestor and mixed-restart journals, reused adoption
  logs, CHECK3 receipt/guard records and package-change inputs, each from the one root it was written at (the
  profile's own; a journal's last `save_roots` entry; a step's `written_at`), pass `--save-root` to producers and
  readers and set it aside when comparing commands. Another run's profile is rebased only if written at the same root.
  `run_fresh_interval`, `reopen_fresh_restart`, `reuse_previous_run`, `atlas_runtime` (fresh routes) and the
  continuation guard rebase the same way. `chain_restart` finds a moved journal's profile inside the selected folder
  only, keeps `save_root` on later in-place restarts, and `save_layout` sets it for the same run continued elsewhere.
  No change without `save_root`; no new hashing. Approved by Michael (#126): `chain_restart` accepts another folder
  only if it holds the selected journal and the save's output and store (and defaults to the folder holding a moved
  journal, the innermost such folder); for a save copied since its journal was written the K9 file-time test is
  replaced by the trees' recorded checksums, decided the same way by `chain_restart` and the chain, and kept for a
  moved save restarted where it already ran; a copied interpreter's one `.pth` line is rewritten to this package root
  only after staging has passed (exact bytes; a retry accepts only those bytes with the sender's matching the pin) and
  recorded as `pth_substitution` against the first pins through later moves; the chain validates that record's shape,
  hashes the interpreter instead of trusting a listing, requires it to be the pinned tree and the earlier journal's
  with that one line rewritten before any layout check runs, then gives the layout tool the rewritten `.pth` pin and
  tree digest as the values of `--pth-sha256` and `--pi1-tree-sha256` only; a paused or step-limited moved save is
  accepted the same way; a moved save whose resume key differs stops with the differing parts instead of redoing
  completed work. A workspace outside the save is taken to be the recipient's checkout (`profile_relocation`,
  `workspace_holding`, by the profile's relative `native_root`): journals record the workspace and interpreter named
  at each root (`written_with`), so commands and CHECK3 records are rebased from where each was written across
  repeated moves, and the staged configuration is rebased from the workspace its template was staged with. An
  interpreter that is not where a copied save's configuration names it is found automatically (Michael): the Python
  running `chain_restart` is used, at the same place in its folder (also for an interpreter that was inside the save
  and was left out of the copy), and must pass the unchanged interpreter checks against the configured pins. The
  `.pth` is read and rewritten only as a regular file inside the interpreter folder with no link on the way. `chain_restart --source-journal` with `--earliest-affected-step` imports a copied
  save: the selected save is the folder the journal's place gives (holding `journal`, or `attempts/<attempt>/journal`)
  before anything is read; the configuration beside the journal's folder and its pinned profile are read only inside
  it as ordinary files (no link on the way), the save's written root must be that same folder as the configuration
  names it (for a save still where it was written too), that profile is the only one opened and must be the one
  the journal records, and any other arrangement or unreadable input is a `REFUSED` result. Covers saves whose output, store and
  queries share one folder; profiles with queries in a separate workspace are not yet portable, and other inputs
  configured outside both the save and the checkout must exist at the same path on the recipient's machine.
## 0.1.0.dev266 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev266` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Packaging & Numba cache (`tectonics/src/atlas_tectonics/__init__.py`,
  `tectonics/src/atlas_tectonics/_private/numba_cache.py`,
  `tectonics/src/atlas_tectonics/_private/integration/geometry/compiled_leaf_jets.py`,
  `docs/SHARED_ENGINEERING.md`, #69):
  - Guard the sibling `shared/src` `sys.path` fallback in `atlas_tectonics/__init__.py` to `src`-layout
    checkouts/bundles with `__file__` present so wheel installs never escape `site-packages`.
  - Resolve protected package roots (`protected_package_roots`) and isolated child import roots
    (`package_search_paths`) from live imported `atlas_tectonics` and `atlas_shared` (`__file__` or `__path__`
    for namespace packages, returning empty safely for frozen modules without `__file__`/`__path__`), removing
    ancestor-depth `shared/src` traversal.
  - Extract `numba_cache.ensure_warm_cache_with_key` (keeping `numba_cache.ensure_warm_cache`'s required
    `schema`/`source_paths` signature unchanged) and delegate `compiled_leaf_jets.ensure_warm_cache` to it.

## 0.1.0.dev265 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev265` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Desktop (`desktop/build.py`, `desktop/README.md`, `docs/SHARED_ENGINEERING.md`, #73):
  - Record declared build `inputs` (`electron_sha256`, `ui_snapshot` path/schema/SHA-256, `python_payload_sha256`,
    and `python_inventory_sha256` when present) in `build-manifest.json` via `seal_totals`, preserving `inputs` on
    `--refresh-launcher` and verifying expected UI/build pins before writing `build-manifest.json`.
  - Add `--reuse-from EXISTING_BUILD` and optional `"reuse_from"` in `--build-record` (`load_build_record_inputs`),
    reusing authenticated unchanged Electron, Python (`atlas-python-payload.json` + inventory/size/count checks)
    and UI (`load_ui_pin`) components into a fresh `--output` directory without pre-hashing `prior`, always copying
    native and launcher files fresh from the current checkout, and honouring explicit `--electron`, `--python` or
    `--ui` overrides.
  - Share single-read bounded JSON validation (`_read_bounded_json`) across build records, UI pins, Python receipts
    and manifests, and tighten Electron archive and prior manifest path/case/collision checks before creating output.
- Tests (`desktop/test_build.py`): add `test_load_build_record_inputs_with_and_without_reuse_from`,
  `test_synthetic_build_inputs_reuse_from_and_refresh_launcher` and `test_reuse_from_adversarial_negatives`.

## 0.1.0.dev264 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev264` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Desktop (`desktop/build.py`, `desktop/README.md`, #73): add `--build-record` (`load_build_record`, schema
  `atlas.desktop-build-record.v1`) accepting a bounded UTF-8 JSON file with `electron`, `python`, `ui` and `output`
  absolute non-`..` paths, enforce CLI mutual exclusion against `--refresh-launcher` and individual build input flags,
  and route parsed paths through the existing `main()` guards.
- Tests (`desktop/test_build.py`): add `test_load_build_record_accepts_valid_record`,
  `test_load_build_record_refuses_invalid_inputs` and `test_main_build_record_mutual_exclusion_and_routing`.

## 0.1.0.dev263 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev263` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Tests (`tectonics/tests/integration/test_heat_finish_serial.py`): in
  `EntryArithmeticTests.test_monotonic_getter_reserved_avoids_churn_and_settle_cleans_up`, sort `small` by descending
  `sys.getsizeof` so `small[0]` claims the high-water buffer footprint across recycled `gmpy2` `mpq` objects in the
  same worker, and size `huge` from `max(4096, sys.getsizeof(small[0]) * 8 + 256)` bits (asserting
  `inspected_peak_bits >= huge_bits + 1`).
- Docs (`tectonics/docs/how-it-works/03-coupling-and-reliability.md`): replace the three dead relative links to
  retired frozen-code reuse tests (`test_reuse_previous_run_cases.py`, `test_reuse_override_proof_r1.py`,
  `test_reuse_miss_r1.py`, removed in `825db245`) with
  `../../src/atlas_tectonics/_private/integration/reuse_previous_run.py` and note that no live run has exercised a
  miss.

## 0.1.0.dev262 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev262` (no `atlas-shared` change).
- Driver (`tools/runs/iv1_chain.py`, #124): a continuation can now cross a CHECK3 reader revision. A reused,
  same-package interval step whose journaled receiving names an earlier accepted reader
  (`CHECK3_HISTORICAL_READER_SHAS`, r5 `ae485a7e`) keeps that journaled receiving, pinned to the file digest that
  `reuse()` already verified, and still runs `restored_agrees` against its heat pool. Steps run fresh still
  need the current reader (r6), and P-6 package-change reuse is unchanged. Before this, a pre-r6 IV2 run could
  not continue to IV3: r6 cannot reproduce r5's bytes.
- Tests (`tests/test_iv1_chain_resume.py`): `test_continuation_across_a_check3_reader_revision` runs IV1 to IV2
  under a revised reader, with the earlier reader accepted (PASS, step 5 keeps its record) and not accepted
  (stops: "differs from the journaled record").

## 0.1.0.dev261 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev261` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Tests (`tectonics/tests/integration/test_pressure_transport_saves.py`): in
  `test_corrupt_truncated_symlink_budget_check_and_meter_error_handling`, open `EndpointCheckpoints` on the plain
  directory before replacing `idx_path` with a symlink (restoring the plain index frame when symlink creation
  raises `OSError`) so `blob_before` exercises `EC.CheckpointRefused`, then verify reopening the store with the
  symlink present raises `SP.SavePointRefused` before unlinking it.

## 0.1.0.dev260 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev260` (no `atlas-shared` change).
- #91: a native differential thermal mesh (`build_differential_mesh` without a compact context or an endpoint
  provider: the initial metrics' START mesh) is saved whole as it completes (`mesh_saves`, the mesh's own canonical
  record through `save_points.atomic_write`) in the heat saves' folder (`ATLAS_HEAT_FACES_DIR`, so a package change
  keeps or parks it with `keeps_heat_faces`), named by its endpoint, funding, bounds, closure, supports and options.
  A later run of the same build takes it instead of building it (resume 4 of the live Root to IV1 test rebuilt it
  in 337 s). An absent file is unfinished work; a committed file that cannot be read or booked, or is empty, stops
  the run. Per the #91 ruling, the save format's own checks only, no resume-time digest: the record is committed
  whole by `atomic_write` and taken as written (a compact record is parsed and its supports checked). The key holds each option with its type (the
  string '1' is not the integer 1, so a warm save never admits what a cold build refuses) and the supports by
  `_support_ids` in the builder's order (a compact partition's view), asked only when a save folder is set; a
  compact build makes its support table only on a hit. A build with an `end_geometry_provider` is not saved. Under a process meter the read is one declared step (`METER.burst`)
  whose closing reading brings the lease to the bytes kept; the parse of a compact record is another. A save reports
  its write cost (`SP.WriteCost`) and refuses a linked folder ancestor.
- #91: a compact build (the joined control's END mesh, `live_mesh_patch.build`; 148 s on resume 4) saves its record
  before packing, its shared supports named by identity (`mesh_saves.encoded_record`), and a later build packs the
  taken record with this build's supports in place (`restored_record`; a save of other supports refuses). Per-support
  saves inside a mesh are deferred (support loop about 7% of the IV2 END mesh).
- Tests: a saved mesh, START or END, native or compact, is taken without a rebuild and equals the built one; another
  width builds and saves its own; a committed name that is not a readable file, an empty file, and a compact record
  that does not parse, stops (native bytes are taken as written); a string option is not its typed value; a disk
  error is reported and the run goes on; under a meter the read is one burst of the file's size; without a folder nothing is saved.

## 0.1.0.dev259 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev259` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #91 Slice A: chunk-as-you-go pressure/trace/partition saves and whole-stage pressure/transport blob saves under `EndpointCheckpoints`:
  - `EndpointCheckpoints.family_log` (`{compat}.{seq:04d}.{family}.log` over `FramedLog` with strided `INDEX_RESERVE_STRIDE` sealed-index reservation, `verify=False` open-handle reads, and `family_stats` snapshots retained across `close()`) and `blob_before` / `blob_after` (flat `.stage` files in `self.directory` using `byte_frames.write(..., digest=False)` index-last pairs with existing `byte_frames.read` and `unpack_blob_parts` structural checks only and no resume-time `data_sha256` pass, matching `enclosure_before`/`after` and `solution_before`/`after`, enforcing `max_store_bytes` on actual `stored_bytes` of both staged frames before publishing and unlinking any plain interrupted `.data.stage` / `.index.stage` residue on reopen (refusing symlinks), atomically replacing uncommitted orphan data files by replacement delta, zero-copy `memoryview` `pack_blob_parts` / `unpack_blob_parts` without per-part SHA-256 manifests, `decoded_blob_json` / `restore_mechanical_snapshot`, `has_blob_room` / `blob_pack_room`, and pre-encode disk-quota and `WorkBudget` checks via `_width`).
  - Wire chunk-as-you-go checkpoints into pressure walls (`walls` in `pressure_walls.wall_results` with dense `range(len(walls))` `_Run.todo` on the no-checkpoint path, `WorkBudget`-charged packed `array('I')` sparse `todo` / `saved_indices` with `_release_todo()` cleanup, and allowlisted `_WALL_INPUT_ARGS` in `_wall_inputs_hash`), differential trace measures (`trace` in `differential_geometry._saved_trace_measure`, `differential_pressure._cut_torque`, and `differential_trace.PreparedDifferentialTrace`), partition physical supports (`psup` in `differential_geometry._assemble_partition`), whole pressure forcing (`pressure` in `differential_pressure.differential_pressure_forcing`), and spatial transport (`transport` in `spatial_owner.PreparedSpatialOwner.transport`), threading `endpoint_checkpoints` through joined and continuation controls.
  - Validate restored pressure and transport blob payloads under `EC.validation_capacity` and `WorkBudget` reservations (copying `memoryview` JSON/field slices only under reservation, with zero-copy `np.frombuffer` on `CompactTransportSnapshot`) and malformed span metadata (`proposal_graph_span`, `proposal_parent_span`, `proposal_delta_spans`) raising `CheckpointRefused`.
  - Linear `walls` checkpoint overhead scaling (`PROJECTED` from `2.07 ms` `MEASURED` at 100 walls): `~0.021 ms/wall` (`~0.21 s` per `10,000` walls).
- Docs: update `docs/SHARED_ENGINEERING.md` with `EndpointCheckpoints` family-log and blob-save entrypoints.
- Tests: add `tectonics/tests/integration/test_pressure_transport_saves.py` (chunk stop/resume and parity for `walls`, `psup`, `trace`, `_cut_torque`, `pressure`, and native/compact-scope `transport`, no `data_sha256` in blob index and no resume-time `hashlib.sha256` pass on `blob_before`, Blosc2-corrupt/size-mismatch/bad-index/`unpack_blob_parts`-structural/truncated/symlink/strict-check/meter-error refusals, pre-pack and actual-`stored_bytes` incompressible tight-quota skips, leftover `.data.stage` / `.index.stage` residue cleanup (and symlink refusal) on reopen, atomic replacement of mismatched orphan data files, dense `range` vs charged `array('I')` sparse `_Run.todo` without `frozenset` and `_release_todo()` error/close recovery, non-encodable extra `args` handling in `_wall_inputs_hash`, `validation_capacity` and malformed-span restore checks, injected `OSError` zero-`.tmp`/zero-reservation recovery, `family_stats` persistence across `close()`, `verify=False`, and strided sealed-index resizing).

## 0.1.0.dev258 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev258` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Tests (`tectonics/tests/integration/test_heat_worker_inner_loop.py`): derive the `_exact_mpq` overflow probe width in `test_basis_point_flux_multiply_fast_and_high_bit_slow_parity` dynamically from `bf.arena.peak_bits` (`(1 << (bf.arena.peak_bits + 64)) + 1` with `wide.bit_length() > bf.arena.peak_bits`) rather than assuming `bf.arena.peak_bits < 5001` when `gmpy2` reuses a high-limb-capacity free-list `mpq`, and add `test_basis_recycled_high_limb_mpq_and_raised_peak_bits_rejection`.

## 0.1.0.dev257 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev257` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #115 Queue #3 Heat Worker Inner Loop (`tectonics/src/atlas_tectonics/_private/integration/heat/compiled_enclosure.py`, `certification_kernel.py`, `compiled_dot.py`, `rational_decimal_kernel.py`, `small_cell_rule.py`, `exact_growth.py`, `support_basis_resources.py`, `certification_resources.py`):
  - Keep `compiled_dot._COMPILED` (all 4 pinned functions/signatures and `build_info()`) untouched while optimising `compiled_dot._addresses` (`keep.extend(row)` and vectorised `+= MPFR_OFFSET`) and `pair_dots` (`np.fromiter` address mapping).
  - Add lazy `compiled_enclosure` (`_enclosure_module()`, requiring already-loaded `compiled_dot` / `_H3` for the verified MPFR handle, constants, and `_addresses`, and locking all JIT kernels with `.disable_compile()` after an import-time bit-exact `_self_test()`), accelerating Gram symmetry with exact `(+0, +0)` class `4` skipping only when accumulators are finite nonzero (`_classes_sym`, `_gram_dots`), Gauss-Jordan midpoint inverse (`_approx_inv_c`), the `xhat`/`rho`/`residual`/`eta`/`radius`/dual-bounds tail (`_enclosure_tail`) with per-call scratch allocated inside `solve_enclosure_batch` and cleared in `finally:` so no MPFR matrices survive past `_attempt` or `_self_test()`, and `matvec_dots` reusing pre-extracted `(m_lo, m_hi, m_cls)` in `physical_bounds`, while falling back to Python on live context changes, `cancelled`, subclasses/overrides, or exceptional MPFR flags (`FLAGS_BAD`), and matching `evidence['phase']` (`directed-input`, `approximate-inverse-pivot`, `interval-subtract`, `dual-certified`) and `Unresolved` statuses identically.
  - Replace `with self.down / with self.up` in `Arithmetic.point` with direct `G.mpfr(q, precision, context)` (preserving live traps/settings), share one `localcontext(prec=80, ROUND_HALF_EVEN)` across `_attempt`'s rounding loop, move `SMALL_BITS = 1800` into `rational_decimal_kernel.dec` (`evidence=None`, shared with `small_cell_rule.py`, plus direct string surrogate creation above `SMALL_BITS` and clean fallback when `selected.library()` is `None`), avoid `MethodType` allocations and redundant `reserve()` calls in `exact_growth.Arithmetic`, add exact pre-conversion bit-width-checked fast paths preserving `arena.operations` and `_vector()` in `Basis.point`/`flux`/`multiply` (requiring `list`/`tuple` inputs and rejecting `Fraction` elements on `Basis.multiply`'s fast path), and streamline `certification_resources.screen_plan` when `cancel is None` while always sizing singleton witnesses identically regardless of `_with_support`.
- Docs: update `docs/SHARED_ENGINEERING.md` (`compiled_enclosure.py` and `rational_decimal_kernel.SMALL_BITS`).
- Tests & matched single-core ABBA synthetic parity (`20914a3c` / `0.1.0.dev256` vs candidate, `PYTHONHASHSEED=0`, `OPENBLAS/OMP/MKL/NUMEXPR_NUM_THREADS=1`, fresh subprocesses; steady-state per worker on synthetic fixtures, full-run IV2 effect unmeasured):
  - Tests: add `tectonics/tests/integration/test_heat_worker_inner_loop.py` (`dec` threshold/`ATLAS_EXACT_ARITHMETIC=python`/cancel/evidence parity, `_round_bounds` shared-context & signed-zero parity, `exact_growth` and `Basis` parity including pre-conversion bit checks, non-exhausted generators, `Fraction`-element `TypeError` parity, and override/spillover controls, `screen_plan` parity across `_with_support=True/False`, `_COMPILED` 4-signature lock and `_H3`-required import check, `solve_enclosure`/`approximate_inverse`/`physical_bounds` bit-for-bit MPFR+`rc`+flag/trap/`'directed-input'`-phase parity, zero-retained-scratch check, and live-mutation/cancel fallbacks, lazy startup check).
  - Cold-compile cost & worker break-even: across `~8–14` workers per interval, cold `compiled_enclosure` import + `_self_test()` in one fresh worker process (after `_h3_module()` `0.7654 s`) takes `1.5296 s` median (`1.5098 s`, `1.5296 s`, `1.5647 s`; combined H3 + enclosure `2.2950 s`). At `~7.9–8.1 ms/face` steady-state savings on synthetic `declared_grid` faces, break-even is `~190–195` faces (`~3.0 s` baseline worker work) per cold worker process, amortised when `hold()` retains workers across calls.
  - Synthetic ABBA (`declared_grid`, medians of ABBA fresh subprocesses, 100% canonical JSON+hex-bounds+diagnostics SHA-256 parity across all runs):
    - `n=5, shear=3/17` (`450` faces / `375` worker faces, `compiled_heat_support` ON): steady worker loop `6.0979 s -> 3.0738 s` (**`1.98x`**, `-49.6%`); cold full `reconstruct` `9.1646 s -> 7.3468 s` (`1.25x`, `-19.8%`).
    - `n=5, shear=3/17` (`compiled_heat_support` OFF): steady worker loop `6.5305 s -> 3.4175 s` (**`1.91x`**, `-47.7%`); cold full `reconstruct` `8.6733 s -> 7.3455 s` (`1.18x`, `-15.3%`).
    - `n=4, shear=7/19` (`240` faces / `192` worker faces, `compiled_heat_support` ON): steady worker loop `2.7776 s -> 1.2706 s` (**`2.19x`**, `-54.3%`); cold full `reconstruct` `4.0212 s -> 4.3388 s` (`0.93x`, `+7.9%`, illustrating the `~195`-face cold compile+self-test break-even).

## 0.1.0.dev256 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev256` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- Track A (#115 Queue #1 Tranche 2): migrate internal exact-rational hot paths in [`exterior_mesh.py`](tectonics/src/atlas_tectonics/integration/coupling/exterior_mesh.py) and [`differential_mesh.py`](tectonics/src/atlas_tectonics/integration/geometry/differential_mesh.py) to native `gmpy2.mpq` via `selected.library()`, while preserving bit-for-bit canonical JSON/digest parity, pure-`int` `Fraction`/hex outputs at every boundary, `ATLAS_EXACT_ARITHMETIC=python` fallback parity, `WorkBudget` reservations, and cancellation checks:
  - `tectonics/src/atlas_tectonics/integration/coupling/exterior_mesh.py`: fast-path `mpq`, `Fraction`, and `int` in `_enc` and `_encoders` directly to `[hex(numerator), hex(denominator)]` without constructing an intermediate `Fraction` for native GMP results; keep accumulators in `_MPQ_ZERO` (`_face_normal`, `_face_metrics`, `_cell_metrics`, `_area`, `_unmatched_parts`) and pass native vectors into `_assembled`/`_ring3`/`_cleared`/`_signed_face`; compute `_ring3` 2-D monotone convex hull directly in projected `(a0, a1)` axes before lifting surviving hull vertices to 3-D and rotating once to `min(ring)`; add optional `plane` path to `_face_metrics` so `issue` derives the exact face normal directly from projected fan signed area without re-running `_face_normal`; replace hot-loop `<genexpr>`/`zip` allocations and decode hex records directly to `mpq` inside `_signed_face`. Diagnostic `_OVERLAP_OWNER` and substituted `_closure_fails` oracles still convert to Python `int` and `reduced_fraction`.
  - `tectonics/src/atlas_tectonics/integration/geometry/differential_mesh.py`: fast-path singleton cells and run multi-piece `_aggregated` moment sums in native `mpq`; run `_aggregated`'s strict star-shaped kernel search in native `mpq` via `route._owned_box` / `route._clip` / `route._plane` (passing `reduced_fraction` coefficients because `exact_gmp._plane` requires `int`/`Fraction` for `V._bits`) / `E._cell_metrics(..., route)` inside `B._ChildArena` (settling kept kernel centres via `native.settle_retained` and leaving fallback parity intact when `route is None`); decode face vertices directly via `W._decode_mpq` against existing `boxes`/`radials` tables in `_build_differential_mesh` face classification without allocating duplicate box/radial caches. `_support_cells` retains its per-component `NATIVE_RETAINED` settle-to-`Fraction` boundary.
- Docs: update `docs/SHARED_ENGINEERING.md` (`exterior_mesh` and `differential_mesh` `gmpy2.mpq` hot paths, `_enc`, `_support_cells`, and diagnostic/oracle boundaries).
- Tests & single-core ABBA `MEASURED` comparison against `23b1eecd` (`threadpool_limits(1)`, `OPENBLAS/OMP/MKL/NUMEXPR_NUM_THREADS=1`, `PYTHONHASHSEED=0`, `compiled_clip` installed; synthetic ABBA fixtures only, whole-IV2 wall-time impact and peak physical RAM remain unmeasured):
  - Tests: add `tectonics/tests/integration/test_mesh_mpq_migration.py` (cross-backend `gmpy2` vs `ATLAS_EXACT_ARITHMETIC=python` bit-for-bit parity on `_assemble`/`_aggregate_cells` including strict kernel search and `build_differential_mesh` covering `cartesian`/`radial-facet`/`differential-component-interface` faces, zero `mpq`/`mpz` boundary leaks including `_OVERLAP_OWNER` and `_closure_fails`, `_face_normal`/`_ring3`/`_face_metrics`/`_cell_metrics`/`_cleared`/`_signed_face` edge cases, empty-kernel `VolumeError`, `route=None` / `B._resident() is B` / `selected.library() is None` fallback equivalence, and tight-`WorkBudget` zero-leak refusals).
  - Synthetic 504-candidate -> 252-aggregated-cell (`3,924` faces, 240-bit oblique cuts + 36 L-shaped star-kernel cells) `_assemble` + `_aggregate_cells` fixture: median `2.1013 s` (`23b1eecd`) -> `1.7563 s` (`1.20x` speedup, `gmpy2`), `WorkBudget` `peak_reserved_bytes = 71,589,476` unchanged, exact digest parity across all `gmpy2` and `python` (`3.6285 -> 3.3633 s`) runs.
  - Synthetic `build_differential_mesh` fixture (`8` collar + `27` oblique-cut exterior supports, `thermal_subdivisions=2`, `34` cells, `443` faces): median `0.3743 s` (`23b1eecd`) -> `0.2789 s` (`1.34x` speedup, `gmpy2`), `WorkBudget` `peak_reserved_bytes = 10,439,890` unchanged, exact `geometry_id` parity across all `gmpy2` and `python` (`0.4331 -> 0.3212 s`) runs.

## 0.1.0.dev255 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev255` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #91 (ruling #9642): a resume keeps every saved unit however the earlier producer stopped (`tools/runs/iv1_chain.py`):
  - `partial_stop_reason` is still recorded in the journal (`resume.partial_unit_ineligible`) but no longer drops kept queries, moves the completed heat faces aside or withholds Root's resumed measurements; each saved unit is checked against its own inputs when read.
  - Queries, heat faces and Root measurements still go aside across a differing resume key or torn output (their keys bind no package, profile or environment), and queries and heat faces on an explicit redo: `keep_query_leftovers` false, or a package change whose record does not keep them.
  - `brand_resume` counts kept queries and heat faces when an interval producer is still to run, whichever step reruns first (step 5 takes them even after a rerun from step 1); a heat folder left after the last producer, or by a resume that reuses every step, is not recorded as taken.
  - `tests/test_iv1_chain_resume.py`: an unreadable receipt keeps and brands (step 5, and Root measurements), a rerun from step 1 that takes kept saves is branded, a heat folder left after the last producer or when every step is reused is not counted, and a differing resume key moves them aside.

## 0.1.0.dev254 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev254` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #115 `small_cell_rule` `gmpy2.mpq` + `CarrySum` hot-path fix (`tectonics/src/atlas_tectonics/_private/integration/heat/small_cell_rule.py`), removing the `mpq -> Fraction -> mpq` round trip and running `shares()` and `apply()` in native `gmpy2.mpq` with thresholded `CarrySum`, targeting the `aiv346-profile` IV2 stack evidence where `small_cell_rule.shares` appeared in `144` main-thread profile samples (a sampling estimate of `~29 s` serial wall time rather than a direct stage timer) before `reconstruct_faces` entry:
  - Fast-path `_mpq_converter(mpq)` for `mpq` (eliminating `mpq -> int -> Fraction -> mpq` round-tripping on `low_geometry_kernel` conductances and weights), `int`, `float`, `Decimal` (via `mpq(*value.as_integer_ratio())`), and pure-`int` `Fraction`; fast-path `_q` for pure-`int` `Fraction`; share backend dispatch via `_exact_ops(gmp)`.
  - Update `shares()` to accumulate cell conductances directly in `mpq` up to `_CARRY_THRESHOLD = 48` terms and promote past 48 terms (and unconditionally on `ATLAS_EXACT_ARITHMETIC=python`) to `CarrySum(zero, check=poll)`, resolved lazily and written back to `conductance[i]` via `_resolve_sum` in `share_of(i)` (avoiding `CarrySum` balanced-`gcd` overhead at `~18` faces/cell while using balanced summation past 48 terms to change the sequence of additions and reduce cumulative work on large operands), and fast-path 1- and 2-owner face share minimums without generator allocation.
  - Migrate `apply()` to `gmpy2.mpq` (preserving `ATLAS_EXACT_ARITHMETIC=python` `Fraction` + `CarrySum` fallback), caching lazy `capacity` and `boundary` conversions per call, hoisting `one_minus_phi`, using `CarrySum` past `_CARRY_THRESHOLD = 48` weights/incident faces (and unconditionally on Python fallback), and rounding via `Decimal(int(val.numerator))/Decimal(int(val.denominator))` at or below `SMALL_BITS = 1800` and `rational_decimal_kernel.dec(..., _gmp=gmp)` above `SMALL_BITS`.
- `MEASURED` single-core matched ABBA timings on synthetic fixtures only (`40b24c9b` vs `0.1.0.dev254`, `OPENBLAS/OMP/MKL/NUMEXPR_NUM_THREADS=1`, `PYTHONHASHSEED=0`, isolated subprocesses, synthetic IV2-scale fixtures only; whole-IV2 speedup and peak RAM remain unmeasured; 100% SHA-256 output digest parity across all branches):
  - Synthetic uniform IV2-scale (`1,230` cells, `11,162` non-power + `1,000` power faces, `384`-bit `gmpy2.mpq` conductances, ~18 faces/cell): `shares` `0.1034 s -> 0.0867 s` (`1.19x`), `apply` `0.9529 s -> 0.5187 s` (`1.84x`), combined `1.0563 s -> 0.6054 s` (`1.74x`).
  - Synthetic skewed high-degree IV2-scale (`1,230` cells: `1,200` collar + `30` exterior cells at ~132 faces/cell, `11,162` non-power + `1,000` power faces, `800`-bit `gmpy2.mpq` conductances): `shares` `0.3004 s -> 0.2336 s` (`1.29x`), `apply` `17.0312 s -> 5.1493 s` (`3.31x`), combined `17.3316 s -> 5.3829 s` (`3.22x`).
- Docs: update `docs/SHARED_ENGINEERING.md` (`small_cell_rule` in migrated `gmpy2.mpq` hot paths).
- Tests: add `tectonics/tests/integration/test_small_cell_rule.py` (all branches `no_fit`/`blended`/`cut`/`phi==1`/prescribed-power/`size==0`, high-degree `>48` `CarrySum` parity, `>SMALL_BITS` `dec` + non-default rounding/clamp, `mpq`/`Fraction`/`mpz`-backed `Fraction`/`Decimal`/`int`/`float` parity without `mpz` leaks, `shares`/`CarrySum`/`apply`/`dec` cancellation, negative controls, and fresh-subprocess `gmpy2` vs `ATLAS_EXACT_ARITHMETIC=python` bit-for-bit parity).

## 0.1.0.dev253 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev253` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #115 L44 Selective Bounds Reader — primary gain is **memory (`-1.80 GiB` OS Peak Working Set, cold included)** rather than time (`2.55 s` cold vs `2.74–2.91 s` `json.loads`, `0.59–0.62 s` warm), directly targeting the bounds-decode working-set spike on large saved bounds (follow-up IV2 run to confirm full-interval impact) (`tectonics/src/atlas_tectonics/_private/codecs/compact_restart_patch.py`, `tectonics/src/atlas_tectonics/_private/integration/geometry/live_spatial_patch.py`, `tectonics/src/atlas_tectonics/integration/geometry/differential_mesh.py`):
  - Preserve `compact_restart_patch.member_spans`'s early-exit contract on trusted program-issued JSON object bytes using `_scan_json_object` with a lazy `@njit(cache=False)` fast path (`_compiled_scanner`, preserving clean plain-import worker startup) and identical pure-Python fallback, plus `_JIT_MIN_BYTES = 1_048_576` (`1 MiB`) so blobs below `1 MiB` run in pure Python without importing `numba` or paying JIT compile overhead.
  - Match requested keys directly against raw UTF-8 key bytes inside the scanner (decoding an escaped top-level key via `json.loads` only when `\` appears in its key span and resolving its `wanted_idx` lookup inside the `selective-bounds-key-decode` lease so the temporary `str` is freed before lease exit), store only the requested key spans (no unselected key table or `seen` set), stop scanning immediately once all requested keys finish without reading trailing bytes or EOF, require contiguous 1-D single-byte buffers in `_byte_view` (`TypeError` on strided/non-contiguous views), and reserve `WorkBudget` before allocating working arrays or decoding escaped keys/selected slices (`selective-bounds-scan`, `selective-bounds-key-decode`, `selective-bounds-span-copy`, `selective-bounds-decode`).
  - Expose `LIVE_SPATIAL.holder_members` (refusing packed compact holders) and wire `differential_mesh._build_differential_mesh` for bytes-held `SpatialALEBounds` (both `endpoint='end'` and `endpoint='start'`) to decode only the required 9 keys via `read_object_members` without deserialising `physical_measure_receipts`, passing `budget=budget` in `_booked_end_volumes`. (Invoked in the parent process only during mesh/bounds/closure reads; heat workers do not call the scanner.)
- Measured single-core comparison on read-only `aiv343` 406 MB saved `SpatialALEBounds` frame (`406,014,998` bytes uncompressed JSON, `372,012,651` bytes in `physical_measure_receipts`, 45 top-level keys; `threadpool_limits(1)`, `OMP_NUM_THREADS=1`, `NUMBA_NUM_THREADS=1`), decoding the 9 `differential_mesh` `END` keys via `LIVE_SPATIAL.holder_members` vs `json.loads` (100% parity verified on all 9 `END` and 9 `START` keys):
  - Raw-isolated OS Peak WS run (direct raw-bytes load without `byte_frames.read` join spike): `holder_members` **cold** OS Peak WS `697.00 MiB` (`+218.07 MiB` over `478.93 MiB` baseline; `2.5535 s`), **warm** (pre-compiled `@njit` in separate fresh process) OS Peak WS `687.00 MiB` (`+133.58 MiB` over `553.42 MiB` baseline; `0.6242 s`), vs `json.loads` OS Peak WS `2,530.42 MiB` (`+2,126.28 MiB` over `404.14 MiB` baseline; `2.7445 s`) — `-1,833.42 MiB` cold / `-1,843.42 MiB` (`-1.80 GiB`) warm OS Peak WS.
  - `byte_frames.read`-loaded run (fresh process): `holder_members` **cold** WS `659.30 MiB` (`+169.39 MiB` over `489.91 MiB` post-read WS; `2.5518 s`, first call including `@njit` compile), **warm** WS `651.48 MiB` (`+76.88 MiB` over `574.60 MiB` between-calls WS; `WorkBudget` peak `518.46 MiB`, `0` leaked bytes; `0.5885 s`, second call in same process), vs `json.loads` OS Peak WS `2,616.00 MiB` / WS `2,221.45 MiB` (1st call, `2.9132 s`) and OS Peak WS `2,616.72 MiB` (2nd call, `2.7973 s`).
- Docs: update `docs/SHARED_ENGINEERING.md` (`member_spans`, `read_object_members`, `holder_members`).
- Tests: add `tectonics/tests/integration/test_selective_bounds_reader.py` (early-exit stopping before trailing/corrupt bytes, `@njit` vs Python parity, `< 1 MiB` threshold skipping `numba` import and `>= 1 MiB` invoking `_compiled_scanner`, missing-`numba` / `DISABLE_JIT` fallback parity, strided/non-contiguous `memoryview` `TypeError`, escaped/surrogate-pair keys, nesting >64, chunked cancellation, `SpatialALEBounds` `build_differential_mesh` `end`/`start` 9-key parity without `record()` or `json.loads` on `physical_measure_receipts`, malformed-before-exit and `NaN`/`Infinity` rejections, tight-`WorkBudget` zero-leak refusals, and successive long escaped unrequested keys under a single-key `WorkBudget`).

## 0.1.0.dev252 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev252` (`tectonics/pyproject.toml`; `atlas-shared[storage]==0.1.35` unchanged).
- #91 Slice B Heat Finish Sub-Phase Saves (`tectonics/src/atlas_tectonics/_private/integration/heat/predictor_saves.py`, `finish_kernel_owned.py`, `forward_kernel.py`, `tools/runs/iv1_chain.py`):
  - Persist and restore FINISH sub-phases (`correction` -> `guard` on closed source-free domains -> `issue`) in `completed-heat/` (`ATLAS_HEAT_FACES_DIR`), keyed solely by `sha256(call_id)` (`{key}.heat-finish-correction.json`, `{key}.heat-finish-guard.json`, `{key}.heat-finish.json`) with exact `door` hex rationals, IEEE-754 hex floats, and streamed sealed JSON bytes; projection and publication remain live and `finish_taken`/`finish_written` are tracked separately from `predictor_saves.taken`.
  - Restore complete `issue` (`{key}.heat-finish.json`) at the earliest point in `forward_kernel._run` (via shared `finish_kernel_owned._restore_issue` and `_forward_info`) before geometry/order preparation, predictor `low`/`low-high` decode/booking, or missing-predictor solves, keeping `correction`/`guard` sub-phase resume paths distinct and returning the sealed result as saved under the save-game trust boundary (#9642) while running live projection and publication.
  - Report complete-`issue` bypass honestly in `f13_paths[*].predictor_saves` (`taken=[]`, `finish_taken=['issue']`) and `observe('finish-conservative-ledger')`, and accept `finish_taken == ['issue']` (with empty `taken`) alongside `taken == ['low-high']` in `iv1_chain.check_pool` when the pool reports zero live calls.
  - Omit `residual` from `correction` and `guard` saves and recompute it from fresh `(low_energy, low_faces, load)` inputs on restore (`_recompute_residual`), so `issue`'s exact conservation and hull checks verify restored `correction`/`guard` outputs against the fresh ledger (guard `certificate`/`theta` stay record-only).
  - Reuse `predictor_saves`'s shared `_read_json`/`_save_stream` (`SP.plain_path`, `SP.atomic_write`, `WriteCost`, sequential two-step `METER.burst` + `issuer_resources.json_cost`, `ExitStack`, `meter.failed`, and `notes`) with `finish_held` retained-graph reservations and zero new integrity check (`tools/verification-checks.json` unchanged).
- Docs: update `docs/SHARED_ENGINEERING.md` (`Saves.take_finish`, `Saves.save_finish`, `finish_held`, `finish_kernel_owned`, earliest `issue` bypass, `iv1_chain.check_pool`, recomputed `residual`).
- Tests: add `tectonics/tests/integration/test_heat_finish_saves.py` (with relative imports so discovery works from both repo root and `tectonics/`, covering closed-mode `complete`/`bisect`/`fct`/`theta_zero` & open-boundary stop/resume parity with poisoned skipped stages, overflow `inf` float and contraction round-trip, tampered `correction`/`guard` rejection against fresh recomputed `residual`, corrupt/truncated/unexpected-`residual`/symlink/unreadable/budget refusals, streamed-write error & cancel cleanup, active `METER.burst` two-step tracking, genuine `native_issuer.advance` complete-`issue` earliest bypass with all geometry/order/predictor/finish paths poisoned and honest `f13_paths` / stage reporting, and distinct `correction` sub-phase threading), and update `tests/test_check_pool_restored.py` (`finish_taken=['issue']` acceptance, mixed pair/issue step, `JoinedRestore` issue bypass, and negative controls).

## 0.1.0.dev251 - 2026-12-11

- Bump `atlas-shared` to `0.1.35` (`shared/pyproject.toml`) and `atlas-tectonics` to `0.1.0.dev251` with `atlas-shared[storage]==0.1.35` (`tectonics/pyproject.toml`).
- #115 Queue #2 Cold IV2 Planner (`shared/src/atlas_shared/execution/schedule.py`, `tectonics/src/atlas_tectonics/integration/parallel/selection.py`):
  - Cold worker RAM admission and per-worker kept-RSS credit (`_Automatic._resources`, `_kept_rss`): bound cold `memory` fallback at `max(policy.child_bytes + (128 << 20), wall peak)` (`448 MiB` for `child_bytes=320 MiB`, above `aiv343` measured max `peak_child_rss` of `175 MiB` IV1 / `378 MiB` IV2 across all `592` batches) while keeping `one = policy.child_bytes + D.CHILD_BASELINE` for `budget`; credit resident bytes from live `shared.kept` workers (reading live `_owned` processes with narrowed `psutil.NoSuchProcess`/`AccessDenied` handling, returning `0` when `exited`/`cancelled` or `_owned` is empty, falling back to `.rss` only when `_owned` is absent on simple mocks), clamped per worker as `sum(min(rss, peak) for rss in kept_rss[:n])`, capped by `chosen['memory_bytes'] + RG.RESERVE_BYTES` in non-manual mode, and subtracting `parent_peaks` growth before clamping at zero under `RG.under_guard`.
  - Keep warm workers only across CPU-only deferrals (`_Automatic._resources`, `_Rolling._open`): when the CPU gate refuses, also check `_memory_fits(1)` on the same sample so a concurrent RAM shortage reports `'memory'` and retires idle kept workers via `shared.admit_workers(0)`, retaining warm workers only on true CPU-only deferrals.
  - Zero-prefix moving-interface pricing and complementary-cut accounting (`_Observer._integrator`, `_RollingInterfaces`, `Schedule._price_member`): classify `isinstance(measured, dict) and measured.get('rule') == 'exact-zero-area-from-complementary-moving-cuts'` as integrator work; set `_RollingInterfaces.adoption = 0.0` and offer `0.0` prefix in `_fill`; when `adoption == 0.0` (parent adopts 100% of every shipped item rather than only the integrator share `s`), compute `avoided = expected + shortcut_pref` instead of dividing by `s`.
  - Forward lookahead packing, tail-sight hunger, micro-batch deferral, and faster initial deferrals (`Schedule`): update `BACKOFF = 4`, `DEFER = 5.0`, `DEFER_MAX = 30.0`, `DEFERRALS = 48`; keep `target` sight behind the last held batch in `hungry()` using an O(1) `_tail_sight` cache (`_tail_sight_seconds()`, preserving `_tail_sight` in `reached()` while later held entries remain so multi-member held batches never rescan `reversed(self.ahead)`); pack zero-wait spans ahead of still-running batches in `_choose` (bounded by `gates`) and defer sub-threshold micro-batches while lookahead can grow (`_cutoff() is not None and _beyond() > 0 and len(ahead) < _full_window`).
  - Cumulative wall screening shutoff after warm-up (`_RollingWalls.offer`): disable `_screen` only once `screen['screened'] >= 512` and cumulative `screen['seconds'] >= screen['saved']`.
- Docs: update `docs/SHARED_ENGINEERING.md` (`Schedule` row).
- Tests & synthetic in-memory trace-driven A/B replay (`PROJECTED` whole-interval cold IV2 gains remain gated on `#62`; synthetic replay below is in-memory only, `PYTHONHASHSEED=0`, single-core):
  - Tests: update `tectonics/tests/integration/test_schedule_parent_reasons.py` (including `ColdPlannerTests` per-worker RSS cap, `_kept_rss` lifecycle/empty `_owned`, `_tail_sight` hand-back hole preservation, complementary cuts, and forward packing/micro-batch deferral), `tectonics/tests/integration/test_wall_screen_cache.py`, and `tectonics/tests/integration/geometry/test_endpoint_lookahead.py`.
  - Interfaces (`600` synthetic `aiv343`-like contacts, cold start with `2` kept wall workers @ `280 MiB`, `295 MiB` wall peak, `3600 MiB` free RAM, 1st-probe CPU spike): `22 -> 30` batches (`264 -> 355` jobs, `239 -> 325` adopted), `kept_killed_on_cpu` `True -> False`, `session deferred` `22 -> 0`, `parent_serial_s` `230.290 -> 165.526 s` (`100%` output parity).
  - Walls (`640` screens, `64` undecided then `576` decided): disabled at `64` (`off=True, decided=0, saved=0.0 s`) -> active across `640` (`off=False, decided=576, saved=288.0 s, seconds=0.640 s`).
  - Endpoints (`120` supports, 2 initial CPU deferrals): `12 -> 14` batches (`75 -> 88` jobs), `session deferred` `[23, 46.0 s] -> [8, 16.0 s]`, `parent_serial_s` `98.1 -> 76.1 s` (`100%` output parity).

## 0.1.0.dev250 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev250` (`tectonics/pyproject.toml`; no `atlas-shared` change).
- #115 Item #2 Heat Finish Cheaper-Serial (`Arm A`): reduce per-cell, per-bisection, `WorkBudget` resize, MPFR context, and JSON seal overhead across heat finish while preserving exact `result_id` and output parity, `WorkBudget` reservations, cancellation polls, and closed-guard tick hooks:
  - `tectonics/src/atlas_tectonics/_private/integration/heat/finish_entry_arithmetic.py`, `correction_owned.py`, & `gmp_resources.py`: share `gmp_resources.growth_bits` between `operation_growth` and `_Arithmetic.op`; replace per-lookup `WorkBudget` resize churn with a monotonic `_getter_reserved` envelope and a single O(1) last-size cache (`_last_getter_size`/`_last_getter_envelope`, released on `settle`), skip `RationalShape` allocations on internal `_bits` lookups via `_shape_bits` / `_fast_shape`, fast-path installed `native_slot_bytes` and cached `_fixed_peak`, coalesce same-denominator tree terms in `_tree`, and reuse shared `shape`, `_charge_with_bits`, and `_put_charged`.
  - `tectonics/src/atlas_tectonics/_private/integration/heat/finish_arithmetic.py` & `closed_owned.py`: inline direct MPFR interval ops in `quadratic_nonincrease` (dropping per-term `Arithmetic.point`/`add`/`mul` wrappers), reuse prebuilt `(delta, sigma, inv_2c)` factors, hoist per-cell `inv_2c` (stored with its metadata inside the admitted array, `+128 B/cell`) and `c*bounds` precomputations out of bisection, cache `state(theta)` / `states` for endpoint reuse, and avoid duplicate `_bits(inv_q)` / `WorkBudget` charges. Note: short-circuiting `certificate(..., states=None)` on `passed=False` returns before subsequent public/temperature `_quadratic` calls run (skipping any exact-fallback bit-limit refusal at an already-failing `theta` while preserving the identical `passed` verdict).
  - `tectonics/src/atlas_tectonics/_private/integration/heat/finish_issue_owned.py`: stream canonical JSON bytes (accepting `str` subclasses in `emit_key`) and compute the SHA-256 `result_id` preimage in one pass via `_seal_record` (omitting the trailing comma when `result_id` sorts first so the preimage stays valid canonical JSON), fuse `load` / `loaded_residual` / `hull`, and sum exterior faces with `CarrySum`.
- Docs: update `docs/SHARED_ENGINEERING.md` with the monotonic getter envelope (`_getter_reserved`, released on `settle`).
- Tests & single-core A/B `MEASURED` parity (exact `result_id` parity; whole-interval impact remains open for `#62`): add `tectonics/tests/integration/test_heat_finish_serial.py`; `3.13x` `theta=1` & `12.00x` bisect on 1/10-scale (`n=123, nf=2,821`); `2.88x` `theta=1` & `5.26 s` bisect on IV2-scale (`n=1,230, nf=28,214`).

## 0.1.0.dev249 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev249` (`tectonics/pyproject.toml`; no `atlas-shared` change).
- #115 Queue #1 Tranche 1: end-to-end `gmpy2.mpq` migration of runtime step-loop exact-rational hot paths, keeping values in native `mpq` across bulk computation and converting once at boundaries (preserving exact bit-for-bit results and `ATLAS_EXACT_ARITHMETIC=python` fallback):
  - `tectonics/src/atlas_tectonics/integration/coupling/regional_inventory.py`: cache `_MPQ` from `selected.library()` and size `gmpy2.mpq` in `_width()` identically to `Fraction` so `WorkBudget` reservations match bit-for-bit.
  - `tectonics/src/atlas_tectonics/integration/heat/mimetic_heat.py`: extend `_q(..., exact=Q)`, `_vector(..., exact=Q)`, and `_dot(..., zero=Q(0))`; fast-path `Fraction`, `gmpy2.mpq`, and `int` in `_enc()`; execute `MimeticGeometry.__init__`/`from_compact` (`_append_compact_face`, `_append_compact_cell`, shared `_pack_cell`), `PreparedMimeticHeat3D.__init__` (`gamma`), and `PreparedMimeticHeat3D._issue` natively in `mpq`, converting once via `reduced_fraction` at `_admitted_moment_fails` and `self._cells` (never leaking `gmpy2.mpz` into `Fraction` or `Decimal`) and exiting `_issue` via `_enc()`.
  - `tectonics/src/atlas_tectonics/_private/integration/heat/low_geometry_kernel.py`: run `prepare_geometry` in `G.mpq` when available (else `Fraction`, fixing the `G is None` fallback) and keep `ledger` native in `mpq` (including `power` faces and avoiding re-boxing `mpq` `conductance`), converting once via `reduced_fraction`.
  - `tectonics/src/atlas_tectonics/integration/coupling/spatial_transport.py`: keep module constants `COMPONENTWISE_BACKWARD_ERROR` and `_FLOOR` as `Fraction` and coerce on entry; run `PreparedSpatialTransport.__init__` and `advance` (32-iteration refinement loop, GCL/projection, `tree_sum`, and backward error) natively in `mpq` while preserving `ST.tree_sum` and `_cancel` hooks; handle `_MPQ` in `_exact_bits()`.
  - `tectonics/src/atlas_tectonics/_private/integration/heat/joined_consumer.py` (`finish`): run projection `tree_sum`, `CarrySum`, `volume`, `fields`, and `collar_deltas` natively in `mpq`; exit via `_ExactRationalPair(int(v.numerator), int(v.denominator))`, `O._enc`, and `O._project`.
  - `tectonics/src/atlas_tectonics/integration/coupling/spatial_owner.py` (`finish`): run `projection`, `tree_sum`, `CarrySum`, `volume`, and `fields` natively in `mpq`, hoisting `heat.array(...)` lookups out of the cell loop and exiting via `_enc`.
  - `tectonics/src/atlas_tectonics/integration/coupling/spatial_reservoir.py` (`_prepare_live`): accept `_MPQ` natively in `physical_stocks` and `_q(..., q_type)` so joined transport stocks stay in `mpq` end-to-end without `Q(mpq)` round-tripping.
- Docs: update `docs/SHARED_ENGINEERING.md` with the end-to-end `gmpy2.mpq` hot-path convention and the explicit rationale for retained Python `Fraction` boundaries (`ATLAS_EXACT_ARITHMETIC=python` fallback, `SMALL_BITS=1800` Decimal division threshold, and one-time `MimeticGeometry._cells` setup boundary).
- Tests & single-core A/B `MEASURED` parity (`ATLAS_EXACT_ARITHMETIC=python` vs `gmpy2` on the three stated workloads, including full boundary decode/encode conversions, pinned to 1 thread, peak RSS `128.1 MB` / `128.3 MB`, exact digest parity; Python-backend parity for the migrated branches is verified by `test_mpq_hot_paths` as the wider GMP heat suites require `gmpy2`; whole-interval impact remains open for `#62`): add `tectonics/tests/integration/test_mpq_hot_paths.py`; 120-cell 256-bit `PreparedSpatialTransport` `126.82 -> 58.04 ms` (`2.19x`), 64-cell sheared `MimeticGeometry` + `low_geometry_kernel` `33.75 -> 28.87 ms` (`1.17x`, measured before the single-conversion normal fix), 250-cell 12-field `joined_consumer.finish` (`CellSink`) `280.01 -> 219.59 ms` (`1.28x`).

## 0.1.0.dev248 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev248`.
- #91 Slice 2 fix: the heat's LOW and LOW+HIGH predictor saves (`predictor_saves.save`) stream their JSON to the
  file a megabyte at a time (`door.write_view`, the same bytes as `json.dumps` of `door._view`) and call the heat's
  guard after each chunk. In the live Root to IV1 resume test (dev246, IV1 at R = 100 m) the whole-text save of a
  454 MB LOW file held the process for about 14 s with no process-meter reading; the next reading stood 405 MB above
  its reservation (allowed 268 MB) and the heat stopped. A guard refusal during a save now stops the heat as
  elsewhere, as does a refusal of the meter itself in a booking or in making the views; a budget's refused booking or
  a disk error is still only noted. Energies are streamed one at a time too.
- #91 Slice 2 fix: `predictor_saves.take` reads a saved file and then decodes it as two declared metered steps, one
  after the other (`process_meter.burst`, as `geometry_inventory` does for its single `json.loads`), so the decode
  step's closing reading brings the lease to what the process keeps; the read step closes first, so its bytes are counted
  before the parse's step begins, and the heat's guard runs through `json_cost`'s scan. The step is booked from `issuer_resources.json_cost` of the text
  (its decode peak plus its retained parse, about 3.5 times the text; the former 35 times could exceed the whole
  ceiling for a LOW+HIGH file). The second live resume (dev248) stopped in `prepare-issued-metric-low`: after taking
  the 454 MB LOW file the process stood 738 MB above its last reading against 560 MB allowed (the views' booking and
  the margin). On a synthetic 1M-entry probe a take kept 1.9 times `held()` (725 MB), under its 1,675 MB booking.
- #91 chain check: `iv1_chain.check_pool` accounts faces a resumed heat call took from its save (`saved_faces`).
  The third live resume sealed IV1 (`SEALED_INTERVAL_AWAITING_READER`; LOW taken, 11,386 of 11,486 faces taken
  from the saved faces, 100 computed) and the chain then stopped on "pool collected fewer faces than it was given".
  The pool's totals now count `saved_faces` (`functionals_parallel`), so evicted calls stay accounted; an earlier
  receipt's are summed from its calls only when every call was kept. Every call's faces must be its collected and
  saved faces (integers), kept calls must agree with the totals, and a call taken whole from its save passes the
  shared call checks and shows no worker and nothing collected.
- Tests: the streamed file equals the whole text at chunk sizes 1, 7 and 1 MiB; the guard runs through a save, and
  its refusal, or one inside making the views, stops it with nothing written and nothing left booked; each energy is
  its own piece; under an open meter a take is two bursts, one at a time, that leave none behind, also when it fails, and a meter
  that has failed makes a refused booking stop a save.

## 0.1.0.dev247 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev247` (`tectonics/pyproject.toml`).
- #124: multi-generation heterogeneous `PASS` continuation and per-`producer_journal_sha256` lineage validation in `tools/runs/iv1_chain.py`:
  - Replace the 2-way (`origin` vs current package) lookup in `MixedRestart.expected_proof` and the single-default check in `Chain.retained_checks()` with a shared, per-step-memoized lineage resolver (`Chain.expected_proof`, `Chain._resolve_producer_node`) that resolves every step hop-by-hop through verified `reused_from` and `resume.from` / `resume.mixed.origin` links (carrying output-match, step-presence, explicit `producer_journal_sha256`, and branding checks across every intermediate hop), preserves `producer_journal_sha256` across ordinary `Chain.reuse()` hops (while handling pre-fix journals that recorded only `reused_from`), and routes prior-package interval producers through `P-6` even when `package_change` is `None` (`Chain._step_uses_prior_package`).
  - Fail closed on missing, relative, reparse-point, or hash-mismatched ancestor journals (while allowing clean ordinary absolute cross-home ancestors for `--target-home`), unknown/malformed/lying `producer_journal_sha256` or `reused_from` pins across any hop, colliding normalized output paths with differing digests, mismatched step outputs at any hop, and unbranded intermediate/holding or heterogeneous lineages (`not_scientifically_permissible`).
- Tests: update `tests/test_iv1_chain_resume.py` (`test_continuation_negative_controls_and_strict_reuse` same-package 2 -> 3 continuation of a heterogeneous 2-generation `PASS` journal, `test_s3_s4_recovery_and_tamper_refusals` avoiding in-place overwrite of an ancestor journal referenced by `reused_from`) and add `test_three_generation_heterogeneous_continuation_and_negative_controls` (`v1` Steps 1–8 + `v2` Steps 9–12 -> `v3` Steps 13–16 `PASS`, same-package `v3` `3 -> 4`, `MixedRestart.expected_proof` 3-generation lookup, and negative controls).

## 0.1.0.dev246 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev246`.
- #91 Slice 2c regression (requested in review): `test_heat_kept_queries_dropped_still_asks_the_classifier`. With
  `keeps_queries` false and `keeps_heat_faces` true, the stopped producer is still classified, and an unreadable
  producer receipt (malformed `run.json`) moves the earlier heat save aside. Fails on the pre-dev239 condition, which looked at `keeps_queries` alone.
- Docs: the IV1 and IV2 end thermal mesh figures (58.67%, 55.63%) are the volume error as a share of the allowed
  bound, not "of its width".
- #91 Slice 3 parts 2 (pressure/force) and 3 (transport) are parked. Their measured IV2 stage times were 83.6 s and
  89.1 s. Unpark when either step exceeds 10 minutes at a supported world size.

## 0.1.0.dev245 - 2026-12-11

- Bump `atlas-shared` to `0.1.34` (`shared/pyproject.toml`) and `atlas-tectonics` to `0.1.0.dev245` with
  `atlas-shared[storage]==0.1.34` (`tectonics/pyproject.toml`).
- #68 Wave 3B (`budgets.py` + `exact_gmp.py` fast paths; exact rational outputs, `WorkBudget` totals, and failure
  tracebacks unchanged):
  - `shared/src/atlas_shared/execution/budgets.py`: fast-path single-budget no-parent `_admit_budgets` and `_release`
    directly under `node._lock` (sharing `_charge_node` and preserving multi-budget `_BudgetLocks` order, `_scope`,
    and nonblocking GC finalizer queueing); replace `@contextmanager` in `reserve_budgets()` with `__slots__`
    `_BudgetReservation` (with single-shot `__enter__` guard and `__call__` decorator support; updated
    `partition_routing_patch._guard_charges` to read `_charged`/`_count`); update
    `_GrowingLease.add()` in-place without `dict(self.charges)` copies while preserving atomic rollback on
    `MemoryLimitError` and mid-write failures across existing and new keys.
  - `tectonics/src/atlas_tectonics/integration/geometry/exact_gmp.py`: replace `@contextmanager` `_work()` with
    `__slots__` `_Work` (`__enter__ = _work` preserving `_work` traceback locals `bits`, `pairs` via
    `budget.reserve`); flatten `_row()`, `_cut()`, `_volume()`, and `_all_beyond`/`_all_within` (`_all_side`) to
    avoid generator/dict allocations on non-straddling polyhedra, `face[1:] + face[:1]` per-face slicing, and
    `O._minus` generator calls while keeping exact bit-for-bit rationals and `WorkBudget` admissions.
  - Single-core A/B `MEASURED` medians (`814c1114` vs `HEAD`, 9 alternating trials pinned to core 0,
    `OPENBLAS_NUM_THREADS=1`, peak RSS `76.5 -> 76.5 MB`, exact digest/stat parity):
    `_GrowingLease.add` 100k increments `178.45 -> 73.16 ms` (`2.44x`); single-budget `reserve` 50k
    `131.36 -> 61.81 ms` (`2.13x`); multi-budget `reserve_budgets` 20k `91.01 -> 73.58 ms` (`1.24x`);
    `exact_gmp` clip/split/volume workload `283.57 -> 219.58 ms` (`1.29x`).
- Tests: `tectonics/tests/integration/test_wave3b_budgets_gmp.py` and updated `NEW`/`OLD` block in
  `tectonics/tests/integration/test_exact_clip_r4.py`.

## 0.1.0.dev244 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev244` and `atlas-shared` to `0.1.33` (`save_points.FramedLog.read(verify=)`).
- #91 Slice 4, single-boundary validation:
  - `FramedLog.read(binding, key, verify=False)` takes the digests this open handle checked when it scanned or wrote
    the frame: the frame's place, header lengths and binding are still compared, but neither binding nor payload is
    hashed again. The default stays `verify=True`; `read_entry`, which opens the file itself, always verifies, and a
    reopen scans again. The completed-query store's hits on its open query and interface logs read this way, which
    removes two SHA-256 passes per hit.
  - `iv1_chain` checks a grown `.interfaces.log` at restart in one forward pass instead of scanning `[0, was)` and
    then `[0, now)`: a nonzero kept size is a commit boundary exactly when a frame begins there and the frame before
    it ends one commit record earlier. The journal's `grown_query_logs` record is unchanged.
- Tests: `test_save_points.TrustedReadTests` (no hash on a trusted read; another binding still refused);
  `test_iv1_chain_resume.GrownInterfaceLog` (every commit boundary passes; sizes inside a batch, a commit or a frame,
  the whole log or a wrong file size fail; a damaged grown frame fails).

## 0.1.0.dev243 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev243` (`tectonics/pyproject.toml`).
- #91 Slice 3, part 1: the final trace and exact closure are a save game. `PreparedDifferentialIteration.saved_certify`
  certifies through the interval's completed-query store (`EndpointCheckpoints.solution_before/after`): after
  certifying it saves an index (the solution and trace-audit records, the closed graph's size and id) and the graph's
  bytes, index last. A restart of an interval that stopped after this stage reads them and rebuilds the solution
  around this process's own proposal and bounds, without building the final trace (up to 2^19 leaves) or closing the
  graph again; the aiv343 IV1 spent about 92 s here. The key is the iteration, proposal, bounds, spatial and finite
  state ids and the trace settings under the runtime digest, which names no package version (and no ledger
  limits), so a save survives a package change. A request with no save is unfinished work; a save that is there is
  read as written: an index that is not of this request (its schema, binding, sizes or records), a linked file or a
  ledger without room stops the interval rather than being redone. The writer reserves memory for the index before
  making it, bounds it by the reader's limit, counts entries and bytes only for what it writes, and after a process stopped between the two files writes only
  the owed index. The saves sit with the enclosure in the query store, so `keeps_enclosure` keeps or sets aside
  both. Both joined controls take the change through one text edit (`geometry/solution_save_patch`),
  so their derived-text digests change. The run record's `completed_queries.solution` gives the status.
- `differential_trace._hold_audit` and `differential_coupling._hold`: holders of issued bytes, shared by the issue
  and the restore (which so takes the saved bytes without decoding and re-encoding them).
- Tests: `test_interval_solution_saves`, through real store opens under `PYTHONHASHSEED=0` (a restart reads the
  saved solution with equal solution, audit and graph ids; another build resumes it; a bad index or a ledger
  without room stops without certifying; a graph left by a stopped save is not written or counted again; another
  proposal is unfinished work; no store certifies; an unreadable save stops; both joined controls are wired).

## 0.1.0.dev242 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev242` (`tectonics/pyproject.toml`).
- #118: enforce seed `0` in start-gate admission and validate recorded seed evidence in overlap finalisation:
  - `tectonics/src/atlas_tectonics/_private/integration/start_gate.py`: in `admit(...)`, check
    `getattr(flags, 'hash_randomization', None)` is exact `int` `0` and fail closed on malformed `decision`,
    `gate_bytes`, or `available_bytes`, raising `StartGateRefused` on unseeded starts, `-E`/`-I`, missing attributes,
    non-`int`/wrong-value flags, non-dict decisions, or non-positive/non-`int` `gate_bytes` while preserving
    `'limits' not in decision` retained-receipt compatibility and memory-gate checks.
  - `tectonics/src/atlas_tectonics/_private/integration/geometry/overlap_reader.py`: in `validate_finalise(...)`,
    require `type(observation) is dict` for `start_gate` and `memory_before_open_pending` (raising `GateRefused`
    otherwise) and validate each via `memory_validator(observation, observation.get('available_bytes'),
    SimpleNamespace(hash_randomization=observation.get('hash_randomization')))`, keeping `reader_overlap_gate` as the
    sole `atlas_tectonics` import so `tools/runs/iv1_chain.py`'s isolated loader remains intact.
  - `tectonics/tests/integration/test_start_gate_seed.py`: stdlib regression tests covering live `SG.admit`/
    `SG.child_admit` seed/flag subprocesses, `SimpleNamespace` type-confusion and malformed-decision/`gate_bytes`/
    `available_bytes` negative controls, `OR.admitted_before_gate`, `OR.validate_finalise`, `route2_gate._validate`,
    isolated-loader import isolation, and direct/discovery/module test execution.

## 0.1.0.dev241 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev241` (`tectonics/pyproject.toml`).
- #68 Wave 2, tranche 2A-narrow (exact results unchanged):
  - `small_cell_rule.apply` rounds rationals past `SMALL_BITS` (1,800 bits) with GMP through
    `rational_decimal_kernel.dec`, and smaller ones by Decimal division as before; both give the same value and
    flags. Single-core A/B with the threshold: 40 cells of 4,096-bit rows 7.09 -> 3.96 ms; 150 cells of
    ~270 bits 8.68 -> 8.91 ms (without it `dec` there was 0.58x: it pays off only past about 1,850-2,000 bits).
  - `unit_owner_interval_assembly`: owned aggregate contributions are replayed only when an aggregate fails,
    polling cancellation per key as the single pass does (200 cells: 8.49 -> 7.24 ms certified, 8.26 -> 7.44 ms
    failing).
  - `correction_owned`: the limited branch forms `alpha*delta` once per face (200 cells, 450 faces:
    54.75 -> 52.98 ms).
  - `dec` is indexed in `docs/SHARED_ENGINEERING.md`.
- Tests: `test_heat_wave2_narrow` (replay equals a single pass; small and huge rationals round alike with and
  without GMP, with cancellation inside `dec`; a direct FCT-fallback correction; `dec`'s exponent search).

## 0.1.0.dev240 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev240` (`tectonics/pyproject.toml`).
- Docs after the seeded-world IV2 pass (#114): `README.md`, `docs/CURRENT_STATE.md` and the seeded-world section of
  `tectonics/docs/how-it-works/06-physical-integration.md` record that a seeded three-plate world (seed 42,
  R = 100 m) passed Root, IV1 and IV2 independent reopen and adoption, the IV2 pass as a diagnostic run resumed across
  a package change (branded not scientifically permissible), with its end mesh, phase times and heat-worker peaks.
  A two-plate full chain remains unverified.

## 0.1.0.dev239 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev239` (`tectonics/pyproject.toml`).
- #91 Slice 2c: Resume resumes, never redoes. A package-change restart keeps every completed-work family its keeps
  leave out (queries and enclosure, heat faces with the saved predictors, measurements), so nothing is moved aside or
  recomputed because the code changed; `false` in `--keeps-json` (or the issue record) is the explicit discard.
  `chain_restart` takes the default from `iv1_chain.KEPT_BY_DEFAULT`, journaled as the reason. Queries and enclosure
  share the query store, so they are one decision: keeping one and discarding the other is refused. A resume with no
  `keep_query_leftovers` in its config now keeps the stopped step's query entries and completed heat (the key's
  default is true; false still moves them aside); an unclean stop still moves them aside. Only the families the keeps
  name change the staged config (`chain_restart._keeps_config`): `measurements` sets `takes_resumed_measurements`,
  and without a package change `queries`/`enclosure`/`heat_faces` set `keep_query_leftovers`, which there covers both
  the query leftovers and the completed heat, so naming them apart (an omitted one is kept) is refused; `{}` or no
  keeps leave the template's settings. Across a package change `settle()` takes the queries and the completed heat
  from the record's own families, not from that config key, and so also classifies the stop (an unclean stop still
  moves them aside). A package-change continuation still
  takes no resumed measurements (it resumes no producer part way): its issuer writes `keeps_measurements` false, a
  record that leaves it out takes none, and the chain refuses it true whatever its reason. The provenance brand is unchanged. Issue records staged before dev239
  recorded an omitted family as false and are read as that discard: restage to keep.
- `predictor_saves.take` opens the save directly (no `any()` pre-check): a missing folder or file is unfinished
  work, any other error (a linked folder, a refused read) stops; a `views.low` that is not an object is a
  `ValueError`.
- Tests: `test_same_package_keeps_set_the_config_only_when_asked` (no keeps, `{}`, one family, a full or partial
  discard; a split of queries and heat refused);
  `test_interval_mid_stage_reuse_keeps_true_vs_false_across_version_bump` resumes mid-step with no keeps
  named and reuses the queries, interfaces and heat faces, then discards explicitly; `test_cli_boundary_and_refusals`
  stages every family kept when the keeps name one; `tests/test_check_pool_restored.py` (keeps default and the
  one query-store decision); `test_heat_predictor_saves.py` (no folder is unfinished; a non-object LOW view stops).

## 0.1.0.dev238 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev238` (`tectonics/pyproject.toml`).
- #91 Slice 2b, a save game (rulings of 11 Dec): a restart of a heat call takes its saved LOW and HIGH pair
  first (else LOW) from the save folder the restart selected, so a call whose pair was committed runs only FINISH and
  what follows it. `predictor_saves.open_saves(identity)` names a save by its call identity alone (no execution,
  runtime or hash-seed key: the saved views are exact), and a save is plain JSON
  written whole (`atomic_write`) and read back as it is, with no sha256 recomputed on load (schema r4). Nothing
  checks that a save "belongs to this run".
- Resume reopens the selected save and reuses its completed work: nothing parks or recomputes the saved predictors
  because the package changed (no new keep and no aside step). An absent save is unfinished work; a committed save
  that cannot be read, decoded or held within the budget stops the heat (recoverable, the file stays) instead of
  being recomputed in its place.
- `iv1_chain.check_pool` keeps its proof for every live pool call. A step with no live pool call passes only when its
  pool totals are all zero and every entry of the receipt's own `f13_paths` (one per forward advance, written by the
  guard) shows `predictor_saves.taken == ['low-high']`; an empty pool report without that record still stops (R6-1).
  Nothing is recomputed, re-hashed or logged twice.
- CHECK3 reader r6 (`tools/runs/check3_receiving_diagnostic_r6.py`) = r5 accepting a forward window with no
  reconstruction entry; `CHECK3_READER_SHA` now pins r6 (templates repin, as on any package change). `producer_checks`
  requires the reader's entry count (`checked['result']['entries']`) and the pool to agree: zero entries only with
  zero live pool calls (`restored_agrees`, which stops on any count that is not a non-negative int).
- Tests: `tests/test_check_pool_restored.py` (a restored step passes; no record, LOW only, an empty record, one call not
  restored, a live-call count without its call, nonzero faces, or a record outside the receipt's own field stops; `restored_agrees` on matching, mismatched and malformed counts;
  and the bounded joined restore: the kernel reopens its committed pair through the real loader (LOW,
  faces and HIGH not run), and one receipt carrying that record passes `check_pool` and `receive_check3` (captured
  pins, 32-hex nonce, 0.25 s cadence, pinned r6 bytes; only the machine-limit comparison is stubbed), bound by
  `restored_agrees`, while a live journal against that pool stops); `test_heat_predictor_saves.py` (a damaged,
  misshapen or unbookable committed save stops and stays;
  after a stop in HIGH, the second resume takes the pair: LOW 0, faces 0, HIGH 0,
  FINISH 1).

## 0.1.0.dev237 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev237` (`tectonics/pyproject.toml`).
- #124 Slice 2: clean continuation from an adopted homogeneous `PASS` IV(k) chain to IV(n) (`1 <= k < n`):
  - Promote shared extent/continuation helpers (`pinned_sibling_config`, `earlier_extent`, `validate_resume_extent`,
    `validate_continuation`) into `tools/runs/iv1_chain.py`, index them in `docs/SHARED_ENGINEERING.md`, and enforce
    `intervals <= earlier_extent` (with the conservative legacy fallback `1 <= intervals <= max_recorded`) on ordinary
    `resume_from` runs (`continuation: False`).
  - Support `continuation: {'source_intervals': k}` (`1 <= k < intervals`) in `CHAIN-CONFIG.json` while preserving legacy
    `continuation: true` strictly for `intervals == 1`: requires `earlier['status'] == 'PASS'`, zero `unfinished_step` /
    `post_check_failure` / `recorded`, sequential `chain_steps(k)` with `complete_adopted_intervals == k + 1`, matching
    configured extent, strict reuse of all Steps `1..4*(k+1)` (no fallback/rerun via `stop_reuse`), existing `settle()`
    (moving disallowed-leftover checks before `keep_queries_eligible` across all resumes, and refusing uncheckpointed
    leftovers in `attempt`, `store`, or `queries` on `continuation: {'source_intervals': k}` without moving them),
    existing `retained_checks()` (failing closed on heterogeneous receipts), unbranded same-package execution
    (`brand_resume`), `journal['continued_from']` provenance, preflight scoped to `k+1..intervals`, and real
    `--parent-adopted-sha256` from `adopted-interval-{k:04d}.json`.
  - Support reviewed `package_change` continuations requiring a diagnostic profile, `REVIEWED` issue record,
    `earliest_affected_step > 4*(k+1)`, empty `changed_admission_steps`, `reader_files_only=False`, and `keeps.measurements=False`.
  - Add `stage_continuation` and CLI `--extend-to N` (`--bookings-json`) in `tools/runs/chain_restart.py` using cheap
    ordinary-file, non-zero-size, and path existence checks on adopted store records (leaving authoritative hash
    verification to `iv1_chain.py`), preserving stages `0..k` bookings and requiring bookings for `k+1..N`; normalise
    emitted `continuation: {'source_intervals': k}` templates to `False` in
    `stage_restart` so failed IV3 continuations recover directly from their emitted files while legacy `continuation=true`
    remains refused.
  - Add stdlib regression tests in `tests/test_iv1_chain_resume.py` covering `2 -> 3` and `1 -> 2` clean `PASS`
    continuations, `1..4*(k+1)` argv parity, executable mid-IV3 continuation recovery, reviewed `package_change`
    continuations, disallowed-leftover ordering, and negative controls.

## 0.1.0.dev236 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev236` (`tectonics/pyproject.toml`).
- #91 Slice 2: the issued heat call saves FINISH's LOW view once LOW and the first face reconstruction have both
  returned, and its LOW and HIGH views just before FINISH (`heat/predictor_saves.py`, beside the saved faces in
  `ATLAS_HEAT_FACES_DIR`). A restart of the same call under the same build takes the saved LOW and runs without the
  LOW solve; the faces, refinement, assembly, HIGH, FINISH, projection and publication run live. The saved pair is
  written but not read yet: a call restored from it would start no heat workers, and the chain's `check_pool`
  requires live pool calls, so every retry of a producer whose calls all hit their pairs would stop; reading it
  awaits an approved `check_pool` change (the kernel's pair branch is in place). The key is the issued call's
  `call_id` (its snapshot's content identity), its execution identity (which carries the package version and which
  `call_id` leaves out) and the saved faces' runtime digest, so a package change never takes these files and they
  need no keep flag. Each file is one record of the saved faces' format, checked by its sha256. A missing, cut,
  altered, foreign or wrongly shaped file, a LOW view without energy, a denominator that is not positive, or a
  booking the budget refuses is a miss, noted in the guard's `f13_paths` record with what was written and what was
  taken (listed only once the views are kept and their stages skipped); the predictors are then computed. Shared:
  `door._decoded_view` (lifted from `door.read`, now refusing a denominator that is not positive), `door.view_text`
  (one view's text and entries, used by `door._size`), `functionals_parallel.save_runtime_sha256` (lifted from
  `_saved`) and `physical_order.finish_bytes` (lifted from `_finish_inputs`). Only the issuer's own call
  (`_issued_inputs`) is saved; without the folder, nothing changes.
- `tectonics/tests/integration/test_heat_predictor_saves.py`: a hit gives back the saved numbers and the same bytes;
  another call's or build's file, a torn, empty, altered or misshapen file, a LOW view without energy, a zero
  denominator or a refused read is a miss; a save makes the folder. The forward kernel's own control flow, with its
  stages as counters: a stop in HIGH resumes with LOW 0, HIGH 1, FINISH 1 and writes the pair; the next run takes
  LOW again (LOW 0, faces 1, HIGH 1, FINISH 1); FINISH receives the same exact numbers as the unbroken call each
  time; a refused booking of the taken views recomputes every stage and lists nothing as taken.

## 0.1.0.dev235 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev235` (`tectonics/pyproject.toml`).
- `tectonics/tests/integration/test_end_mesh_query_saves.py`: use a package-relative import for `test_pose_rounding_width` so the test resolves under both `tests.integration` and `tectonics.tests.integration`, and propagate `sys.path` (mapping empty entries to `os.getcwd()`) into the child `PYTHONPATH` in `test_seeded_run` so seeded subprocess discovery succeeds when `tectonics/` is added only to `sys.path`.

## 0.1.0.dev234 - 2026-12-11

- Bump `atlas-shared` to `0.1.32` (`shared/pyproject.toml`, `tectonics/pyproject.toml`) and `atlas-tectonics` to `0.1.0.dev234` (`tectonics/pyproject.toml`).
- #68 Wave 3A (Priority #1): exact fold, assembly, moment, basis, and screen overhead reductions preserving exact numerical results and matching `endpoint_inventory`/`polygon_moment_inventory` inventory plans:
  - `shared/src/atlas_shared/exact/exact_arithmetic.py`: specialise `tree_sum` into module-level `_fold_seq`, `_fold_plain`, `_fold_checked`, and `_fold_combine` helpers with `count <= 0`/`count == 1` fast paths and direct `list`/`tuple` `n == 2, 3, 4` unrolling (`_METHOD_TYPES`) preserving exact `(lo+hi)//2` grouping.
  - `endpoint_assembly.py`: dispatch `_q` by exact `type(value)` (`gmp.mpq`, `Decimal.as_integer_ratio()`, `Fraction`, `int`, fallback), fast-path `len == 0/1/2` and pass `check=None` when `cancel is None` in `_fold`, and in `_assemble` defer `UnresolvedRounding` label formatting to `except UnresolvedRounding:`, skip duplicate `_q` when `pair[0] is pair[1]`, and skip `exact_boundary[index] == 0` scaling.
  - Shared tuple-level shape/slot primitives indexed in `docs/SHARED_ENGINEERING.md`: `add_shape_raw`, `multiply_shape_raw`, and `shape_tuple` (`endpoint_assembly_inventory.py`), `op_raw` and `slot_bytes` (`low_ledger_inventory.py`), and `native_slot_bytes` (`gmp_resources.py`), with existing dataclass wrappers (`add_shape`, `multiply_shape`, `RationalGrowth.q`, `RationalGrowth.op`, `RationalGrowth.slot`, `native_slot_allowance`) delegating to them.
  - `endpoint_inventory.py`: validate `R._installed_policy()` once before the loop when `cancel is None` and compute `_derive` with shared tuple primitives (`shape_tuple`, `add_shape_raw`, `multiply_shape_raw`, `native_slot_bytes`) instead of per-iteration `Shape`/`RationalShape` dataclasses, producing identical `InventoryPlan` fields.
  - `polygon_moment_inventory.py`: compute `_plan` via shared `L.op_raw` and `L.slot_bytes` (`R.native_slot_bytes`), hoist triangle coordinate sums out of the `(i, j)` loop, and evaluate only the 6 symmetric `i <= j` matrix entries, producing identical `MomentPlan` fields and `WorkBudget` resizes.
  - `support_basis_resources.py`: cache `Basis._scale_sq` in `__init__`, skip `power == 0` entries in `Basis.point`, and hoist `neg_k`, `normals`, `powers_q`, and the 6 symmetric `moment` entries before the 20-exponent loop in `Basis.flux`.
  - `certification_resources.py`: restrict `screen_plan` `ar.op`/`ar.choice`/`hex_buffers_allowance` work to singleton columns (`supported >= 0`), matching `certification_kernel.forced_coefficients` and keeping `shapes` for `_shell_rank_precision_limit`; `exact_slots` (`exact_values_and_generations`) and `codec` (`encoded_witnesses`) bookings become smaller for multi-row columns (`supported < 0`), removing those unused `ar.op` bookings and cancellation checks.
- `tectonics/tests/integration/test_heat_wave3_priority1.py`: single-core parity (`endpoint_inventory`, `polygon_moment_inventory`, exact values), smaller singleton-only `screen_plan` booking, edge-case, cancellation, `WorkBudget`, shared-primitive, and negative-control regression suite.

## 0.1.0.dev233 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev233` and `atlas-shared` to `0.1.31` (both `pyproject.toml`).
- Heat face workers read the shared inputs from their pipes, one frame at a time, instead of mapping all of them:
  `_open_shared_mmap` and `_intake_mmap` are removed. A mapped section's pages stayed in each worker's peak working
  set on top of its decoded inputs; aiv343 IV2's first parallel heat call (126.8 MiB section) reached a 407.2 MiB
  start peak against the 384 MiB `CHILD_START` allowance, which is unchanged. A worker now drops the points frame
  once it is decoded, before the faces are read; the points travel in one frame, so it is a worker's largest.
- The parent books the queued frames once (`_book_shared`, category `parallel-held-shared-stream`; every worker's
  outbox holds the same frame objects) until every worker is ready. A refused booking now stops the call
  (`MemoryLimitError`) instead of streaming unbooked. A call that fails returns the booking only after
  `pool.stop()`, which now empties each worker's outbox. The size pass (every frame pickled once to measure, once
  to send) was the Windows mapped path's; on other platforms, which streamed without a size pass, it is new.
  `call_reuse` and kept pools send no shared frames and are unchanged.
- `atlas_shared.execution.process_meter`: every refusal's `MemoryLimitError` names its figures (`_described`: stage,
  current, peak and allowed bytes, or the ledger ceiling's figures), so a failed run's record keeps them.
- `tectonics/tests/integration/test_heat_shared_stream.py`: the booking funded and returned, a refusal raised,
  `pool.stop()` emptying the outboxes, a cancelled call returning the booking after the stop, and a refusal's text.

## 0.1.0.dev232 - 2026-12-11

- Bump `atlas-tectonics` to `0.1.0.dev232` (`tectonics/pyproject.toml`).
- #91 Slice 1, part A: the END thermal mesh's certified cell measures (`_witness_grid` and `_support_cells` in
  `differential_mesh.py`) now use the same completed-query saves as the enclosure (`EndpointCheckpoints.before`/`after`
  through `measure_endpoint(..., _checkpoint=...)`). `build_differential_mesh` takes an optional
  `_endpoint_checkpoints`; the selected fresh joined control forwards its `endpoint_checkpoints` to the END mesh
  (`fresh_joined_control` post-edit `forward-completed-query-owner-to-end-mesh`). A stop inside the mesh build
  resumes after the last committed batch of measures instead of recomputing every measure; a failure exit
  publishes nothing it still holds, so up to one batch (`HOLD_ENTRIES`/`HOLD_BYTES`/`HOLD_WORK`) is recomputed.
  Saves sit in the existing queries family and follow its keep rules across a package change. Not covered: the
  q297 END provider route (its own support cells) and the prepared joined control (migrated restarts). Without a
  store, nothing changes.
- `tectonics/tests/integration/test_end_mesh_query_saves.py`: an END mesh (interval-bound support, END bounds) stopped after its measures committed resumes
  with a hit and builds the same bytes as an unbroken build; a different width is a different query; the selected
  joined control forwards its store. The store needs `PYTHONHASHSEED=0`, so an unseeded run re-runs the class seeded.

## 0.1.0.dev231 - 2026-12-10

- Bump `atlas-tectonics` to `0.1.0.dev231` (`tectonics/pyproject.toml`).
- #124: generalise `tools/runs/iv1_chain.py` and `tools/runs/chain_restart.py` from the fixed 2-interval ceiling to
  arbitrary positive integer `intervals >= 1`:
  - Derive stage/step ordering, `:04d` folder naming (natural growth past `9999`), config `bookings`, preflight stages,
    and per-interval CHECK3 keys (`check3`, `check3_interval2`, `check3_interval{k}`) from shared helpers (`validate_intervals`,
    `stage_name`, `stage_index`, `interval_steps`, `chain_steps`, `step_interval`, `folder`, `check3_key`, `booking_stages`),
    and index them in `docs/SHARED_ENGINEERING.md`.
  - Bind each stage `k >= 2` to the preceding actual `adopted-interval-{k-1:04d}.json` output/pin while keeping
    placeholders for preflight and preserving `adopted_interval_one_sha256` for IV2.
  - Generalise `complete_adopted_intervals`, `settle()` S-3/S-4 holds, and `MixedRestart.plan` / `park` (newest-first
    tail archiving, numeric step sorting, and non-producer rollback refusal) across arbitrary adopted tails.
  - Enforce fail-closed resume within the journal's configured extent in `chain_restart.stage_restart`
    (`RestartRefused` on recorded steps beyond `intervals`, extending any completed or stopped run beyond
    `earlier['intervals']` or pinned sibling `CHAIN-CONFIG.json`, unreadable/corrupt sibling configs, or legacy
    journals lacking both extent sources when `intervals > max_recorded` or no recorded interval exists).
- Add stdlib regression coverage in `tests/test_iv1_chain_resume.py` for `n=3`/`n=10`/`10000` ordering and validation,
  IV2-to-IV3 parent binding, distinct `check3*` receipts, interrupted IV3 recovery, newest-first IV3+IV2 mixed rollback,
  non-producer rollback refusal, `adopted_interval_one_sha256`, and extent-extension refusals.

## 0.1.0.dev230 - 2026-12-10

- Bump `atlas-tectonics` to `0.1.0.dev230` (`tectonics/pyproject.toml`).
- `iv1_chain.py`: expand Windows 8.3 short paths (`GetLongPathNameW` up to the nearest existing ancestor, without
  dereferencing reparse points) in `same_path`, `relative`, `profile_words`, `Chain.home()`, `Chain.same_command()`,
  `Chain.settle()`, `Chain.reader_steps()`, `MixedRestart`, and `ProtectedTransitionOwner`, and avoid gratuitous
  `.resolve()` path-spelling drift in `chain_restart.py` (`prepare_package_change`, `_resolve_earlier_profile`,
  `stage_restart`), fixing the `windows-latest` `RUNNER~1` vs `runneradmin` mismatch in `test_iv1_chain_resume.py`.
- `iv1_chain.py` (`settle()`): under active `keep_query_leftovers` eligibility (`keeps_queries` or `keeps_enclosure`
  when `package_change` is present, and `partial_stop` eligible), accept an append-only `*.interfaces.log`
  (`INTERFACE_LOG`) that grew past its checkpointed size after verifying committed batch boundaries at both the
  checkpoint size and current EOF, recording `grown_query_logs` in the journal; keep
  `*.queries.log`, shrunk, tampered, unaligned, and non-eligible logs failing closed.
- `chain_restart.py`: validate `issue_record.readers` as a non-empty list of non-empty strings at staging time whenever
  `package_change` is present, and add `--readers` / `--reader` (comma-separated or repeatable) to populate it.

## 0.1.0.dev229 - 2026-12-10

Catch-up entry for the 132 commits published after dev228 (`4e1e615f..e8f4baa4`) without changelog entries. The restarted
aiv343 IV2 interval has not yet run: IV2 is awaiting a successful restart, and nothing here claims IV2 acceptance.

- Bump `atlas-tectonics` to `0.1.0.dev229` (`tectonics/pyproject.toml`); the package now reads its version from that file
  only (`a24c1655`, `72775a04`) and refuses a source-tree import without its own manifest (`98cf045a`).
- Heat (IV2, aiv343 step 9): hold the stored temperature to the projected enclosure `P(c*lower) <= t <= P(c*upper)`,
  `P(x) = float(x)/float(c)`, while the exact heat content stays strictly within `c*[lower, upper]` (`public_float.enclosed`).
  New issue records carry `projected_public_bounds_pass`, the closed certificate is `r3` and new snapshots are
  `native-heat-contract.r2`; earlier records keep their strict meaning, and the checkpoint reader verifies r1 snapshots
  strictly and r2 snapshots by the enclosure (`e541df22..e8f4baa4`).
- #91 Slice 1: in-place diagnostic chain restart (`chain_restart`, `stage_step3.py restart`), the write cost of each save
  (`save_points.WriteCost`), and adoption replay that requires the on-disk record to be this adoption; bump `atlas-shared`
  to `0.1.30` (`988bf5ec..71426d6e`).
- #114: seeded worlds in the IV1 to IV2 chain, the unmonitored end thermal mesh, the seeded thermal span cap, exact
  cone-corner and cone-voxel proofs, and checkpoint `after()` validation before any skip (`15d81c07..34125c05`). IV2 for a
  seeded world awaits the restarted aiv343 run.
- #122: one differential mesh builder; remove the unused exterior mesh builder (`3547d20e`, `143912d1`).
- #68 Wave 1: native arithmetic boundary (shared odd-denominator cell sums, one batched enclosure crossing, cached C3
  settings, sealed bundle stock trusted outside proof mode) (`8b89a60e`).
- Scheduling: a class that first becomes estimable with no session open wakes the schedule and probes one fill ahead
  (`c829a11d`).
- #104: one `atlas.py` command for run, check, report and develop, and one settings file for fresh and prepared launches
  (`e9a310e8`, `6868071e`). #120: retire the shared generator and decouple the public development binding (`4e84b2e3`).
- Shared machinery moved into `atlas_shared`: filtered exact predicates and `counted_blocks` (`exact`), atomic writes and
  durable file operations (`execution.save_points`), the byte and work ledger, revocable owner and process meter
  (`execution`), and Windows process identity (`machine`); shared logging pinned at `0.1.26`; one reference page per
  subpackage.
- #99 and retirement landings: share identical formula copies, the checked float sum and binary64 quanta; retire unused
  heat kernels, helpers and `exterior_heat.py`; collapse the heat inventories and kernels into single modules; add the
  retirement register.
- Add `CONTRIBUTING.md`, align public attribution and the PR template, and refresh the scientific review documentation.

## 0.1.0.dev228 - 2026-12-08

- Bump `atlas-tectonics` to `0.1.0.dev228` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Select the fixed interval-1 END provider only when `ATLAS_REAL_INPUT_QUALIFICATION` declares the qualification world (`run_fresh_interval.py`); any other fresh world's interval 1 takes the standard geometry path, as later intervals do.
- Bind that provider to the `landing-gp-correspondence-r2` table, re-keyed from r1 for the dev226 root identities (82 of its 847 keys, all ridge-birth cells, renamed; the other 765 unchanged; every non-identity support and component field equal to the r1 operands), and refuse a live interval other than the one it was keyed for (`endpoint_factory.py`, `endpoint_geometry_provider.py`).
- Look up each booked cell's stored total before its bounds and pieces are built, naming a missing cell (`endpoint_support_pieces.py`); add `test_endpoint_support_pieces_stale_totals.py` and `test_endpoint_factory_interval.py` (interval refusal and route selection).

## 0.1.0.dev227 - 2026-12-08

- Bump `atlas-tectonics` to `0.1.0.dev227` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Route 3-vector norms and dot products in `tectonics/tools/run/new_world_arcs.py` (`_arc_frame`, `_parameter`, `_edge_partition`) through the shared BLAS-independent `spherical_geometry` helpers (`_dot3`, `_dots3`, `_norm3`), evaluate coincident arc endpoints with the crossing branch's exact rational endpoint rules and two-span branch-cut unwrapping without `2*pi` round-trip drift, add rotated, tilted and branch-cut coincident regression checks in `test_new_world_arcs.py`, and compare `gradient_s[:, 0]` directly to `delta/40000.` in `test_new_world_native.py` without non-power-of-two round-trip loss.
- Update `test_optimisation_kernels.py` to match the `math.hypot` / `math.sumprod` scalar expressions in `spherical_geometry._chart_basis` and `_ring_area` and add direct bit-equivalence controls for `_dot3`, `_dots3`, `_norm3` and `_transform3`.
- Update `thin_merge.advance_deg` from `5e-05` to `3e-05` (with updated `expects` and `revision` note) in `tectonics/cases/i03_controls_v2.json` and `tectonics/src/atlas_tectonics/_fixtures/cases/i03_controls_v2.json` so the merged strip matches the documented ~3 m width and keeps its pre-C7 discrepancy (`1.03e-11`, backed by 80-digit `mpmath`) above `1e-12` under extended-precision `_ring_area`.

## 0.1.0.dev226 - 2026-12-08

- Bump `atlas-tectonics` to `0.1.0.dev226` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Add shared BLAS-independent extended-precision 3-vector helpers (`_dot3`, `_dots3`, `_norm3`, `_transform3`) in `planet/spherical_geometry.py` using `math.sumprod` on native Python floats and `math.hypot`, and route `_chart_basis`, `SphericalChart._project`, `SphericalChart._unproject` (including `math.hypot` normalisation), `_ring_area`, and the spherical geometry/history sites in `integration/geometry/sphere.py` and `integration/transfer.py` through them.
- Repin `SplitTests.plain.map.map_id` in `test_i03_history_split.py` from `6400d2a45397223a235f09ae6d42408cf97a7a5fa11724df2b9e30b90a47b105` (OpenBLAS SkylakeX kernel) to `4c097fd653fb943d74449b9238a399ebcaff1aaaf93f51b2d9d5447558876974` (identical locally across `SKYLAKEX`, `ZEN`, `HASWELL`, and `PRESCOTT`; L1 face-area error on the 36 moved `sector6` faces against an 80-digit `mpmath` spherical-area reference drops from `0.0558 m²` SkylakeX / `0.0463 m²` Zen to `0.0425 m²`).
- Update `MergeTieTests` (`test_i03_events.py`) and `merge_tie` in `i03_controls_v3.json` to construct the exact booked-account tie from the actual post-move hemisphere gap independently of production `_exact_areas` and to set the unequal-account discriminator at runtime against whichever parent rounded `plate_area_m2` favours.

## 0.1.0.dev225 - 2026-12-08

- Bump `atlas-tectonics` to `0.1.0.dev225` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Restore the `S_ISLNK` / Windows reparse-point (`0x400`) refusal in `codecs/storage.py:_path` so linked store paths are rejected before opening SQLite.
- Pin `initial_ceiling` to `2` in `test_schedule_parent_reasons.py` for the kept-worker check so the test stays host-core-count independent on 2-physical-core CI runners.

## 0.1.0.dev224 - 2026-12-08

- Bump `atlas-tectonics` to `0.1.0.dev224` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Share `_CompiledPackState` in `compiled_record_codec.py` between `pack_canonical_bytes` and a compiled `RecordBuilder` backend opted into explicitly (`pure_json=True`) by `PartitionV2Builder` and `CellSink`, preserving the unchanged Python `_Builder` route for general callers and matching `ContractError` refusals on both enabled and disabled paths.
- Carry optional funded trusted support digests from `PartitionV2Builder.finish` into `PartitionV2._validate_domain` (falling back to ordinary validation on decline or external records), and check `NUMBA_DISABLE_JIT` before optional Numba imports when wiring/clearing both codec hooks.

## 0.1.0.dev223 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev223` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Extract reusable `_ArraysEmitter` in `compiled_record_emitter.py`, refactor `emit_memory_record_to_sink` onto it, scope scratch-backed chunk `memoryview` slices across sink calls, and expose `emit_memory_record_to_sink.open_hasher` for streaming canonical hashing of in-memory packed records.

## 0.1.0.dev222 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev222` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Decode in-memory partition supports once, straight from their columns, with identical meshes: `partition_native_patch.MemoryDecoder` builds each support's row and its exact decoded capacity without rendering canonical bytes to parse them again, admitting every token, shape and integer before building it. `differential_mesh` feeds these supports to the witness-grid and support-cell passes. `ComponentVolumeQueries` adopts the row's live charge in place of a second decoded-input reservation only when that charge also binds its budget, and keeps it on the query's failure owner. `v2_mesh_inventory` reads in-memory partitions in place, with the same header bounds and errors. Parallel endpoint lookahead retains the same compact handles. On the saved IV2 partition the support inventory takes 0.07 s instead of 8.4 s; on a shared host the witness grid took 54.7 s instead of 69.2 s and support cells 20.9 s instead of 29.8 s. Geometry id, bytes and peak funding are unchanged, and nothing is left reserved.

## 0.1.0.dev221 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev221` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Add a cache-locked compiled canonical-JSON width scanner (`atlas_tectonics._private.integration.compiled_width_scan.CompiledStreamScanner`, installed by `run_fresh_interval._compiled_width_scan_route` via shared `numba_cache`, with constructor allocation refusal handled cleanly in `width_gate.OptionalScan` and `ATLAS_WIDTH_SCAN_*` stripped by `worker_bootstrap.clean_child_env`), reuse `record_views._compiled_memory_emitter` behind an optional pre-admitted output lease in `mesh_tables._shared_bytes`, and coalesce `mesh_tables._input_stream` chunks up to `_SUPPORT_CHUNK`. On saved dev220 graphs, standalone `mesh_tables.pack_mesh` runs in 3.24 s instead of 9.14 s (IV1, 2.82x) and 2.78–3.42 s instead of 20.45–30.31 s (IV2, 7.36–8.85x) with exact geometry IDs, `OptionalScan` counts, and `reserved_bytes == 0`.

## 0.1.0.dev220 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev220` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Compile the heat support plan and screen, with identical results: new `_private/compiled_heat_support.py` computes `_pooled_plan`'s width plan and every binary64 distance lower bound of a face in one Numba pass, entered only when a closed-form width bound proves int64 safe. The observation pool keeps its compiled inputs in stdlib arrays built before a heat worker reports ready; each face admits its lower-bound array before building it and its list only after the face total is admitted. `run_fresh_interval` warms the shared `numba_cache` once and heat workers load it locked on their first face; `ATLAS_HEAT_SUPPORT_CACHE=off` or `NUMBA_DISABLE_JIT=1` keeps the Python plan without importing Numba. Saved dev213 inputs: the plan and screen take 3.7 s instead of 277.7 s over IV1's 7,663 faces and 5.2 s instead of 429.4 s over IV2's 9,491, with no mismatch.

## 0.1.0.dev219 - 2026-12-07

- Stream canonical JSON from packed in-memory records through the shared Numba cache. On saved interval inputs with width scanning enabled, composite and row seals matched exactly. Sealing took 1.16 s versus 12.89 s for IV1 and 2.65 s versus 42.48 s for IV2.

## 0.1.0.dev218 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev218` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Add a shared process-wide Numba disk-cache lock and lifecycle module (`atlas_tectonics._private.numba_cache`, shared by `compiled_leaf_limbs`, `compiled_leaf_jets`, and compiled record codecs) and a single-pass compiled canonical-JSON-bytes packer (`atlas_tectonics._private.codecs.compiled_record_codec.pack_canonical_bytes`) wired pack-first in `joined_consumer.finish` with pre-bind `MemoryLimitError` fallback and matched working-buffer lifetimes. On saved dev213 graphs, end-to-end `joined_consumer.finish` runs in 31.6 s instead of 72.3 s (IV1, 2.29x) and 75.9 s instead of 205.7 s (IV2, 2.71x) with exact seals and `reserved_bytes == 0`.

## 0.1.0.dev217 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev217` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Resolve start-touching moving-interface ray coincidences under rotated poses (`moving_interface_moments.py`, `tectonics/docs/how-it-works/06-physical-integration.md`): canonical `SO(3)` ray-turn reduction, certified nondegenerate face-basis checks, explicit basis pairing for coincident cuts, and negative-lookup caching restore exact `t = 0` sign resolution across rotated poses without touching `compiled_leaf_jets.py` or the native Rust ABI. On saved dev213 contacts, all 620 IV1 Taylor attempts are bit-for-bit identical (666 -> 666 leaves), and all 1,864 IV2 multi-leaf attempts drop from 49,039 to 2,244 leaves (-95.4%) and 82.89e9 to 2.96e9 work units (-96.4%) with 0 refusals and 0 bounds outside baseline (22 exact, 1,842 strictly tighter within 1.195e-24 m^3).

## 0.1.0.dev216 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev216` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Speed up the LOW heat predictor's exact arithmetic, with identical results: `finish_arithmetic.tree_sum` adds exact rationals in halves, depth first; `endpoint_assembly._assemble` sums each operator and wall entry's exact terms once and rounds with `rational_decimal_kernel.dec`; `low_geometry_kernel.ledger` computes conducted transfers in the selected backend's rationals (Fractions on the Python route); `private_heat_low_solver_kernel_r5` builds each cell's net face transfer once for both residuals and tests the residual target cell by cell; `paired_global_balance` sums exterior transfers with `tree_sum`. On the saved dev213 inputs `LOW.solve` takes 11.3 s instead of 29.2 s (IV1) and 23.6 s instead of 77.6 s (IV2).

## 0.1.0.dev215 - 2026-12-07

- Construct prescribed-power heat face rows in the caller. Workers still receive the boundary geometry needed to reconstruct other faces. On the mixed 36-face grid, workers handled 24 faces and the complete ordered results matched serial reconstruction.

## 0.1.0.dev214 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev214` (`tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Share exterior-wall constraint facts across supports (`differential_ale.py`): `_literal` reuses error-free facts by constraint DAG node and plate rotation, resolving each constraint field once; facts that hold an error stay per literal. The `field` and `node` tables are funded in 256 KiB chunks (cap 32 MiB) on the pass budget, a declined chunk only stops further sharing, and the funding is released on normal, error and failed-cleanup exits. On the saved dev213 partitions, wall events plus interface groups take 0.73 s instead of 8.11 s (IV1) and 2.97 s instead of 36.80 s (IV2), with identical events and groups.

## 0.1.0.dev213 - 2026-12-07

- Bump `atlas-shared` to `0.1.21` and `atlas-tectonics` to `0.1.0.dev213` (`shared/pyproject.toml`, `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Fix the moving-interface parallel scheduler stall (`selection.py`, `atlas_shared.execution.schedule.py`): remove `KEPT_INTERFACE_BATCH_JOBS = 128` and `_batch_jobs()` so kept interface passes use `policy.batch_jobs` (`512`), replace `_Window.added`'s generator with an explicit loop, raise `_has_room`'s timed-handback answer ceiling to `max(2*workers*limit, horizon)` with `min(limit, max(1, limit//8))` drain hysteresis (leaving `not handback`, held-batch count, and `can_hold_batch()` unchanged), remove `_trim_frontier`'s `RATED*target` floor while preserving `HANDBACK_MIN_SCALE = 0.5` and `short` release, and scope `_later`/`_sleeping`/`ran()` answer-drain and `spent` wake tracking strictly to timed-handback schedules (leaving untimed wall/endpoint wake behaviour unchanged).

## 0.1.0.dev212 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev212` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Speed up partition physical-support assembly (`differential_geometry.py`): add budget-booked `_AngularCache.fans` per `(chart, plate, owner fan rays)` with exact chart identity check and per-voxel `impossible` filtering, early-exit non-coaxial owner rays in `_angular_possible`, pre-clip shared `>= 2`-literal carried prefixes once per voxel inside the `differential partition` diagnostic handler with arena-scoped `ExitStack` cleanup and exact work replay, and cache `_plane_identity` via strongly anchored `_identity_anchor` keys booked with `_retained_key_bytes((key, anchors))`.

## 0.1.0.dev211 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev211` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Extend the Rust moving-interface kernel to `ABI_VERSION = 5` (`tools/native/rust_mi_kernel`, `mi_native_loader.py`, `compiled_leaf_jets.py`, `compiled_leaf_limbs.py`, deterministic `/BREPRO` zero-import PE32+ `atlas_mi_kernel.dll` SHA-256 `4cf7f1a7...`, zero `__chkstk`): move moving-cut rotated-jet/cross-product/pull evaluation into Rust via a minimal lazy pose-box oracle (`AtlasMovingCutSpec`, `ATLAS_REPLY_POSED_NORMAL`/`RAYS`, per-edge `world_normal_ready`, scoped `ATLAS_NEED_LINE_FALLBACK`), fuse `_limb_chart` ray evaluation with `atlas_mi_leaf_begin_from_chart` (shared `_prepare_pass`/`_finish_begin` ordering), bypass `_ROTATION_TABLE['b'/'normal'/'chart']` on active v5, reuse funded `WP23` memo entries directly via `ckey` operands and fund distinct snapshot entries via contact-scoped `try_reserve(..., category='moving-interface-snapshot-cache')`, and add an exact `gmpy2.t_divmod` fast path for `q_to_limb_point_into` with directed rounding, 80-nines carry, and `EMIN`/`EMAX`/subnormal delegation to `Decimal`.

## 0.1.0.dev210 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev210` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Stream `PartitionV2` supports directly through `partition_routing_patch._stream_native_support` in `partition_native_patch.materialise_support`, feeding `RecordRef` instances via `ref._feed_json(write, raw=True)` into the preallocated `4096+size` funded buffer with bounds-before-copy checks, deterministic `resource.reserve` and `raw.release()` cleanup in `finally:`, and `RecordRef.__exit__` borrow retirement on failure.

## 0.1.0.dev209 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev209` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Reuse chart-wide empty-chart certificate declines, ordered plane candidates, voxel vertices, exact projection bounds, and declined triple/axis pairs during growth pruning (`cone_zero.py`, `differential_geometry.py`): add `_ChartDeclines`, shared `_plane_candidates`, `BoundsMemo._cell_entry` / `BoundsMemo.vertices(cell)` identity-guarded accessors, and budget-booked `chart_lease` entries while preserving late level-0 cell/edge fallbacks and exact region pruning results.

## 0.1.0.dev208 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev208` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Read `PartitionV2` support inventory in place during thermal-mesh Pass 1 (`partition_native_patch.v2_mesh_inventory`, `differential_mesh._validate_mesh_supports`): verify `view.identity()` at entry, enforce `MAX_NATIVE_SUPPORT_BYTES` / `MAX_HEADER_BYTES` admission and `rows.kind == 'array'`, check `foreign(head.value)` inside `try/finally` before scanning components inside one `_read_batch()`, close each `cell.scalar` owner deterministically, and propagate `MemoryLimitError`, `ContractError`, `PartitionTablesRefused`, and `PredicateWorkLimitError` while falling back cleanly to the unchanged decoding passes on structural or foreign cases.

## 0.1.0.dev207 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev207` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Reuse unreturned per-thread output buffers in `compiled_clip._kernel` (`_local.spares` on `count <= 0`, never aliasing returned buffers) and defer exact divisions in `exterior_mesh` metrics (`_face_normal`, `_face_metrics`, `_cell_metrics`, accumulating `2*area` and `6*volume` with one final division) while preserving exact canonical outputs, leases, `work_units`, and zero new retained memory.

## 0.1.0.dev206 - 2026-12-07

- Bump `atlas-tectonics` to `0.1.0.dev206` (`atlas-shared` remains `0.1.20`; `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Speed up `dual_geometry._minimum_cost` structurally (`dual_geometry.py`): omit permanently dead zero-capacity arc pairs from adjacency lists while preserving exact `degree[i]` work-unit accounting (`visits += degree[i]`), skip zero `balance` updates, compare reduced `sent != required` instead of cross-multiplying `<`, and restrict potential updates to active nodes while preserving the existing `shift()` native path, `CEILING_BITS` fallback, and exact outputs.

## 0.1.0.dev205 - 2026-12-07

- Bump `atlas-shared` to `0.1.20` and `atlas-tectonics` to `0.1.0.dev205` (`shared/pyproject.toml`, `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Resolve the `fixed-walls` parallel scheduling deadlock (`dispatch.py`, `selection.py`, `differential_ale.py`, `atlas_shared.execution.schedule.py`): eagerly receive finished kept `'wall'` batches in `check()` and receive any finished rolling kept batch before retiring workers in `retire()`, remove the `64`-job kept-wall cap so wall batches respect `policy.batch_jobs` (`512` default) while keeping the `128`-job kept-interface default, price the pre-open wall batch using live idle kept workers (`kept_session`), bound `_wall_windows` by `WALL_WINDOW_EVENTS_PER_QUERY * limit * ahead` alongside the query horizon, and clear stale lookahead `_wanted` latches when not starved so `BACKOFF` resumes cleanly.

## 0.1.0.dev204 - 2026-12-07

- Bump `atlas-shared` to `0.1.19` and `atlas-tectonics` to `0.1.0.dev204` (`shared/pyproject.toml`, `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`, `README.md`, `tectonics/README.md`).
- Wake `BatchParallelSession.claim` on any sibling worker completion via a session-wide `_any_done` event (`dispatch.py`), eliminating the 1-second worker-refill quantisation while preserving adoption order, `waited` accounting, and budgets.
- Reduce moving-interface hand-back churn (`atlas_shared.execution.schedule.py`, `selection.py`): floor cutoff hand-back rescaling at `HANDBACK_MIN_SCALE = 0.5`, enforce a `RATED * target` minimum frontier reach under cutoffs, release sub-`worth` reach-cut fragments to the parent (`lead-time frontier`), and set `KEPT_INTERFACE_BATCH_JOBS = 128` for standard `20 s` / `512`-job kept interface passes while preserving explicit overrides.

## 0.1.0.dev203 - 2026-12-07

- Bump `atlas-shared` to `0.1.18` and `atlas-tectonics` to `0.1.0.dev203` (`README.md`, `tectonics/README.md`, `tectonics/pyproject.toml`, `tectonics/src/atlas_tectonics/__init__.py`).
- Extend the Rust moving-interface kernel to `ABI_VERSION = 4` (`tools/native/rust_mi_kernel`, `mi_native_loader.py`, `compiled_leaf_jets.py`, deterministic zero-import PE32+ `atlas_mi_kernel.dll`): add native `line_for` fixed-plane evaluation gated on `ATLAS_PASS_IS_START`, native `atlas_mi_limb_chart_pre`/`post` split across `_constant_ray_dot` with a single bounded `jc_const_slot`, shared `_limb_chart_post_wp23` and `line_for(..., native_reply=...)`, admitted-scope `active_v4` gating, and `ATLAS_FALLBACK`-only Python replay with `_native_status` error propagation.
- Route thermal-mesh exterior geometry through GMP `mpq` (`exact_gmp.py`, `compiled_clip.py`, `exterior_mesh.py`, `differential_mesh.py`, `poly_tiles.py`, `volume_bounds.py`, `volume_overlap.py`, `wall_measures.py`, `atlas_shared.exact.accounting.keep_bytes_from_payload`): add `_NativeRetained` context management and per-component `B._ChildArena` ownership in `_support_cells` with exact `Fraction` output parity and refusal-safe native cleanup.
- Add single-pass exchange sealing and synchronous push-sink compact-record streaming (`record_views.py`, `exchange_record_patch.py`, `spatial_record_recipes.py`, `live_composite.py`, `width_gate.py`): fuse `rows['exchange']` sealing with `OptionalScan` (`StreamScanner.skip_value`), add `CompactRecord._renderer` push-sink streaming, `RecordRef._feed_json`, `RecordRef._digest`, and shared `stream_digest`, preserve pull-driven `iter_json` chunk boundaries, and enforce `CompactRecord.close()` borrow preflight.
- Replace per-query endpoint-checkpoint rewrites with segmented canonical `FramedLog` segments (`atlas_shared.execution.save_points.py`, `endpoint_checkpoints.py`): add `parse_digest`, `admit`, `indexed_count`, `scan_entries`, `read_entry`, and `count_retained(index=False)` in `atlas-shared` `0.1.18`, keeping compact 4-int query indices and bounded `8 MiB` scratch.
- Speed up `fixed-walls` scheduling and constraint evaluation (`selection.py`, `differential_geometry.py`, `differential_ale.py`): tune wall-only kept-worker defaults (`2.0 s` / `64` jobs / `20.0 s` min while preserving explicit overrides) and share a single-support byte-bounded `_WallBoxOwner` (`2 MiB` cap) released in the wall-pass `finally`.
- Speed up `mesh_tables._shared_bytes` and `support_source._SupportRef.iter_json` (`mesh_tables.py`, `support_source.py`): remove the dead digest pass in `_SupportRef.iter_json`, hoist per-record `_Memory` renderers in `pack_mesh`, keep multi-block `SupportSource` supports (`> 64 KiB`) on per-block cancellation streaming, and verify streamed SHA-256 and exact length on fallbacks.
- Keep `record_tables` spill peeks resident under a `64 MiB` FCFS `_ResidentPeekSpill` budget (`record_tables.py`) and compute `small_cell_rule.shares` in exact `gmpy2.mpq` via `_exact_runtime.selected` with Python fallback (`small_cell_rule.py`).
- Remove dead `_root_differences` restart-comparison code (`fresh_interval_driver.py`, `reopen_fresh_restart.py`, `run_fresh_interval.py`).

## 0.1.0.dev202 - 2026-12-06

- Synchronise `atlas_tectonics.__version__`, `README.md`, and `tectonics/README.md` with `tectonics/pyproject.toml` (`0.1.0.dev202`, `atlas-shared` `0.1.17`) after `0.1.0.dev196`–`0.1.0.dev201` bumped `pyproject.toml` only.

## 0.1.0.dev201 - 2026-12-06

- Share moving-interface leaf line sequences across both flow signs and share partial-shell radial plane projections (`wall_measures.py`, `differential_geometry.py`): extract `wall_measures._radial_clip_pair` for partial-shell projections, fold dual-side evaluation into `differential_geometry._quadratic_radial_planes(..., inner=None)` with deferred centre/residual and lazy first radial use, and precompute leaf-local literal/voxel line sequences across both flow signs in `_moving_interface_chain_leaf` when `W._line` is unwrapped (preserving original `W._line` calls and offsets when wrapped).
- Speed up active differential wall, endpoint-volume, and partition assembly paths (`differential_geometry.py`, `wall_measures.py`, `volume.py`): add a per-region lazy `_cone_cache` funded via `_optional_keep` in `_assemble_partition` / `partition_physical_support` to reuse canonical `V.convex_cone_union` rings and normals across surviving voxels; share `_face_dots`, `_radial_planes_pair` (via `_radial_clip_pair`), `_face_coordinate_extrema`, `_boxed_constraint_lines`, and lazy funded `wall_cache` in `_enclose_component_wall_resolved` / `_chain_leaf` when hooks are unwrapped; extract `volume._cartesian_cell_record` for zero-`_work` failure-only `replay_cell` capture in `_component_volume_bounds_decoded`; reuse lazy `_optional_keep`-funded `(lower2, upper2)` squares in `_component_volume_certificate` / `_component_volume_leaf` (preserving top-first and bottom-first order); and key `fixed-plane` literals on `name` alone in `_ComponentRayCache.pose`.
- Lower the kept-worker moving-interface batch target from `20.0 s` to `10.0 s` (`selection.py`): add `KEPT_INTERFACE_BATCH_SECONDS = 10.0` and `_batch_target(policy, family)` feeding the automatic gate, schedule target/cutoff, and pass view for kept interface passes while leaving one-shot, wall, endpoint-volume, `None`, and non-default numeric targets unchanged and recording the applied `batch_seconds` in the rolling pass summary.
- Fuse the pooled uncancelled 3D support shape plan into a single integer-arithmetic pass (`private_heat_support_basis_resources_r1.py`): add `_pooled_plan` tracking running distance and five choice maxima in one loop with `R._installed_policy()` per-observation call parity, strict coordinate zipping, empty-pool `ValueError` parity, and `0` Pyright errors while leaving `observation_pool`, `RationalGrowth.q`, callback, and raw-observation routes unchanged (`-43%` to `-47%` on synthetic 1,000-observation `support` ABBA; `258` + `250` adversarial pools bit-for-bit equal).

## 0.1.0.dev200 - 2026-12-06

- Speed up polygon second-moment admission and computation (`private_heat_polygon_moment_inventory_r1.py`, `private_heat_functionals_kernel_r1.py`): remove four dead admission-plan charges in `_plan` that have no counterpart in `face_second_moment` (edge-by-vertex convexity loop, per-vertex planarity dot, weight sum, and centroid check) and hoist `dot(normal, normal)`; decode straight to the selected backend's rationals in `face_second_moment`, hoist `dot(normal, normal)`, compute triangle coordinate sums once, fill the symmetric 3×3 matrix from six entries via `reduced_fraction`, delete the shadowed module-level `vector` helper, and update the docstring (`70/70` synthetic faces exact-equal under `gmpy2` and forced Python; `1.47 s -> 0.23 s` on the 70-face synthetic mix).
- Speed up force-preparation partition assembly and reopen (`differential_geometry.py`, `fresh_interval_driver.py`): share an assembly-scoped carried-plane identity memo under integer `id` keys with live `is` validation, `None` sentinel, and optional paid retention (`_optional_keep`); pre-format `_growth_drop_empty_charts` grid slots once and partition in exact lexicographic order; build `other_fans` lazily when `_start_fans is None`; share separately lazy per-layer top/bottom squared radii with optional paid retention preserving short-circuiting; and reuse `published_root`'s `inspect` result across all three reopen paths in `fresh_interval_driver.py`.
- Speed up wall/endpoint enclosure and remove dead geometry-parent accumulations (`wall_measures.py`, `spatial_ale.py`): precompute `V._cone_normals` once per cone in `enclose_rotating_wall`, lazily compute and reuse `cone_normals` after radial exclusion in `_endpoint_volume`/`_volume_leaf`, derive both inner and outer plane sets from one `_pose_vector` pass per surviving leaf (reducing `_endpoint_volume` `arena.work_units` with identical exact bounds), and remove dead unread `_radial_bounds` (`_measure_walls`), `check` (`_project_native`), overwritten `start_volume_bounds_m3` decode, fast-path `digest`/`parent` loop, and `balance` (`_close_record`).

## 0.1.0.dev199 - 2026-12-06

- Replace the per-batch full `gc.collect()` in `dispatch.py._kept_worker` with young-generation `gc.collect(1)` and a single `memory_info()` sample handed directly to `_resource_report` when `rss <= RECYCLE_RSS_BYTES`, running one full `gc.collect()` and taking the sole post-collection sample inside `_resource_report` only when the probe fails or reads above `RECYCLE_RSS_BYTES` (preserving the recycle rule, missing-RSS recycle, opening GC, and `collect` timing).
- Speed up `_wp23_rotation_compute` in `differential_geometry.py` with an inactive constant-axis shortcut (returning the immutable input `Fraction` pair directly) and incremental bit-sum reservation sizing (`+7.9%` on the 40-contact ABBA batch on `r1`; `6,000` random parity cases equal on `r2`).
- Speed up `dual_geometry._minimum_cost` and clean up `select_geometry`: remove dead unread `balances` (`_minimum_cost`) and dead `offset`/`preferred_starts` lines (`select_geometry`), and add guarded transient `gmpy2.mpz` two-GCD updates inside `exact_gmp._work` with `Fraction` storage and `CEILING_BITS`/Python fallback (`-11.87%` from dead-pass removal plus `-16.50%` from transient `mpz` on a 160-cell closed-graph slice).
- Exclude the process's own predictor thread when `heat_workers(at_start=True)` re-evaluates heat worker width in `fresh_interval_driver.py` by reusing `atlas_shared.machine.resources_monitor.tree_mark()`/`others_load()` over `0.25 s`, and catch `(psutil.Error, OSError)` at the source in `resources_monitor.tree_mark()` (`atlas-shared` `0.1.17`) while skipping the sleep when the first mark is unknown.
- Add `reduced_fraction` (`atlas_shared.exact.exact_arithmetic`) and `work_bytes` (`atlas_shared.exact.accounting`) in `atlas-shared` `0.1.17`, route six canonical GMP-to-`Fraction` conversion sites through `reduced_fraction`, re-export `integration/heat/public_float.public_float` in `finish_arithmetic`, replace four copies of the transient arithmetic workspace formula with `work_bytes`, and route WP23 rotations and `_compiled_clip_route` through `_exact_runtime.selected.library()` (under `ATLAS_EXACT_ARITHMETIC=python`, rotations now use `Fraction` and compiled clip stays unloaded).

## 0.1.0.dev198 - 2026-12-06

- Allow rolling parallel passes (`moving-interfaces`, `fixed-walls`, `endpoint-volume`) that opened below their structural worker ceiling due to transient external CPU load to widen mid-pass (raise-only, every 30 s) once other processes' CPU load subsides (`atlas-shared` `0.1.16`: `resources_monitor.tree_mark()` / `others_load()` subtracting this process tree's CPU-seconds, raise-only `Schedule.widen(workers)` clearing `_again`, and `_Rolling._widen()` checking `self.session.active()` after the 30 s deadline and re-evaluating through the same resource gates before `_fill()`/`advance()`).
- Remove the redundant opening `gc.collect()` on kept-worker batches 2..N in `dispatch.py._kept_worker` (`collected` flag set after the closing `gc.collect()` before the RSS recycle check, preserving the first-batch opening collection, the closing collection, the unsettled-ledger path, and the RSS recycle figure).

## 0.1.0.dev197 - 2026-12-06

- Add a `peek`-only resident page prefix for fixed-width record row and range spills (`int_rows`, `node_rows`, `token_ends`, `shape_ends`) sharing the evictable 16 MiB pool owned by `_IdSpill` in `record_tables.py`, protecting all 64 ID pages, reclaiming tail node pages for integer/range tables once full, leaving normal `read`/`readall` and crossing/empty spans untouched, and evicting at all four pressure points (synthetic codec ABBA on `r3`: `+16.1%` to `+21.6%` faster, `-50%` file reads, identical record identities; `r4` adds `self.node_pages = None` initialisation).
- Speed up `ScreenedSupport` exact nearest-shell ranking in `private_heat_functionals_kernel_r1.py` by computing squared distances and tie-breaks in `gmpy2.mpq` via one shared `_squared_distance` helper (preserving `Fraction` fallback and `_exact_distance` return type), replacing the full-list `<=` shell filter with an exact prefix scan, and reusing `self.shell` rows and `Fraction` objects on `full_ranking()` expansion (`42/42` heat tests pass, exact parity, `1.20x` interleaved synthetic speedup).
- Fix two `atlas_shared.execution.schedule.Schedule` (`atlas-shared` `0.1.15`) dispatch issues: allow paying closed wall spans (and an exact `job_limit` trailing wall window) to dispatch in `_choose` when the trailing window is starved (`family == 'wall'` only), and preserve measured `0.0` kept-worker startup/hand-over timings in `_dispatch_pending` by returning the raw `(start, hand)` pair from `_price` and falling back to `'new'` only when `is None`.

## 0.1.0.dev196 - 2026-12-06

- Speed up exact `gmpy2.mpq` rational rotation and Bernstein enclosures in `differential_geometry.py` (`_wp23_scale`, `_wp23_basis`, `_wp23_bernstein`, `_wp23_rotation_compute`): order scaled interval endpoints by factor sign instead of `min`/`max` comparisons, reuse the already-computed `first` and `second` cross products at Taylor orders 0 and 1 inside the existing reservation, compute `a == 0` power weights in `O(degree)` with precomputed `width**j` / `a**i` / `comb(degree, k)` tables, and omit unit Bernstein weights and slice copies in the second loop while keeping exact values, types, work charges, and reservations unchanged (40/40 exact parity on the retained IV2 contact batch; ~30% faster `_wp23_rotation_compute`, ~40% faster `_wp23_bernstein`).
- Update `tectonics/optimisation/workbench/plan39/README.md` to reflect that issue #67 has been closed since `dev90` removed separate execution modes.

## 0.1.0.dev195 - 2026-12-06

- Eliminate redundant work and unused exports in the pure-Rust moving-interface leaf-arena kernel (`tools/native/rust_mi_kernel/`, `mi_native_loader.py`, `atlas_mi_kernel.dll`, ABI v3): share unrounded limb multiply/divide/sqrt across both rounding directions with raw-equal corner collapse and single-pass inline max accumulation (`limbs.rs`); remove duplicate zero scans and guards in `arena.rs` step wrappers and redundant `outer`/`inner`/`flux` pre-clears; cache per-edge line zero flags, avoid cache-hit rehash/rewrite, and apply exact-safe zero-jet short-circuits in `clip.rs`; reuse cached `dx`/`dy`, `B*B`, `2A`, `-B`, per-disk `dot - r2`, per-disk projected arc vertices, and clamp classes in `annular.rs`; remove 7 uncalled DLL exports and unused `INVERSE_LIMBS`/`rotated_jets` code; consolidate duplicate constants and bitset helpers (`-D warnings -D unused`).

## 0.1.0.dev194 - 2026-12-06

- Decouple reversible probation pause from timed handbacks in `atlas_shared.execution.schedule.Schedule` (`atlas-shared` `0.1.14`, `reversible_pause=False` default) and enable it for `endpoint-volume` rolling passes (`selection.py`), settling in-flight batches while paused without launching new work, recalibrating worker slowdown via parent stretches before resuming with exponential cooldown, reporting `paused`/`pauses` without requiring `returned`, and leaving `wall` and direct `Schedule` permanent-stop paths unchanged.

## 0.1.0.dev193 - 2026-12-06

- Forward the producer's already-installed compiled leaf cache to kept workers opened for mixed volume/wall/interface rolling sessions (`dispatch.py`, `selection.py`), keeping worker J-3 installation lazy until interface work, leaving wall-only, one-shot, and `batch_seconds=None` sessions unchanged without triggering warm compilation, and adding `leaf_route_missing_adopted` telemetry to interface batch summaries.

## 0.1.0.dev192 - 2026-12-06

- Add the pure-Rust `#![no_std]` moving-interface leaf-arena exact-arithmetic kernel (`tools/native/rust_mi_kernel/`, deterministic `/NOENTRY /NODEFAULTLIB /DEBUG:NONE /BREPRO` binary at `tectonics/src/atlas_tectonics/_private/native/atlas_mi_kernel.dll` with zero external DLL imports) and its pinned `ctypes` coroutine bridge (`mi_native_loader.py`, `compiled_leaf_jets.py`, `moving_interface_moments.py`, `dispatch.py`, `run_fresh_interval.py`, `reuse.py`).
- Enforce fail-closed SHA-256, ABI version (`2`), contract digest, mapped-path, and arithmetic canary validation in `mi_native_loader.py` (`ATLAS_MI_NATIVE` defaults to `auto`, with `required` and `off` controls), charge per-contact native arena slabs atomically against `WorkBudget` with an `available_bytes` headroom guard, preserve exact `Decimal80` / Taylor jet / `arena.work_units` / `_ROTATION_TABLE` contracts, and pin `ATLAS_MI_NATIVE=off` in `test_compiled_leaf_jets.py` so its Numba-vs-Python tests stay isolated from the native route.

## 0.1.0.dev191 - 2026-12-06

- Re-sample the heat worker pool width once when the heat stage starts via a scoped `chosen_again` context manager (`heat/functionals_parallel.py`, `private_heat_functionals_kernel_r5.py`, `fresh_interval_driver.py`), keeping both launch (`heat-launch` / `heat_launch`) and heat-start (`heat`) decisions and widths synchronised through `note_heat_width`, preserving the existing launch-time refusal rule for strict first-interval diagnostics and serial fallback for ordinary intervals, and clearing any pending callback on admission exit.

## 0.1.0.dev190 - 2026-12-06

- Add bytes-only `cells_access` / `cells_only` spatial graph reads for collar adoption and heat inputs (`live_spatial_patch.py`, `spatial_owner.py`, `native_issuer.py`, `live_collar_patch.py`, `collar3d.py`) and complete redundant-work cleanups across scheduling/dispatch/results/selection (`atlas-shared` `0.1.13`: `schedule.py`, `save_points.py`), compact record building & proof entry (`record_tables.py`, `width_gate.py`), spatial exchange/proposal encoding & finish (`exchange_record_patch.py`, `spatial_reservoir.py`), checkpoint/session adoption (`endpoint_checkpoints.py`, `binding.py`, `dispatch.py`, `results.py`, `initial_parallel.py`, `component_volume_parallel.py`), and heat projection/issuance (`native_issuer.py`, `native_projection.py`, `projection_numerics.py`).

## 0.1.0.dev189 - 2026-12-06

- Reuse launch tokens, stage owned measure facts and `_digest`-validated worker SHA-256 digests on serial claim without a parent canonical-byte rehash, and carry issued data directly into `EndpointCheckpoints` / `atlas_shared.execution.save_points` (`atlas-shared` `0.1.12`) and initial-volume adoption while preserving exact saved frame bytes, reopen verification, untrusted fallback checks, and worker-phase timers.

## 0.1.0.dev188 - 2026-12-06

- Record seven always-on telemetry-only kept-worker batch phase timings (`binding`, `inputs`, `support`, `body`, `completion`, `write`, `collect`) in worker `resource.json` and per-pass `summary()['worker_phase_seconds']` across `dispatch.py`, `component_volume_parallel.py`, and `selection.py`, clamping `completion` at `0.0`, rejecting negative phase reports on the parent, booking volume-batch setup and refused-call time without altering scheduling `body_seconds`, and keeping per-batch decision rows flat scalars.

## 0.1.0.dev187 - 2026-12-06

- Borrow unchanged graph fields (including `physical_measure_receipts`) directly from the packed `spatial_graph` `RecordRef` in `exchange_record_patch.finish_proposal` whenever the weakref-matched originating `SpatialALEGraph` and `_graph_span`/`_delta_spans` match, recording exact `('cells', 'transfers', 'finite_inventory')` byte spans in `spatial_reservoir._proposal_bytes` (reusing the `cells` span in `finish_record`) and falling back cleanly to `proposal.record()` on differing origins, missing spans, or empty graphs.

## 0.1.0.dev186 - 2026-12-06

- Pool completed kept-worker `FitWitness` handles onto a single shared `_CompletedEnvelope` (`_CompletedEnvelopePool` and `_return_envelope` in `results.py`), account for distinct charges and bound timed-interface raw answers against `PARENT_STORAGE` in `dispatch.py`, lift the `handback=True` held-batch limit to `max(4 * workers, horizon // 4)` and replace fixed `+20 s` frontier trimming with frontier-shaped `_trim_frontier` / `_dispatch_pending` in `atlas_shared.execution.schedule` (`atlas-shared` `0.1.11`), updating frontier assertions in `test_schedule_parent_reasons.py`.

## 0.1.0.dev185 - 2026-12-06

- Absorb up to `PARENT_CORE_ABSORBS = 0.5` cores of ambient background CPU load into the reserved parent core budget and apply the `under_guard` memory-floor cap in `atlas_shared.machine.resources_gate` (`atlas-shared` `0.1.10`), book the `816 MiB` ALE stage allowance in `select_composed` / `interface_worker_selection`, tighten kept-worker `current_batch` report gating and `_final_record` retry polling in `dispatch.py`, and recycle kept workers above `CHILD_BASELINE + 32 MiB`, updating the corresponding threshold in `test_schedule_parent_reasons.py`.

## 0.1.0.dev184 - 2026-12-06

- Pass the augmented graph and sorted immutable stocks directly from `spatial_owner.finish` (`PreparedSpatialOwner.transport()`) to the transport operator, avoiding a redundant proposal decode during transport while preserving deterministic scope cleanup and exact finite-finish / proposal bytes.

## 0.1.0.dev183 - 2026-12-06

- Reuse `live_spatial_patch.may_have_code_fields(body)` (`_CODE_KEYS.search`) on the already-encoded canonical JSON bytes inside `spatial_reservoir._proposal_bytes` to skip the recursive `content_record(graph)` tree walk whenever no code-identity key is present, preserving exact canonical bytes, `_graph_span`, and full `content_record` fallback whenever any candidate key matches.

## 0.1.0.dev182 - 2026-12-06

- Pack and release the native `spatial_graph` decode early in `joined_consumer.finish` and `spatial_owner.finish` (via `exchange_record_patch.finish_graph` and funded `finish_proposal`) before `finish_record`, `_issue`, finite-proposal decoding, and `build_advance`, preserving compact `_record_scope` resolution in `spatial_owner.finish`, deterministic `CompactRecord` lifetime, and `_live_seal` width-proof propagation through `publish_records`.

## 0.1.0.dev181 - 2026-12-05

- Add an optionally funded 64 KiB paged resident prefix capped at 4 MiB (`_IdSpill`) for 32-byte ID columns in `record_tables.py` so exact ID deduplication avoids repeated spill-file reads on hot builds, relinquishing cached pages automatically whenever mandatory `_Live.take`, `finish_record`, `RecordBuilder._acquire_node_owner`, or shared/cross-budget borrowed `RecordRef`/`_ObjectRecordRef` reservations need headroom, with unit coverage in `test_exchange_composite_r2.py`.

## 0.1.0.dev180 - 2026-12-05

- Observe the top-level `spatial_graph` canonical JSON stream during `_pack_with_composite` (via `RecordCodec.pack_record(..., observe_field=...)`) when inside `width_gate.collect_proofs`, record a weakref-bound `(packed, index, identity, widths)` entry on `Proofs.packed_graph`, and reuse that proof in `spatial_records_patch.publish_records` for exact unmodified `RecordRef` `'graph'` rows on the matching store while preserving full `RECIPES.value_identity` fallback for all other inputs, with unit coverage in `test_exchange_composite_r2.py`.

## 0.1.0.dev179 - 2026-12-05

- Use `check_temperatures=_reserve_issued_temperatures` on `projection_numerics._calculate_issued` (including `_IssuedSealBundle`), skip the unused `list(record.temperature_k)` copy on the reservation-only path, remove the duplicate `_issued_face_arrays` helper, preserve per-cell `WorkBudget` reservations, cancellation polling, caller-input checks, and the full `_check_temperatures` guard on `projection_numerics.calculate`, and add unit coverage in `test_heat_speed_r1.py`.

## 0.1.0.dev178 - 2026-12-05

- Replace the whole-proposal and whole-result `8 * (_width(p) + _width(r))` workspace booking in `spatial_reservoir.PreparedFiniteStocks.finish_record` with funded partial decoding of only the post-graph tail (`parent`) and `graph.cells` slice (using `_graph_span` recorded by `_proposal_bytes` and `compact_restart_patch.member_span(..., start=...)`, admitting slice workspace from offsets before allocating slices and retaining the funded full-decode fallback when `_graph_span` is absent), book `finite-spatial-stock-finish` for the fields actually read and written (`_finish_width`), pass the caller's already-open `transported` record via `_result_record` from `joined_consumer.finish` and `spatial_owner.finish` (using `LIVE_SPATIAL.transport_access` for standalone callers), and expand `test_finite_finish_record.py` to cover partial/fallback, `_result_record`, and compact branches.

## 0.1.0.dev177 - 2026-12-05

- Align `atlas_tectonics.__version__`, `README.md`, and `tectonics/README.md` with `tectonics/pyproject.toml` at `0.1.0.dev177` (previously left at `0.1.0.dev173` on `dev174`–`dev176`).

## 0.1.0.dev176 - 2026-12-05

- Populate `DifferentialSupport._support_id` directly from `view.support_id(index)` inside `partition_native_patch.materialise_support` so materialised compact supports do not re-hash their canonical JSON bytes on `.support_id` access, matching the existing indexed-ID trust model used across compact support paths, and add unit coverage in `test_differential_mesh_support_reuse.py`.

## 0.1.0.dev175 - 2026-12-05

- Predecode per-plate angular velocity, ownership fans, and fan/chart constraint poses once per assembly in `differential_geometry._assemble_partition` and pass them through `partition_physical_support` (`_plate`, `_fan_poses`, `_chart_poses`), skip the throwaway component `logical_cell_id` hash when `_owned_result and not _component_ids` (preserving booked size and overwriting IDs before any consumer reads them), free the assembly pose tables before support issuance, and add unit coverage in `test_unpack_ray_reset.py`.

## 0.1.0.dev174 - 2026-12-05

- Count scalar and `Fraction` members of `tuple` and `list` containers in place inside `atlas_shared.execution.memo.memo_bytes` (`atlas-shared` `0.1.9`), stacking only nested containers and reading `Fraction._numerator` / `Fraction._denominator` directly without altering byte counts or `_seen` container deduplication, and add unit coverage for `memo_bytes` parity invariants.

## 0.1.0.dev173 - 2026-12-05

- Precompute each unique `neumann` boundary polygon moment once across heat reconstruction workers (`functionals_parallel.py`: `moments_shard` / `moments_done` / `shared_moments`, gated by `PRECOMPUTE_MIN_FACES = 64`), relaying shares unread through the parent, preserving deferred per-face error semantics and `hold()` reuse, and adding focused sharded-moment unit tests.

## 0.1.0.dev172 - 2026-12-05

- Raise `differential_geometry.ROTATION_TABLE_CAP_BYTES` from `16 MiB` to `256 MiB` so consecutive multi-leaf moving-interface contacts retain neighbouring rotation-table entries without self-eviction, raise `dispatch.CHILD_BASELINE` from `256 MiB` to `496 MiB` to cover the `+240 MiB` table allowance without recycling kept workers, and update `06-physical-integration.md`.

## 0.1.0.dev171 - 2026-12-05

- Read summed canonical support sizes directly from the `PartitionV2` index in `differential_mesh._support_json_bytes`, precompute needed booked-component constraint names once and pass exact tuple pose values (`_raw=True`) through `_mesh_posed_support_data` / `_compact_witness` / `_support_cells` without JSON round-tripping, and pass the caller's decoded support record into `ComponentVolumeQueries` (`_record`) to avoid duplicate JSON decoding.

## 0.1.0.dev170 - 2026-12-05

- Add `compact_screen_bytes` in `partition_routing_patch.py` and override `WallParallelSession._screen` in `dispatch.py` with a caller-owned one-support decode slot (`_RollingWalls._screen_cache`, `report['screen']['supports']`) that checks parent-kept decodes read-only without mutating `G._support_records`, bounds fresh decodes by stated `decoded_capacity`, verifies parent read workspace via non-revoking `try_reserve` (including legacy `_max_scalar`), and caches support-preparation refusals separately from per-wall geometry refusals.

## 0.1.0.dev169 - 2026-12-05

- Reuse pass-local voxel face, angular-velocity, and constraint-literal facts across exterior wall events and interface group assembly in `differential_ale.py`, preserving deferred validation error order, propagating `MemoryError`/`RecursionError` immediately, releasing each `constraint_owner` in `finally`, and reporting `fixed-walls:groups` observer timing.

## 0.1.0.dev168 - 2026-12-05

- Eagerly receive finished endpoint-volume batches of kept non-initial workers during `BatchParallelSession.check()` (preserving `InitialParallelSession` immediate reuse), and in `atlas_shared.execution.schedule.Schedule` (`atlas-shared` `0.1.8`) check and settle kept `endpoint-volume` sessions before the running-worker sleep test with a `4 * workers` held-batch ceiling gated by `can_hold_batch()`.

## 0.1.0.dev167 - 2026-12-05

- Release the heat polygon-reconstruction worker pool before interval assembly instead of holding idle workers into subsequent reconstruction entry gates, key saved `.faces` records via path- and version-free `atlas_shared.execution.save_points` compatibility digests, and retain `completed-heat` across unclean producer stops and `keeps_heat_faces` package changes.

## 0.1.0.dev166 - 2026-12-05

- Advance the rolling moving-interface scheduler across contacts restored from saved checkpoints without recording timing observations or swallowing worker-retirement errors, and report `checkpoint_hits` in `interface_batches`.

## 0.1.0.dev165 - 2026-12-05

- Add shared stage save-point primitives (`atlas_shared.execution.save_points` with `FramedLog` committed batches, `DirectoryLock`, and version-free runtime compatibility keys), persist verified moving-interface measures incrementally in `<compat>.interfaces.log`, add explicit `--prior-execution-identity` / `--prior-legacy-family` cross-version restore for queries and enclosures, and retain self-verifying query saves across unclean interval stops.

## 0.1.0.dev164 - 2026-12-05

- Calibrate handback worker slowdown at batch receive (`HANDBACK_MAX_SCALE`), trim calibrated pending handback frontiers by one target batch ahead of parent arrival, replace terminal handback probation stops with recoverable pauses, size interface child bookings to `ALE_CHILD_BYTES` (`320 MiB`), and gate worker admission on median CPU load samples.

## 0.1.0.dev163 - 2026-12-05

- Reuse cached decoded in-memory `PartitionV2` support records across parent-computed moving-interface calls (`_KeptSupport` and `_interface_operand`, including single-render self-paired compact supports) and deduplicate shared containers iteratively in `BoundedLRUMemo` byte accounting (`memo_bytes`).

## 0.1.0.dev162 - 2026-12-04

- Share one bytes-held graph decode across exterior and collar transport, reuse issued geometry identity for non-proposal transport operators, stream stored bytes in P26 bounds sidecars, and copy only mutated row collections in plain ALE closures.

## 0.1.0.dev161 - 2026-12-04

- Validate resolved save-layout and legacy completed-query directories in fresh profiles, link prepared bindings atomically, and allow pre-journal retry attempts only after a final failed process receipt.

## 0.1.0.dev160 - 2026-12-04

- Carry worker result digests in non-interface batch measure receipts to avoid duplicate request encoding and payload hashing.

## 0.1.0.dev159 - 2026-12-04

- Carry received JSON decode capacity onto adopted differential measures to avoid rescanning worker measure bytes.

## 0.1.0.dev158 - 2026-12-04

- Tighten byte-frame bounds, work-envelope headroom, restart and settle error cleanup, compact support-ID reads, and view-first routing and geometry paths across the interval-two wave.

## 0.1.0.dev157 - 2026-12-04

- Record batch worker return times before future completion, reuse unchanged worker resource decodes, detach scalar batch rows without full deepcopy in record_decision, and hoist _cap_face WorkBudget import.

## 0.1.0.dev156 - 2026-12-04

- Validate snapshotted batch requests directly during BatchBinding.create and avoid constructing discarded batch records in _verify_record.

## 0.1.0.dev155 - 2026-12-04

- Gate effort-identity content scans by code-field presence, index projected native faces once per enclosure, return exact component-normal polynomial terms directly, and fund retained polynomial receipts before insertion.

## 0.1.0.dev154 - 2026-12-04

- Interface workers reuse the issued support bytes and identity supplied by the parent when constructing a funded support handle.

## 0.1.0.dev153 - 2026-12-04

- Reuse the decoded routing row when computing the content identity of an adopted differential measure.

## 0.1.0.dev152 - 2026-12-04

- Hash canonical spatial records directly when they contain no code-field keys. Remove unused bounds and pressure-geometry decodes.

## 0.1.0.dev151 - 2026-12-04

- Reuse saved-mesh row inspection, decoded exchange lists and enclosure checkpoint paths. Derive short batch logs from retained rows and cache the counter count.

## 0.1.0.dev150 - 2026-12-04

- Save enclosure bounds and physical surfaces together for a matching interval restart. Reserve memory before expanding saved frames.

## 0.1.0.dev149 - 2026-12-04

- Prepare central Atlas save folders with module-owned data and separate attempt journals.

## 0.1.0.dev148 - 2026-12-04

- Add optional Blosc2 byte frames to shared storage and publish a requested IV2 replay graph after adoption.

## 0.1.0.dev147 - 2026-12-04

- Record inclusive timings for finite-stock proposal preparation, transport inputs and held-record reads.

## 0.1.0.dev146 - 2026-12-04

- Record geometry and transport stage timings, per-batch worker CPU and adoption, exact-filter counts and heat second-moment work.

## 0.1.0.dev145 - 2026-12-04

- Copy only the graph containers modified during joined finite-stock proposal preparation.

## 0.1.0.dev144 - 2026-12-04

- Reuse the finite-stock proposal graph identity while constructing its transport operator.

## 0.1.0.dev143 - 2026-12-04

- Count the graph decode reservation in blocks when the reader can reserve scratch memory.

## 0.1.0.dev142 - 2026-12-04

- Reuse an open graph record for nested reads and decode only the finite exchanges needed by the interval driver.

## 0.1.0.dev141 - 2026-12-04

- Read booked end volumes from the two closure graph members in one traversal and skip unused inactive carried-row exports.

## 0.1.0.dev140 - 2026-12-04

- Record the inputs to worker-width decisions and short-term CPU load variation at launch. Preserve the first machine check when a batch pass defers admission.

## 0.1.0.dev139 - 2026-12-04

- Use mesh counts in coverage reports and reuse issued differential inputs before advance. Saved graph inputs retain full decoding.

## 0.1.0.dev138 - 2026-12-04

- Decode the issued graph cells needed by the compact pre-advance coverage check.

## 0.1.0.dev137 - 2026-12-04

- Retry the LOW heat solve with MPFR512 when binary64 misses the residual target. Preserve predictor errors, settle failed heat reservations and record the selected solver and launch load.

## 0.1.0.dev136 - 2026-12-04

- Emit quoted hexadecimal strings in one piece when their length fits within a codec chunk.

## 0.1.0.dev135 - 2026-12-04

- Reuse the decoded record of a live in-memory compact support across fixed-wall queries.

## 0.1.0.dev134 - 2026-12-04

- Adopt available moving-interface worker results before decoding live compact supports. A miss falls back to serial evaluation after one claim.

## 0.1.0.dev133 - 2026-12-04

- Reuse transformed poses and owner-ray boxes across angular proofs when memory permits.

## 0.1.0.dev132 - 2026-12-03

- Reuse transformed angular constraints and owner fan keys within each physical support.

## 0.1.0.dev131 - 2026-12-03

- Reuse voxel axes and chart geometry across cone certificates during partition preparation.

## 0.1.0.dev130 - 2026-12-03

- Reuse exact cone projection bounds across voxels during partition preparation.

## 0.1.0.dev129 - 2026-12-03

- Build moving-interface cut normals on first use in both clipping kernels.

## 0.1.0.dev128 - 2026-12-03

- Fixed incorrect polygon crossings when compiled clipping reused a temporary value from the previous vertex.

## 0.1.0.dev127 - 2026-12-03

- Decode each distinct constraint literal once per cone-zero certificate call and reuse its exact values for ordering, workspace admission and rigid plane paths.

## 0.1.0.dev126 - 2026-12-03

- Reuse support headers and encoded inputs across cold-root batches. Kept workers load a pose memo when a new version is published. Adoption reuses the validated request binding and retains bounds and witness checks.

## 0.1.0.dev125 - 2026-12-03

- Skip unused donor-pressure arithmetic when the lower contribution is zero. Return before reserving an empty restart-copy buffer. Validate the cache inventory type when reading external provenance.

## 0.1.0.dev124 - 2026-12-03

- Use compiled limb arithmetic for eligible moving-interface leaves. Workers reuse a cache generation for each staged source location and stamp. Older generations remain on disk.

## 0.1.0.dev123 - 2026-12-02

- Moving-face and moving-interface jets choose their arithmetic path once at construction.

## 0.1.0.dev122 - 2026-12-02

- Moving-interface integration defers unused chart projections, reuses active-edge ordering, and reduces intermediate allocations in jet arithmetic and circular moment calculations.

## 0.1.0.dev121 - 2026-12-02

- Expanded heat stencils reuse the previous exact rank to skip interval solves that cannot certify. Eligible rungs retain workspace admission. Private face census and checkpoint diagnostics record the rank bound instead of the solver refusal and phase.

## 0.1.0.dev120 - 2026-12-02

- Guarded diagnostic root admission can resume committed component measurements after a clean interruption. On failed steps, including resource-guard failures, the chain moves unfinished measurement stores, completed query leftovers and saved heat faces aside for recomputation.

## 0.1.0.dev119 - 2026-12-02

- Wall workers share integer endpoint products with full-jet pressure coupling and reuse the rounded cube in midpoint pressure integration. The off-grid path and scratch capacity fallback remain available.

## 0.1.0.dev118 - 2026-12-02

- Cold root admission can hand an immediately available worker to a fully funded successor batch. Seeded readers and later intervals retain one-shot behaviour.
- One-shot sessions derive outstanding funding from live leases. Kept sessions record stop time on the worker's current handle, avoiding repeated stops on older handles.

## 0.1.0.dev117 - 2026-12-02

- Initial volume bounds reuse the component count recorded when the partition was built. Older partitions count their support components as before.
- Initial measurements reuse the decoded support record across component queries, including measurement-store hits and misses.

## 0.1.0.dev116 - 2026-12-02

- Fresh intervals use the existing guard polling cadence for routine endpoint queries. Checkpoint hits and publication retain a fresh cancellation check.
- The optional stack sampler writes its final partial window on normal process exit.
- At chain start or resume, a private interpreter bound with both content and listing hashes can reuse its content hash when the listing matches. Older bindings and changed listings receive a full content check.

## 0.1.0.dev115 - 2026-12-02

### Optimisations

- Overlap parent frontier execution with worker suffixes and harden rolling interface scheduling across `schedule.py`, `dispatch.py`, and `selection.py`: absorb `returned` frontier contacts at `self.position` in `BatchParallelSession.claim` while launching workers on `> self.position` via `Schedule._cuts` pruning (`row[1] == self.position and row[3] not in session.returned`), record `self._head` on handed-back frontier contacts in `Schedule.reached` with `claim_begun` overhead exclusion in `_RollingInterfaces.claim`, and guard `held['batch'] is not None` in `Schedule._choose`; add `Schedule(fill=...)` / `_on_wait` feeding `_RollingInterfaces._fill` during `claim` waits while keeping `_RollingWalls.schedule._fill` unset; release zero-left batches immediately in `BatchParallelSession._receive`; and scope cross-`width_bucket` fallback (`_RollingInterfaces.borrowed` filtered by `RB.expectation` eligibility, separated from local `self.rows`, and superseded once local rows reach `minimum_samples`) plus the `self.total <= lookahead` `ceiling` rule strictly to `_RollingInterfaces` (verified with `verify_dev114_sched.py`, `verify_u8.py`, focused tectonics tests, `preflight_gate.py --full`, and coding-safety checks; controlled full-interval runs remain separate).

## 0.1.0.dev113 - 2026-12-02

### Optimisations

- Bypass redundant `DifferentialSupport` stream materialisation in `partition_routing_patch.exterior_wall` (used by `differential_ale._route_exterior_surfaces`) for proven `_Memory`-backed `PartitionV2` `RecordRef` handles whose verified `(record, cells)` decode is already held in `differential_geometry._support_records` via private `_enclose_v2_kept_wall`, while keeping exact `enclose_component_wall` and `_support_component` signatures, liveness/identity and cancellation checks, per-call transient `WorkBudget` admission (`_admit_bypassed_support`), and full streaming/materialisation on `_Segment`-backed `PartitionV2`, `native-contacts`, and `NodeRef` routes (verified with `verify_dev113.py` dropping eligible `_stream_native_support` renders from `1196` to `64` on a 64-support representative slice, `28/28` focused tests, `preflight_gate.py --full`, and coding-safety checks; controlled full-interval runs remain separate).

## 0.1.0.dev112 - 2026-12-02

### Optimisations

- Consolidate shared exact/formula/memo/schedule helpers into `atlas_shared` (`atlas_shared.exact.accounting`, `atlas_shared.exact.decimal_intervals`, `atlas_shared.formulas.geometry_pose`, `atlas_shared.execution.memo`, and public `atlas_shared.execution.schedule.own_estimate`) and wire compatible callers across `volume.py`, `volume_bounds.py`, `differential_geometry.py` (including `_ComponentRayCache.{retain,pose}`, `_pose_edge_cross`, and `_shape_key`), `wall_measures.py`, `q2_directed.py`, and `selection.py` / `interface_worker_selection.py` (`stage_worker_ceiling`, `effective_available_memory`) while keeping `resources_gate.py`, `resources_monitor.py`, `moving_face_moments._Jets`, and `dispatch.BatchParallelSession` pass accounting in their existing boundaries (`U14a`; verified with `verify_u14a.py`, `135/135` focused tests, `preflight_gate.py --full`, and coding-safety checks; controlled full-interval runs remain separate).

## 0.1.0.dev111 - 2026-12-02

### Optimisations

- Bind `(LogicalIdentity, WG.OptionalScan)` onto exact `LiveRecord` roots across `borrow()`/`detach()` in `live_composite.py` with recursive `MappingProxyType` width-result freezing (`width_gate._freeze_fields`) for reuse in `spatial_record_recipes.value_identity` and `spatial_records_patch.publish_records`; replace duplicate `RecordCodec().pack_record` on `rows['state']` with bounded zero-pack `_stream_value` (`string_parts(text, 49152)` and per-dict `sorted(node)` `Scratch` funding); add two-pass selected-field `Planner._plan`/`resolve` routing eligible `<= 4 MiB` `RecordRef`s (including `dict` branches) to `('direct', slot, ref.index)`; and add live-backing fast paths (`_same_mesh` with support-reader check, `_same_live_ref`, `_check_live_ref`) in `indexed_runtime.compare_spatial_records` while preserving byte-stream comparison for independently opened or projected values (`O3-B`; verified with `verify_u14.py`, `42/42` focused persistence/joined/equivalence suites prior to `#2315`, and coding-safety checks; controlled full-interval runs remain separate).

## 0.1.0.dev110 - 2026-12-01

### Optimisations

- Add column-only `CompactMesh.{cell_logical_id,cell_physical_id,cell_ids_pair,cell_centroid_rationals,cell_support_id}` helpers (`mesh_tables.py`) wired into `mesh_patch.prepare_indexed_inputs` (plus `_descriptor_data` for `native_issuer._bind_indexed_owner_call`), `physical_order._issued_key_reader`, and `indexed_runtime` / `joined_consumer`; pass trusted `mpq` coordinates with on-demand `moment_face` `vertices_m` expansion across `heat_payload_indexed_patch`, `private_heat_functionals_kernel_r5._prepare`, `functionals_parallel`, and `private_heat_polygon_moment_inventory_r4`; bind immutable values and metadata to exact `seal` bytes via `finish_issue_owned._attach_issued_bundle` (`try_reserve` before construction, added to `process_meter.KEPT`) for `blob is bundle.seal` reuse in `native_projection` / `projection_numerics` with `R.decoded` fallback; add `record_tables._ExactRationalPair` and chunked halving reservations in `heat_ledger_issuer_patch.exact_rows` and `live_spatial_patch.CellSink` / `RecordBuilder`; mint `CompactHeatSnapshot._computed_seal` only in `from_components` (`expected_result_id is None`, after `own_field` freezes fields) for `snapshot_store.save`; and pass Pass-1 sorted `float64` `_projected_fields` from `joined_consumer.J.finish` through `SpatialOwner.finish` into `spatial_indexed_patch.issue` (verified with `verify_u13.py`, `65/65` focused suites, and coding-safety checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev109 - 2026-12-01

### Optimisations

- Add shared optional diagnostic-capture gate `atlas_shared.execution.profiling.{DIAGNOSTIC_CAPTURES_ENV,diagnostic_captures_enabled,diagnostic_captures}` (default-OFF on Release and timing-only runs; enabled only by explicit `--diagnostic-captures`, `diagnostic_captures=True` profile/chain opt-in, or `ATLAS_DIAGNOSTIC_CAPTURES=1`) wired into `run_fresh_interval.py`, `run_prepared_restart.py`, `tools/runs/iv1_chain.py`, and all four optional capture producers (`runtime_continuation_control.py`, `partition_routing_patch.py`, `fresh_interval_driver.py`, `prepared_interval_driver.py`, `compact_restart_patch.py`, `private_heat_original_coverage_r2.py`) while keeping `ATLAS_FOCUSED_ARTIFACT_DIR`, failure captures, `differential-proposal-*.json`, and `preheat_gate` coverage intact; move `target_moment` below the `prepared['neumann']` early return in `private_heat_functionals_kernel_r5._face` with lazy observation moments; and reuse `hold()` observation moments (`_try_retain` full-`hold()` reservations with local `_face_result` staging and `held_moments=None` retry fallback) and `_shared_base` / read-only Windows `mmap` inputs (`try_reserve` before allocation with lazy `_stream_shared` pipe fallback) in `functionals_parallel.py` (verified with `verify_u12.py`, `127/127` focused tectonics tests, and coding-safety checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev108 - 2026-12-01

### Optimisations

- Share an outer-arena trajectory `pose_memo` across supports in `differential_geometry._make_mesh_constraint_pose` / `_mesh_posed_support_data` and `differential_mesh.build_differential_mesh`, reuse bounded `8 MiB` `_support_kept` records across `_witness_grid` and `_support_cells` (single decode per support observed on the 176-support fixture), scope `AutomaticEndpoints` CVB workers strictly to the active CVB pass before `_assemble` (`publish_mesh_patch.mesh_options`, `private_heat_original_joined_r8.py`, `joined_endpoint_provider_patch.py`), delete the unread `terms` loop in `exterior_mesh._assemble`, and reuse `(input_size, width_scan)` from `mesh_tables.pack_mesh(..., _defer_freeze=True)` in `CompactMesh.__init__(..., _precomputed_stream=...)` via `live_mesh_patch.finish` while preserving `iter_legacy_json()` for reader and standalone callers (verified with `verify_u11.py` and coding-safety checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev107 - 2026-12-01

### Optimisations

- Restore saved spatial exterior owners on compatible successor intervals in `fresh_interval_driver.py` and `run_fresh_interval.py`, seed full-core successor readers from the pinned root measurement store with `_OptionalSeedUnavailable` diagnostic fallback and exclusive-creation copy cleanup in `reopen_fresh_restart.py` and `_copy_pinned`, parameterise `interface_worker_selection.policy_from_selection` for `stage='pressure'`, and enable `pressure_walls.parallel` with scoped `_kept_back_box` reuse and aligned `PressureWallSession._bind_jobs` in `prepared_interval_driver.py` and `pressure_walls.py` (verified with `verify_u10.py` and coding-safety checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev106 - 2026-12-01

### Optimisations

- Share exact component and triangular token-multiplicity counting in `atlas_shared.formulas.counting.PairQueryCounter`, wire `differential_geometry.py` (`_assemble_partition`, `partition_stream_query_counts`) and `runtime_joined_control.py` (`stream_allowance`), and serialise carried-support partition assembly in `partition_native_patch.py` and `live_partition_patch.py` (verified with `verify_u9.py` and coding-safety checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev105 - 2026-12-01

### Optimisations

- Share one persistent kept-worker `BatchParallelSession` across sequential `endpoint-volumes`, `fixed-walls`, and `moving-interfaces` ALE passes in `dispatch.py`, `selection.py`, `component_volume_auto.py`, `component_volume_parallel.py`, `initial_parallel.py`, and `differential_ale.py` using explicit per-launch `kind`/`width_text`/`batch_seconds`, `_SharedPassSession` keyed `on_wait`/`on_finish` routing and per-pass accounting, live U3 `admit_workers` surplus-worker retirement, observer contention syncing, and confirmed single-contact handoff/fallback while preserving `_enclose` parent visit order and `SpatialALEBounds` canonical issuance (verified on `5/5` `verify_u8.py` suites, `6/6` `test_dispatch_survey_signal.py` + `test_schedule_parent_reasons.py`, and `31/31` coding-safety tests; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev104 - 2026-12-01

### Optimisations

- Flatten `moving_face_moments._gpy_plain` and `_gpy_mul` Decimal jet multiplication using `_GPY_ROWS` corner dispatch, shared `_gpy_zero_corners` tie handling, live directed-context reads, and `p0`/`p1`-before-add evaluation order preserving `Inexact` trap/flag parity (verified on `1,131` parity cases against `0.1.0.dev103`, `21`-round paired subprocess medians Dense `80.86 -> 65.12 us`, Sparse `19.70 -> 10.92 us`, Single × Dense `18.68 -> 10.86 us`, `10/10` `test_geometry_speed_equality.py`, and `31/31` coding-safety tests; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev103 - 2026-12-01

### Optimisations

- Carry complete root `_ray_box` triples and `root_ray_charges` into `_moving_interface_chain_leaf`, memoise the root `physical_leaf` result underneath `_cp_gate` (preserving call-65 and unmet-root reuse with exact `arena.work_units` replay), hoist lazy per-contact `prior_rotations` prefixes, cut metadata, constant lines, and unique-identity preordered edge filtering in `moving_interface_moments.integrate` and `moving_face_moments.integrate`, and narrow `q2_directed._Intervals.div` to a single-pair fast path on identical-representation point intervals (verified on `868` `K1` matrix checks, `10` geometry/tight-predicate-budget/`_cp_gate` call-65/duplicate-cut cases, `33/33` unit tests, and `31/31` coding-safety tests; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev102 - 2026-12-01

### Optimisations

- Decode each support once in `pressure_indexed_patch.current_regions` via `G._posed_support_data` without throwaway `DifferentialMeasure` JSON round-trips or duplicate `support_fields` exports; retain only boundary supports (`retain_compact_by_id`) and evict after each support's last contact in `PreparedDifferentialTrace`; stream compact sizes without materialisation in `SupportRoutingRows.__init__`, cache support-level `constraints_ref` in `_ConstraintRef`, and precompute `_shape_keys` via `D._shape_key(..., memo=...)` during `project_compact`; stream `PartitionV2` `as_native` supports via `_stream_native_support`; and replace `_support_records`'s 4-entry cap with an `8 MiB` detached `BoundedLRUMemo` (verified on 116/116 unit tests and bounded compact/native parity and ledger checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev101 - 2026-12-01

### Optimisations

- Replace `_RotationTable`'s full-wipe eviction with a thread-safe `16 MiB` accounted `BoundedLRUMemo` pool in `wall_measures.py` (`ROTATION_TABLE_CAP_BYTES = 16 << 20`), enable `'a'` and `'b'` rotation reuse by default, and add cross-call reuse with exact `arena.work_units`, `WorkBudget` transient-scope, `arena.keep`, and refusal parity for `T._normal`, `IM._chart` (sharing across `outward_sign`), and proof-order-preserving `IE.zero_area` (`fixed-voxel-wall` after `literals`) and `IE.radial_cap_zero_area` (after `zero_area`), while keeping non-rigid `snapshot-rotated` uncached in `T._normal` (verified on `18/18` unit tests and bounded synthetic parity/tight-budget checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev100 - 2026-12-01

### Optimisations

- Preserve `keep_workers=True`, `stage='ale'`, and `parent_peaks` in `policy_from_selection`, re-evaluate stage-entry worker pool width via `_structural_ceiling` and 4-gate `step_down` in `_Automatic._resources` using a single `MON.reading`/`RG.setting` sample and conservative `logical_budget_final.peak_reserved_bytes` and `real_peak_bytes` bounds, and lift `AutomaticEndpoints._open`'s 2-worker clamp.

### Bugfixes

- Preserve the raw `MON.reading()` in `select_composed` `inputs.machine` alongside `cores` and `effective_available_bytes` under adaptive memory caps, and clear `self.session = None` when `ComponentParallelSession.open()` refuses admission (verified on bounded selection, stage-entry, and 4-gate replay checks; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev99 - 2026-12-01

### Optimisations

- Size fresh and returned rolling-worker batches against the worker's `cutoff_seconds` body limit (`cost + prefix`) from the first launch, share `_price_member` and `_batch_fits` across fresh and pending dispatch, and gate shortcut-dominated windows where duplicated shortcut prefixes match or exceed expected integrator work.

### Bugfixes

- Credit frozen per-member avoided-parent estimates once on successful adoption (`result is not None`) across both cut and uncut `BatchParallelSession` batches, deliver completions directly via `on_finish` onto open scheduler spans, settle after confirmed `session.close()` in `_Rolling.close()`, and separate probation verdicts from visible `waited_seconds` and `avoided_seconds` totals (verified on focused scheduler, dispatch, and retained profile controls; controlled full-interval verification and scientific acceptance remain separate).

## 0.1.0.dev98 - 2026-12-01

### Bugfixes

- Resolve compact spatial state bindings via `owner._bound(spatial_state)` on successor continuation and read compact partition `scope` via `partition_fields` in `CollarWorkflow.advance_spatial`.
- Flush pending canonical bytes in `RecordBuilder.append` before issuing `_BuiltNode` `LogicalIdentity` digests, hold one carrier reference in `PartitionV2.support`, and defer constraint `RecordRef` exports via `_ConstraintRef`.
- Bound rolling leaf totals scratch in `moving_interface_moments.integrate` via shared `volume_bounds._keep_bytes` sizing, restore `_ComplementaryCut` certificate propagation and single-contact `cp_state` across `IM.integrate` and `_refine`, skip zero-area collinear on-cut segments in `_clip`, and keep `_invariant_edge_plane` containment active when `face` is `None`.
- Construct shared pure-dyadic `2^-96` `SO(3, Q)` constraint poses across rotation-segment chains in `_make_mesh_constraint_pose` (booking cached chain entries in the enclosing `B._Arena` and sharing `_pose_edge_cross` with `_constraint_pose`) and check non-positive witness slack before rate scaling in `differential_mesh._compact_witness` (verified on focused boundary, budget, and retained two-cell thermal-overlap checks; full Interval 2 run verification and scientific acceptance remain separate).

## [0.1.0.dev97](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev97) - 2026-11-29

### Tectonics

- Allow diagnostic continuation from a previously adopted interval across execution profiles. Ordinary continuation still requires the current profile. This diagnostic route requires independently established saved-parent provenance.

## [0.1.0.dev96](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev96) - 2026-11-29

### Bugfixes

- Stream restored cell records through the indexed differential-pressure route and reuse the state record already held by the caller.

## [0.1.0.dev95](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev95) - 2026-11-29

### Optimisations

- Reuse sealed ancestor `SegmentStoreV2` page caches across candidate-bound `IntervalStoreSet` opens
  and batch multi-page segment reads into caller-owned buffers before `CollarWorkflow` open.
- Omit discarded canonical root re-rendering in `CompactRecord.from_segment`, dead
  `_saved_certification_expected` ancestry calls, and unused proof-mode partition tuple retention in
  `CollarWorkflow`.
- Run output-only `width_gate.collect_proofs` after parent head reopen, and skip opening unread
  exchange, graph, transport, and heat state records on ordinary non-proving compact spatial reopen.
- Add matched-head `restore_reopened` exterior spatial adoption on scoped compact reopen (reserving
  budget before encoding bytes and caching metadata-only `_stream_stats` per snapshot) instead of
  decoding `iter_legacy_json` streams.
- Validate `PartitionV2._validate_domain` and `_schema_gate` directly via `_Access` views, lazy
  optional scratch rendering, and bounded `tick()` cancellation checks with `RecordRef` fallback
  parity (reducing seeded Interval 1 Step 9 successor reopen to `4.644 s` wall / `3.457 s`
  `mesh-and-support-open` with `0` retained post-close bytes; full two-interval Stage 2 verification
  and scientific acceptance remain separate).

### Bugfixes

- Copy `arrays` into a plain `dict` in `_V3Supports.__init__` so `DerivedSupportColumn` closures do
  not form a reference cycle with `_V3Supports` and retain `CompactMesh` budget allocations on
  close.
- Preserve `SpatialRecordOwner.restore` public admission validation on `restore_state` and
  non-matched reopen paths while routing matched compact workflow reopen through `restore_reopened`.

## [0.1.0.dev94](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev94) - 2026-11-29

### Optimisations

- Removed redundant internal checks across `tectonics/src`: 632 `raise` statements, 160 verification
  call sites, 27 empty validation loops and 13 internal check helpers, including duplicate
  boundary-source identity checks in `heat3d` and `native_transfer`, `start_gate.release_decision`,
  repeated `_verify` calls on already-verified states and internal stage record-schema checks.
  Checks that guard native bounds, concurrency and compare-and-swap, recursive-cache deadlock,
  finite-stock exhaustion (`RetirementExhaustionError`), numerical underflow, mesh inversion,
  physical conservation, reference-tool parity and the 256 accepted-step ceiling remain in place.

### Tools

- Deleted 29 standalone decision-only benchmark and timing scripts under `tectonics/tools/check/`,
  removed timing-only branches and benchmark repetition loops from 36 check runners,
  `run_w01_workflow`, eight `I01` case files and `_column`, and updated
  `tools/verification-checks.json` and workflow documentation to match.
- Removed redundant pre-launch command and package-change refusals in `tools/runs/iv1_chain.py`.
- Retired 46 test files (23 standalone timing and measurement suites and 23 frozen-code identity
  suites), trimmed negative and resealed-record tamper tests and gate lists for removed internal
  checks across `tectonics/tests/`, `tectonics/verify.py` and `check_w11`, and restored live
  physical and conservation test cases in `test_i02_clock`, `test_i02_common_state` and
  `test_i02_exchange` (net 294 `test_*` methods removed across `tectonics/tests/`).

## [0.1.0.dev93](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev93) - 2026-11-29

### Optimisations

- Reused point poses within a component-volume query and replayed the work charge of each repeat.
- Shared a disposable bytecode cache across diagnostic chain steps and their workers within each fresh journal.
- Used compiled convex polygon clipping for eligible interval-producer calls, preserving the exact fallback.
- Used whole-number arithmetic on the binary grid for eligible radial pressure endpoints, with the exact-fraction fallback.
- Corrected END mesh scheduler handoff and excluded the cancellation poll from its numerical timing sample.
- Specialised exact integer unit signs and removed an empty traversal in the plain heat-geometry constructor.
- Grouped initial measurement-cache misses into transactions sized by estimated work, writer duration and available workspace. Each fresh store issues its own receipt hash.

## [0.1.0.dev92](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev92) - 2026-11-28

### Tectonics

- Regional transport sums the material in each cell with plain additions for one or two pieces, which already
  give the correctly rounded sum, and with `math.fsum` over the same products where a cell holds three or more
  pieces of one cohort. The recorded mass and fraction are byte-equal to 0.1.0.dev91; a new test keeps the old
  loop as a reference and compares the bytes.
- Behaviour note: cancellation in the material cell pass is now checked per rectangle and per re-summed row, not
  per grid row.
- Deleted work whose result was discarded after the 0.1.0.dev90 check removal: a rebuilt current geometry and an
  unread interval record in the regional workflow, the exterior operator descriptor call in `collar3d`, repeated
  key reads in spatial and native transfer, a second velocity-source read in thermochemical execution, and the
  discarded projection loop on the compact spatial patch path. Each refusal those lines could raise is still
  raised by the line that follows or by the rewritten condition.

### Tools

- Repaired tests that no longer matched the present code, each asserting at least as much as before: the W11 guard
  check's test list, the history split baselines and the thin-face sliver refusal steps.
- The history split `state_id` pin stays out: the cause of its pole-sign difference is not yet explained.
- Added tests for the water and erosion balance checks restored in 0.1.0.dev91: in-tolerance rounding closes, a
  1e-12 error on each term refuses, and a move between erosion cells that preserves the total refuses.

## [0.1.0.dev91](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev91) - 2026-11-28

### Tools

- Restored checks removed in 0.1.0.dev90 that guard a real case: native and codec size, index and ABI checks, store
  compare-and-swap and replacement checks, exact-arithmetic ceilings, the MPFR zero pivot, non-finite and
  conservation refusals in thermochemistry, water and erosion, length and depth caps, and the finish hull, ledger
  and target checks. Each is restored as the dev89 text, with three exceptions:
  - The transform and underthrust length cap is restored on its own. In dev89 it shared a statement with checks
    that stay removed.
  - The reuse publication boundary is restored at three of its four callers. The release boundary is a
    code-identity check and stays removed.
  - The subduction convergence check now also records `converged` in `statistics['nonlinear']`.
- Deleted work whose only use was a removed check, such as file hashes, identity joins and discarded measurements.
  No caller in the tree reads it.
- Restored 37 of the deleted dev89 tests, those that test a restored check; the other 885 stay deleted.
- Correction to 0.1.0.dev90: counted on the pushed tree, the check removal took out 538 top-level definitions in
  173 modules and deleted 2 modules. The 85 definitions in 50 modules given there counted only part of them.

### Tectonics

- Subduction now records whether each nonlinear solve converged (`converged` in `statistics['nonlinear']`). This
  is a new recorded value, so the records that carry these statistics and their identities change.

## [0.1.0.dev90](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev90) - 2026-11-27

### Tools


- Removed the strict and packaged-release execution modes. Every run executes the same way; `--run-profile`
  selects Debug diagnostics (`stages`, `stacks`, `tree`), and run receipts record `run_mode`. The
  `ATLAS_DEV_STAGE_TIMING` and `ATLAS_PROFILE_SAMPLER` variables and the `--dev-timing` flag are gone. Saved stores
  and projects that carry the old `execution_mode` field still open.

- Runs no longer check their own code. File hashes of Atlas modules, pinned source digests and execution-context
  checks are gone, so a run or a continued state carries on under edited code. Records no longer carry the
  removed code hashes; older records that hold them still read. Checks on stored evidence, input data and
  outside libraries (MPFR) stay.

- Deleted the helpers, constants, imports and locals that only the removed checks used: 85 top-level definitions in
  50 modules, and the imports and local names they left unused. Tests of removed checks are deleted. Definitions
  removed: `_identity`: `_HEAT`, `_HEAT_OTHER_OWNERS`, `_PRIVATE`, `is_private_heat_module`;
  `_private/codecs/compact_contracts`: `BINDING_PAGE_BYTES`, `RECORD_SCHEMA_BYTES`, `validate_segment_budget`;
  `_private/codecs/compact_restart_patch`: `accepts_store`, `workflow_source`; `_private/codecs/heat_ledger_tables`:
  `MAX_FIELDS`, `MAX_FIELD_BYTES`; `_private/codecs/interval_catalog`: `_BASENAME`;
  `_private/codecs/partition_store`: `REFERENCE_KEYS`; `_private/codecs/partition_tables`: `MAX_ROW_ITEMS`;
  `_private/codecs/storage_zstd_backend`: `MAX_DICTIONARIES`, `MAX_DICTIONARY_BYTES`,
  `MAX_RETAINED_DICTIONARY_BYTES`; `_private/integration/geometry/endpoint_geometry_provider`: `CARRY_SHA`;
  `_private/integration/geometry/live_finite_patch`: `is_stocks`; `_private/integration/geometry/live_mesh_patch`:
  `support_sequence`; `_private/integration/geometry/live_spatial_patch`: `is_rows`;
  `_private/integration/geometry/overlap_reader`: `SPEC_FIELDS`; `_private/integration/geometry/publish_mesh_patch`:
  `MARK`; `_private/integration/geometry/spatial_indexed_patch`: `mesh_identity`;
  `_private/integration/heat/compiled_dot`: `_context_settings`, `contexts_ok`;
  `_private/integration/heat/decimal_inventory`: `MAX_DECIMAL_EXPONENT`; `_private/integration/heat/heat_cold_patch`:
  `HEX_SCALAR_LOGICAL`, `RATIONAL_CHUNK_WORK`, `RATIONAL_ROW_BOUND`; `_private/integration/heat/native_issuer`:
  `_TRANSPORT_FIELDS`; `_private/integration/heat/physical_order`: `PREPARED_FIELDS`, `ROW_FIELDS`;
  `_private/integration/heat/snapshot_store`: `MAX_LOGICAL_BYTES`; `_private/integration/historical_admission`:
  `MAX_AUDIT`, `MAX_CAPSULE`, `MAX_DATABASE`; `_private/integration/historical_input_contract`: `CATALOGUE_SCHEMA`,
  `CATALOGUE_SHA256`; `_private/integration/materialise_endpoint`: `check_field_group`;
  `_private/integration/prepared_interval_driver`: `FRESH_JOINED`; `_private/integration/reopen_fresh_restart`:
  `LINEAGE_FIELDS`, `REOPEN_REASON`; `_private/integration/reopen_prepared_restart`: `COMPLETED_FIELDS`,
  `OBSERVED_FIELDS`, `PREPARATIONS`, `PUBLISHED_FIELDS`, `validate_guard`, `validate_producer_accounting`,
  `validate_retained_producer`; `_private/integration/route2_gate`: `PRODUCER_PASS`, `PRODUCER_STOP`;
  `_private/integration/run_fresh_interval`: `WORKFLOW_ENTRY_POINTS`; `_private/integration/run_prepared_restart`:
  `HISTORICAL_SOURCE_MANIFEST_SHA256`; `_private/integration/runtime_compatibility`: `MAX_POLICY_BYTES`;
  `_private/integration/windows_workload_job`: `BREAKAWAY`; `_private/private_heat_original_coverage_r1`:
  `CACHE_SHA`; `history/geological_records`: `_choice`, `_tuple`; `history/planar_projection`: `MAX_PLANAR_POLYGONS`;
  `integration/coupling/driving`: `CENTRAL_RADIAL_PRESSURE`, `SYMMETRY_RELATIVE`;
  `integration/coupling/regional_exchange`: `AUDIT_SCHEMA`; `integration/coupling/strength`: `ORDER_RANGE`;
  `integration/events`: `EVENT_TYPES`; `integration/geometry/dual_measures`: `check_state_cells`;
  `integration/geometry/exact_gmp`: `CEILING_BITS`; `integration/heat/exterior_heat`: `ExteriorThermalCell`,
  `PreparedFiniteExteriorHeat3D`, `_positive_float`; `integration/ledger`: `MAX_APPLIED`, `MAX_EXACT_TEXT`,
  `_COMMIT_FIELDS`, `_EXACT`; `integration/ports`: `D5_PRODUCERS`, `PORTS`, `TEST_PREFIX`; `mechanics/column_loads`:
  `_MAX_COLUMNS`, `_MAX_PHASES`; `plates/deformation_network`: `MAX_NETWORK_INTERVALS`; `plates/fault_slip`:
  `MAX_SLIP_INTERVALS`, `MAX_SLIP_PARCELS`; `plates/reference_dataset`: `PB2002_COUNTS`; `subduction/subduction`:
  `COUPLING_TRACES`; `thermal/thermochemical`: `_BOUND_TOL`.

- Removed the refusals that guarded only against callers or inputs no real run produces, with the tests that asserted
  them. Refusals that guard a native call's sizes or indices, stored or outside input, or a loop exit stay or were
  restored: the remap plan checks, the validate calls, the block-residual refusal (C12069), the transport exponent
  overflow, the sparse fill limit (`INT32_MAX`) and the exits of loops that would otherwise spin. Where a refusal
  went, loops that only it could leave were deleted. The test of a material event overflow is kept. A GMP lease
  resize to its current size now charges nothing.

### Tectonics

- A starting family now writes each face's background wedge by wedge round each province. The region is
  unchanged, but it takes far fewer cells, so family material support records and their identities change.
  This is a declared change of the recorded digest: the material stocks are identical on all 32 world levels
  checked, and an exact proof shows that the wedges cover the old region. Coarse worlds where one face holds a
  whole province now build instead of exceeding the memory budget. World 6 at the wide range now gets past the
  budget, which exposes an existing refusal on the area closure. Its two levels no longer refuse alike, so
  checks C-7 and C-8 each fail for that world until the closure refusal is fixed.
- On a face shared by provinces and a smaller background, the largest province now takes the face's rounding
  and the background is booked at the area of its own cells. Before, the background took the remainder of the
  face's measured area and a thin sliver could miss the area closure by more than 1 part in 10^12. This is a
  declared change of values: on those faces the background's and the largest province's area, mass and volume
  move by the same small area in opposite directions, so family material, support and state records and their
  identities change. No tolerance changed. Eleven development world levels that were refused on the area
  closure now build: level 2 of worlds 2, 3, 4, 6, 7 and 8 at the default range and of 2 and 3 at the wide
  range, both levels of world 4 wide and level 1 of world 6 wide.

### Optimisations

#### Dispatch and execution

- Removed repeated work in geometry indexing, differential and dual geometry, interface moments, exterior heat,
  directed Q2 bounds and thermochemical execution: chart identities, interval ids and nested source checks are
  computed once per call.

### Bugfixes

- The shared material-support allowance (`Support.workspace_bytes`), used by nine memory bookings, now counts
  two bytes per coordinate bit instead of eight. The material-support check booked about five times the memory
  it uses, which refused the 52-plate wide world at level 2 for want of budget; the new
  booking stays at least 1.49 times the measured peak across the dev, size and long-edge worlds at levels 1 and 2.
- Declaring moving material now books its workspace once, at 512 bytes per heat layer, and the material advance
  uses the same allowance. Before, a declaration booked 16 KiB per layer twice and refused the resolved case B
  control at 42 and 84 rows on the default budget; its booking falls from about 340 MiB to 12 MB at 42 rows and
  23 MB at 84 rows, and stays at least 1.36 times the measured peak.

## [0.1.0.dev89](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev89) - 2026-11-27

### Tests

- Two long i04 controls run their independent parts in a second process: the coupled time-refinement control
  falls from 498 to 318 seconds and the reopen control from 377 to 209 seconds, with the same reported values.
## [0.1.0.dev88](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev88) - 2026-11-27

### Tests

- Case B of the i04 controls is split into three classes that run in parallel. The slowest now takes under
  5 minutes (measured at 284 seconds).

## [0.1.0.dev87](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev87) - 2026-11-27

### Tests

- The i04 feedback provenance checks now run as 5 separate units. The longest takes 137 seconds instead of the
  previous 418-second single unit.

## [0.1.0.dev86](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev86) - 2026-11-27

### Tests

- The i04 family review worlds now run as 37 separate units, so the two i04 modules finish in about 22 minutes
  on 5 workers instead of one 71-minute unit.

## [0.1.0.dev85](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev85) - 2026-11-27

### Optimisations

- Differential trace calls no longer build a descriptor that nothing used.
- Differential geometry reuses bounds it has already decoded.
- Thermal and bridge steps drop repeated work.

## [0.1.0.dev84](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev84) - 2026-11-27

### Optimisations

- Advancing the regional inventory no longer re-checks the whole snapshot it has just built. New exported
  accounts keep their sign test, and the 256-interval cap stays.

## [0.1.0.dev83](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev83) - 2026-11-27

### Optimisations

- Saved exterior meshes and width tables no longer carry the trajectory segment list. Three list compares that
  repeated an id compare are removed.

### Pin records

- `private_heat_original_joined_r8._PUBLIC_ACCOUNTS_SHA` changes from
  `86dfeda43e3fdaa8776cf92b9ce67f77e864eed2404415f0fd5d1e8c1fdb5efe` to
  `cf897ac53deaac15f063ec4556a0ac2270fb87b16585eabce43d81a4f41c2021`, because the segment-list removal edits
  `regional_workflow.py`.

## [0.1.0.dev82](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev82) - 2026-11-27

### Optimisations

- Each step's stock record is now hashed as it is built. This removes one encode, one decode, one hash and one
  lease of 8 KiB or more per step.
- Snapshot metadata no longer rebuilds the manifest. Each metadata read with external fields no longer walks
  every array entry or renders, hashes and parses the whole manifest.
- One split now serves both mirror clips. Each hole plane saves one side filter, one row pass, one set of
  crossing points and two reservations.

### Cleanup

- Removed three text patchers that nothing called, all anchored on a function that had already been deleted.

### Pin records

- `owned_assessment_inventory._PINS['exact_gmp.py']` changes from
  `880223a8d807a6dfc4ca3c323923d5ac2db3e02c1f22e289181f88fd25c973a2` to
  `59452e0134b960580bda89adc9e763e30221636752ca0ad6cc5c5b8955d532dd`, because the single-split change edits
  `exact_gmp.py`.
- `owned_interval_assessment.INVENTORY_SHA` changes from
  `d752080fa6b91006ffee8d63f78b2978435f5ac314db19e33c4fad04089f15f9` to
  `c1f571dbd39dd21f6b3e2acaf1b12a6f5880fbcb1dc47e4153536a9d5b03e0d0`, because the pin above edits
  `owned_assessment_inventory.py`.

## [0.1.0.dev81](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev81) - 2026-11-27

### Tests

- Removed eight retired source-inventory and identity tests. Code-identity checks are no longer part of any run
  mode, so these tests were checking records that no longer exist.
- Six refusal tests now expect the messages the solvers give today.
- Removed six imports the deleted tests left unused.

## [0.1.0.dev80](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev80) - 2026-11-27

### Optimisations

- Kept the heat face pool's workers from a pass's main call for its refine call. A kept worker was ready in
  0.002 s, against 3.37 s for a fresh one (measured on dev75), so each refine call saves one pool start. Runs
  with no refine call save nothing.

### Bugfixes

- Fixed the heat face pool refusing every worker when run from a repository checkout, where the shared package
  sits in its own source folder. Such runs had fallen back to computing every face in one process.

## [0.1.0.dev79](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev79) - 2026-11-27

### Optimisations

#### Dispatch and execution

- A kept worker now signals each finished batch on its output pipe. The parent sees a batch finish within about
  1 ms instead of polling for up to 50 ms, and checks for the finished file only on a signal or a survey round.
- Memory readings no longer re-check that a process is alive just after the survey has done so.
- A survey no longer asks again about processes it has already seen alive in the same call.
- Once a worker's record has been verified and owned, the process, start-time and command look-ups are skipped.
  Its figures are still read.

## [0.1.0.dev78](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev78) - 2026-11-27

### Optimisations

#### Repeated checks removed

- `bridges.extract` no longer re-verifies a parent that `step()` has already verified.
- Preseal reads the head metadata directly. `RegionalWorkflow._r2_metadata_chain` is deleted.
- `exterior_state.validate_exchange` reads the stored wall body, which the exchange `result_id` binds, instead of
  restoring it. `WallMeasures.restore` is deleted.

### Pin records

- `private_heat_original_joined_r8._PUBLIC_ACCOUNTS_SHA` (`regional_workflow.py`) changes from
  `87ef361d68310d116eb94106bea8880f13d15e62b8fed92c159925793566a3be` to
  `86dfeda43e3fdaa8776cf92b9ce67f77e864eed2404415f0fd5d1e8c1fdb5efe`, because the metadata-chain removal edits that
  file. The extracted `retained_inventory_accounts` text is unchanged.

## [0.1.0.dev77](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev77) - 2026-11-27

### Tools

- Added `--exclude` to the test runner and to the impact map's `record`. An excluded test, class or module is not
  run, and the unit it belongs to is always selected afterwards. An ID that matches no test is refused before any
  test runs.

## [0.1.0.dev76](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev76) - 2026-11-27

### Tools

- The planner's report now counts the requests the parent process ran itself, with their seconds, grouped by
  the reason that stood when the parent took each one (`parent_reasons`). This measures where parallel work
  falls back to the parent; no scheduling decision changes.

## [0.1.0.dev75](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev75) - 2026-11-27

### Bugfixes

- Fixed the parallel test runner to start its workers with `-B`. The heat worker pool copies its caller's
  interpreter flags and refuses to start without `-B`, so pool tests run through the runner never used the pool:
  every call fell back to the serial route.

## [0.1.0.dev74](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev74) - 2026-11-27

### Tools

- The quick-tests workflow groups branch pushes by commit, so a later push no longer cancels the run of the
  commit before it and every pushed commit gets a finished result. Pull requests still cancel their older run.

## [0.1.0.dev73](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev73) - 2026-11-27

### Optimisations

#### Dispatch and execution

- Budget admission builds each budget's ancestor chain once, when the budget is made, instead of walking and
  sorting it on every reservation. The cyclic-ancestry check that this walk carried is removed, because a
  budget's parent is fixed at creation.

#### Geometry and transport

- Cell geometry is read once per volume certificate instead of once per literal.

## [0.1.0.dev72](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev72) - 2026-11-27

### Optimisations

#### Heat

- Each heat worker prepares the inputs that do not depend on the face once, at worker start. An invalid
  observation is now refused when the worker starts, not at the first face.
- The support basis builds each power from the one before and forms pair products once.
- Residual cell sums are added as a balanced tree instead of one long running sum. This raises the booked
  memory peak from 1.73 GB to 2.10 GB reserved; three record fields carry the new peak.
- The projection audit compares encoded pairs before decoding them.
- The certification kernel computes interval midpoints once.
- A column that is exactly nought is recognised before the first precision rung, so the audit's
  `attempts` list no longer holds the rungs this skips and gains one proof entry instead.

## [0.1.0.dev71](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev71) - 2026-11-27

### Optimisations

#### Geometry and transport

- The moments of a polygon over an annulus are now taken over both disks in one pass that shares the polygon's
  vertex and edge tables, instead of one full pass per disk. The results are the same intervals as before.

## [0.1.0.dev70](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev70) - 2026-11-27

### Optimisations

#### Geometry and transport

- Plate poses along a trajectory are remembered by a digest of their history, so a pose one step longer than
  a remembered one folds in only its new step instead of the whole history again. The memo holds at most
  4,096 entries (oldest first out) and is carried between interval processes in a file beside the store
  folder, never inside it; it is not an input to any result, and the first interval starts empty.

### Pin records

- The fresh-interval driver `_private/integration/run_fresh_interval.py` now loads and saves the pose memo,
  so its profile record changes in this landing (no repin of any existing record): sha256 `f4fa526558a1631eaf2c10b7098eb4d95618875a2440efa74d75053eabb29efb`
  becomes `cbf93a869453436a00577c20a079222ec56931231e7241d6b91b68fa7d8f79d2`.

## [0.1.0.dev69](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev69) - 2026-11-27

### Optimisations

#### Geometry and transport

- Trajectory and support ids are kept as running hashes of the segment list, so issuing an interval hashes
  only its new segment instead of the whole list again. The ids are the same bytes as before; a record
  without a remembered state falls back to hashing the full list.

## [0.1.0.dev68](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev68) - 2026-11-27

### Bugfixes

- Deleted three tests of checks that were removed in earlier landings (a code-change refusal on continued
  thermal state, a mocked step-record source check and a module-list assertion), and updated one expected
  refusal message to the current plan-change wording.

## [0.1.0.dev67](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev67) - 2026-11-27

### Tools

- The quick-tests workflow installs the acceptance requirements (core plus psutil), so test discovery no
  longer stops at a missing psutil import. Tag pushes no longer start a second run of the same commit.

## [0.1.0.dev66](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev66) - 2026-11-27

### Optimisations

#### Geometry and transport

- The exact 3D clip finds the largest and least row while it makes the rows, in place of two more passes:
  1.4% less clip time on 4,000 captured clips. Whole-faces-first and points-by-number orderings were timed
  4% to 6% slower and were not landed.

## [0.1.0.dev65](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev65) - 2026-11-27

### Bugfixes

- Repinned the joined control source and its derived text after the dev54 import move, so the fresh
  interval route loads again. Four source pins had stayed on their pre-dev54 values.

## [0.1.0.dev64](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev64) - 2026-11-27

### Optimisations

#### Geometry and transport

- Removed the publish-time rebuild and comparison of spatial record recipes. One stream of the original
  record now gives its identity and width scan; a proving read still rebuilds the record from its stored
  segments and checks it.

## [0.1.0.dev63](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev63) - 2026-11-27

### Optimisations

#### Storage and restore

- Stopped capturing the mesh and closed graph before each compact restart advance. Nothing read those two
  captures, so each advance now skips encoding and comparing them; only the bounds capture remains.
- Dropped an unused encoder parameter from the legacy mesh table JSON writer. No caller passed it.

## [0.1.0.dev62](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev62) - 2026-11-27

### Bugfixes

- Updated the heat assessment inventory's source pin for `exact_gmp.py` after the dev61 geometry change,
  and the interval assessment's pin of that inventory. On dev61 the heat assessment source check refused.

## [0.1.0.dev61](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev61) - 2026-11-27

### Optimisations

#### Geometry and transport

- Resumed the projection bound's cosine and sinc partial sums when a plane certificate raises the series
  order for the same vertex, endpoint and plane. Skipped terms are still charged at the same rate.
- Remembered the ordered identity of each fan edge within one partition when both ray records are the same.
- Computed Bernstein basis weights for a rotating normal once per degree and applied them to every
  coefficient.
- Skipped exactly-zero pairs in truncated moving-face jet products with one nonzero coefficient on a side.
- Rotated each voxel and owned box into the pose frame once per spatial pressure correction and reused it on
  every wall.
- Added per-process rotation and jet-column tables, off until a byte cap is set from a measured Debug peak.
  Every result, enclosure and refusal is unchanged; equality tests compare each step with the old route.

## [0.1.0.dev60](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev60) - 2026-11-27

### Bugfixes

- Two I03 network and transfer tests now read their W01 case file from the tectonics `cases` folder; the
  packaged fixture folder has no W01 case.

## [0.1.0.dev59](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev59) - 2026-11-27

### Optimisations

#### Geometry and transport

- Sizing a transport graph copy no longer walks the record byte by byte (3.4 s measured in the walk;
  about 8 s in all, estimated).

#### Storage and restore

- Stopped decoding each interval-store chunk again straight after encoding it (0.054 s per store,
  measured).

### Bugfixes

- A reuse-override test now restores the argument list, import path and the Atlas modules it loads, so a
  later test sharing its parallel worker no longer meets modules imported outside the checked loader.

## [0.1.0.dev58](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev58) - 2026-11-27

### Optimisations

#### Geometry and transport

- Hashed the exchange record's composite identity in the same pass that packs it, so initialisation reuses
  that id instead of streaming the record body again. A record naming another state still gets the computed id.
- Collected the packed bytes in one 64 KiB block and ran the cancel check and the hashes once a block instead
  of once a token. The bytes hashed are unchanged; each pack books 64 KiB more at its peak. The saving is not
  yet measured.

## [0.1.0.dev57](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev57) - 2026-11-27

### Optimisations

#### Heat

- Computed the fixed correction allowance once per peak instead of on every reserve. A put reserves again only
  when it released something.
- Checked the exact-arithmetic backend policy once per process, and skipped the lease call when a workspace is
  resized to its current size. Booked amounts and counts are unchanged.
- Updated the source pins of the heat files that hold the two changed files' hashes.

## [0.1.0.dev56](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev56) - 2026-11-27

### Tools

- The test runner's worker count now defaults to the queue ticket's booking (`RUNQ_WORKERS`) when run
  from the queue, and to this machine's cores less two otherwise. An explicit `--workers` still wins.

## [0.1.0.dev55](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev55) - 2026-11-27

### Tectonics

- Reusing a previous run is now a miss and recompute, not a refusal, when the two trees differ in a
  control case file or the previous run has another execution identity. The reader prints the reason,
  writes nothing and exits with code 76, so this run's producer runs instead.
- In a diagnostic tree a failed measurement seed is now a miss: files at the copy target are moved aside,
  never deleted, and run B starts unseeded, still anchored to run A's verdict and adoption for interval 2.

## [0.1.0.dev54](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev54) - 2026-11-27

### Optimisations

#### Dispatch and execution

- The execution identity now comes only from the solver backend, the runtime library record and the package
  version. The package no longer keeps a list of its own source files or hashes them at import, so
  `_application_sources.json` and its checksum file are gone.
- Every cache key, checkpoint id and plan id built from the execution identity misses once and is recomputed.
  No science value moves.
- A file edited without a version change keeps the same identity.
- Removed the installed-module check and the fixture-source check. Test fixtures are now an ordinary
  sub-package.
- Worker startup records no longer carry source bindings.
- Batch workers no longer re-hash the input files that the parent wrote in the same run.
- Removed the mid-run re-hash of the admission helper's own file.

### Bugfixes

- Removed five calls to a context method that the dev52 regroup had dropped; the fresh-interval, restart
  and heat-restore routes stopped there.
- Reusing a previous run now refuses when that run was computed under another execution identity, or
  when the two code trees differ in a control case file (it names the files).
- Prepared restarts made before this version do not reopen after it; none is planned or queued. Older run
  folders and history stores were not searched for one.
- A measurement store made before this version cannot seed a run made after it.
- The chain driver finds the shared package in a source checkout and hashes the selected package tree once
  per run for the overlap sources.

## [0.1.0.dev53](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev53) - 2026-11-27

### Bugfixes

- Updated the W11 invalidation selection to check that changes to inputs, parameters or backend
  still invalidate cached execution results after the source-edit test was retired.
- Fixed W11 scale evidence validation to use the native and tool digests checked at admission and
  the full declared shared-source list. Older receipts still need matching source and runtime bindings.

## [0.1.0.dev52](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev52) - 2026-11-27

### Tectonics

- Moved the maintained tectonics package into `tectonics/src` and grouped modules by scientific stage.
  The installed package keeps the supported tectonics entry points.
- Shared unsigned spherical arc calculations across the geometry, transport, heat and reference callers.
  The driving minor-arc check, Voronoi edge construction and public ring sampling retain their existing
  angle variants.
- Shared the conversion from plain longitude and latitude to Cartesian directions.
- Preserved stored event bindings when reading prior material transfers. Fresh events still establish
  their own bindings.
- This release changed behaviour as well as layout (entry corrected after review):
  - Removed most code-identity and source checks (ruling 1809). Execution identity schema v6 covers the backend,
    runtime versions, fixture binding and declared source pins, not code or source bytes. Run drivers, geometry
    readers, endpoint checkpoints and parallel release no longer re-hash sources. The check in
    `regional/heat3d.py` remained.
  - Reuse persists only for declared builds. Fixture and dispatch source digests come from the manifest.
  - An exact area tie in a plate merge or ridge jump is now refused unless a parent is prescribed. Restore
    keeps the old rule.
  - New exact overlap and uncovered-region tests, with a clipping budget, in integration support and bridges.
    Family-issued cells skip the integer, canonical and convex checks. Straight-transform donor planes and
    projective carry now use the fragment's measured area. Their equivalence to the old tests is not proved.
  - The fresh-interval driver gained an optional `--require-heat-pool` gate.
  - Arc lengths use the chord form `2·atan2(|d|,|s|)`, and the heat update adds its increment directly.
    Results can differ at rounding level.

### Tools

- Grouped tectonics launchers, checks and reports by purpose and updated the documented commands.
- Unified quick test discovery around the maintained tectonics layout. Registered slow methods are
  reported as omitted.
- Bound adaptive convection resume and reporting to the selected case and reference data. A legacy run
  keeps its original configuration ID and receipt chain.
- Reused the assessment receipt binding between the W10 capacity assessment and the W11 reader.

### Optimisations

- Carried the declared solver identity through matching solver contexts and workers. The cache uses a
  separate key for the new execution identity.
- Reused the funded regional solve plan for the final two forces in the junction test while keeping all
  eight solves.
- Reused the physical heat update when constructing the new temperature and energy change.
- Reused authenticated support identifiers during single-worker dispatch.
- Kept the selected source binding through installed Fresh and Prepared startup and removed repeated
  source-tree scans.
- Removed readbacks after writing adaptive receipts and the prepared checkpoint copy. Adaptive receipt
  links use the bytes passed to the atomic write.
- Removed timed source rescans from overlap idle waits. Initial source loading and live guard checks
  remain.
- Removed unused per-tree checkpoint hashes and carried the accepted verdict and adoption digests
  through the driver. The combined checkpoint digest remains.

### Bugfixes

- Resolved spherical layout ownership after validating the atlas and its boundaries.

## [0.1.0.dev51](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev51) - 2026-11-26

### Optimisations

- Reused the authenticated source identity for the lifetime of a frozen execution context.
- Reused startup source digests at worker readiness and checked only newly loaded names during face
  processing. Worker result admission keeps its independent checks.
- Reused the selected GMP version pair when reporting runtime facts.
- Reused the profiling row lookup for repeated source paths.
- Reused the source inventory during heat interval assessment.
- Carried the source bindings proved by the same heat operation through FINISH.
- Reused the accepted area and mass calculations in free-surface processing.
- Reused one funded zero vector during flexure setup.
- Reused the current residual norm in the mimetic precision solve.
- Carried the first request digest through regional history processing.
- Dropped discarded masked-geometry digests and kept the digest used by the evidence record.


## Changes recorded 21 to 26 November 2026, released by 0.1.0.dev51

These entries were written without a version and shipped by the `v0.1.0.dev51` tag; earlier version sections may repeat some of them.

### Tools

- Added quick tests that run on every push and pull request. Static checks and the optimised snapshot
  tests must pass. The older package tier reports its results only.
- Documented the target folders, module skeleton, file moves and code retirement rules.
- Extended the public-path check to scan the planned `shared/` folder once it exists.
- Added a scratch landing command that captures and seals diagnostic END outputs for later comparison.
- Added a scratch landing command for saved-output comparison. The comparator preserves strict failures
  and limits a historical exception to its approved pair.
- Added a scratch landing command that binds the exact source diff and comparison result in a repeatable
  preparation receipt.
- Added an optional one-cell finite-stock adoption check for the collar identity path.

### Tectonics

- Moved exact arithmetic selection into `atlas_shared`. Tectonics still chooses the backend at the first
  request, and issued geometry and heat workers bind it from their selected packages.
- Declared the existing `gmpy2==2.3.2` requirement in `atlas_shared`.

### Optimisations

#### Dispatch and execution

- Reused shared validation, record-writing, geometry and worker helpers in the optimised snapshot.
  Caller-specific calculations are retained where sharing would change the route or add work.
- Reused normalised heat-worker receipts.
- Reused dispatch input digests.
- Reused diagnostic sidecar identities.
- Passed the checked mapped-worker binding into the worker continuation call.
- Removed a repeated positivity assertion from runtime compatibility checks. Funded scratch stays live
  through the last evidence read.
- Reused the two verified native products in W12's direct reports. Graph reporting keeps its own copies.

#### Geometry and transport

- Removed common box values from the differential geometry sort key. Supports within each voxel are
  ordered by the remaining support fields.
- Evaluated admitted subduction transport quadrature points directly with the shared basis value
  routine. Standalone and transport evaluation retain their numerical order.
- Reused a clipping incidence result within each moving-face and moving-interface cut. The scalar and
  signed moving-face checks matched outputs and work budgets, with 20 and 32 fewer incidence calls
  respectively.
- Reused exact moving-face paths.
- Reused the active-edge order.
- Skipped unused rational conversions under the existing work budgets.
- Reused admitted native face records.
- Reused belt edge endpoints and lookup maps.
- Reused spherical face identifiers and projective transforms.
- Used the verified finite-stock registry identifier in differential geometry without decoding the whole
  definition.
- Reused exact operand values for joined finite stocks. Public preparation keeps its eager copies.
- Decoded the just-issued graph and stock inputs together in legacy finite transport.
- Borrowed the support's decoded rays for owner-edge identities and the angular proof.
- Read three vertices per face in end-mesh classifiers and issued the full rings.
- Reused the issued offer duration, offer ID and outbound volume array in coarse exterior transport.
- Reused each selected face deviation in geometric circulation's positive transfers and kept separate
  output lists.
- Reused the issued wall measure ID across the rigid workflow's ordered flow, geometry and thermal
  checks.
- Reused the matched exact-string ID in the unindexed endpoint scan.
- Used the already admitted initial interval or midpoint in the moving-interface reduced-line caller.
- Removed a repeated incidence check from exterior mortar issuance.
- Removed a repeated exact-rate check from coaxial pose rounding.
- Read the same immutable parent once in spatial enclosure and kept both late owner checks.
- Reused the producer's positive width in the native cap.
- Used one index lookup per boundary in END piece construction.
- Reused immutable inventory coverage for fresh funded partitions.
- Reused the checked outward width in differential mesh builders and looked up each row once.
- Reused the exact fractions and paired rows issued by geometry producers in native closure and mimetic
  moments. Physical identities and workspace checks still apply.
- Reused derived affine extrema for boxed wall lines.
- Carried the exponent used to construct the quantum in coaxial rounding.
- Used the enclosure's terminal two-operand bound in legacy routing diagnostics.
- Reused the caller's geometry type check in boundary projection.
- Computed finite-arc invariants once per arc in both package layouts and preserved each point's
  reduction order.
- Computed each scalar–endpoint product once in WP23 rational rotation and Bernstein bounds.
- Shared exact triangle weights through degree eight between static and moving-face moment integrals.
- Moved the planar geometry cancellation exception import out of its per-check path in both layouts.

#### Regional mechanics and workflow

- Carried decoded material pieces through pressure and strength assembly.
- Reused radial Picard plan metadata.
- Reused the first column thickness during temperature recovery in the reference-prism pressure and
  strength ports.
- Reused admitted physical fields, inventory and native map descriptors in funded regional evolution.
- Shared the checked mechanical request descriptors with context and effect checks in both package
  layouts.
- Used the volume map's bound source in radial strength.
- Reused the admitted coefficient digest in the viscosity factor path.
- Used the validated state descriptor for the first surface rate.
- Reused the bound map's issued radius and stored patch coverage in radial strength.
- Used the already capped immutable history when saving a regional workflow.
- Reused the selected side in regional wall preparation.
- Reused the issued pose descriptor in regional pose preparation.
- Reused validated fields in history producers.
- Carried the issued layout, catalogue, boundary stocks and checked W07 terminal energy through regional
  runs. Public and restored entry points retain their checks.
- Carried already admitted inventory bindings through concrete funded owners.
- Used the validated prefix and its one new receipt in fresh W08 issuance.

#### Storage and restore

- Reused detached metadata during issued-ledger history scans in the optimised snapshot and maintained
  wheel. External commit implementations retain both independent reads.
- Removed eight trailing scratch-holder assertions from historical snapshot transfers. The holders still
  live through transfer or generator close, and source verification stays in place.
- Removed the write-time decode of newly encoded array chunks. Cold reads, concurrent-write checks and
  atomic publication retain their checks.
- Reused admitted chunk metadata.
- Reused bounded storage reads.
- Reused history checkpoint keys.
- Reused raw capture digests.
- Kept detached arrays in regional history packs and borrowed their same-pack catalogue digests.
- Carried the verified shape, bytes and digest into issuance during late snapshot restore.
- Reused the checkpoint ID in the stable history codec.
- Skipped an unused regional copy in the stable history codec.
- Borrowed detached arrays and checked catalogue digests in the stable regional pack.
- Passed the verified shape, bytes and digest to the private issuer in stable W07 restore.
- Used the shared read-only opener to initialise session verification for both historical roles.
- Reused the canonical bytes of checked metadata when converting and reopening compact partitions.
- Fetched bounded metadata and bytes in one query for stable cold chunk reads.
- Reused the checked manifest body on interval candidate writes.
- Skipped decoding a raw miss on interval candidate writes only when the admitted payload is the same
  bytes object.
- Used one query for each root and index read in the dedicated bounded candidate reader.
- Built raw chunks from admitted bytes. Transformed candidates retain their verification.
- Retained the read-only history opener's exact authenticated settings for the live session check.
- Capped historical admission audit rows once before allocating the owner.
- Borrowed the already sized sealed subtree in compact record export. Container and memo-subtree bounds
  still apply.
- Reused enclosing depth admission for scalar rows. Container and memo-subtree bounds still apply.
- Removed repeated positive-size assertions from transfer scratch storage. Its reservations stay in
  place.
- Verified both pinned historical raw files and decoded only the mapped totals in the q297 END
  correspondence path. The standalone totals reader retains full decode and validation.

#### Heat

- Removed repeat plan validation at joined heat finish exit. Entry still fully validates the plan, and
  exit retains live owner and cancellation checks. The focused finish check matched endpoint bytes and
  preserved four refusal cases.
- Reused thermal face values.
- Reused the checked physical-column view from material admission in thermal column assembly.
- Reused compact mesh metric seals in both indexed heat restore routes.
- Reused admitted issuer metadata at heat completion. Caller-owned receipt copies and live source checks
  stay in place.
- Carried the checked legacy heat fixture selection into lookup.
- Reused canonical metadata bytes in compact heat saves.
- Removed the second compact column publishing block bound after minimum-size admission.
- Removed a redundant heat physical-order count assertion before workspace admission.
- Reused admitted compact rows in issued heat ordering.
- Omitted unused HIGH restore energy reads in issued heat ordering.
- Removed the repeated sparse heat ordering inventory bound.
- Passed the reference prism's checked boundary shapes directly in both package layouts. Standalone
  boundary and ordering calls retain their checks.
- Validated the already parsed physical columns and terminal target in detached heat restore without
  repeating their encodes.
- Reused checked dimensions in sparse factor admission.
- Passed the audit's factor count into the LOW solve.
- Carried the forward heat issuer's sealed numerical input into projection. Independent projection calls
  retain the full identity, temperature and face checks.
- Reused the exact paired rounding widths already measured for the same shapes in endpoint inventory.
- Reused the returned-string width bounded by earlier scratch admission in decimal inventory.
- Reused the admitted boundary dictionary and conductivity type checks in heat geometry.

### Bugfixes

- Fixed the hosted quick-test jobs to install their pinned dependencies.
- Fixed three hosted quick tests that depended on which form of the temporary path the machine reports.
- Streamed the checked cell identifiers of persisted shared-mesh heat ledgers into the canonical result
  hash. A bounded save and reopen matched the independent result ID and rejected incorrect or missing
  mesh bindings.

### Evidence

- Paired checks covered scalar and signed moving-face bounds, thermal mesh closure, pressure and
  strength, belt line assembly, native-face contact dispatch, array round trips, history restore,
  capture and worker receipt handling.
- The installed one-shot mapped worker exited cleanly and returned exactly the serial endpoint bytes in
  its verified receipt and funded result.
- The isolated finite-arc kernel matched output bits and reduced warmed kernel medians by 4–43% across
  six cases with 1–4,096 points and 4 or 96 arcs. Whole-simulation performance, scientific acceptance
  and production acceptance remain open.
- Strict graph comparison of the Unit 4 baseline against the preceding snapshot failed on four
  source-fingerprint pairs. The 1,989 substitutions were accepted for this pair only. Stored
  identifiers, the full partition and all 2,016 ordered supports matched.
- The fresh diagnostic chain passed all eight steps on the Unit 4 baseline. Six admitted heat workers
  computed all 5,315 faces and exited cleanly without fallback.
- Retained the [bounded i02 timing rerun](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/i02-workflow-timing-r13.json) as historical
  evidence for `dcc1fc4`. Runtime cleanup changed 22 i02 timing bindings. The retired evidence register recorded
  their historical scope.
- Retained the [clean Windows installation](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/environment-install-r2.json) as
  historical evidence for `dcc1fc4`. The install included gmpy2 2.3.2.
- Runtime cleanup changed the shared heat source bound by three I01 controls. The evidence register
  records their historical scope.

## 0.1.0.dev50 - 2026-11-26

### Tectonics

- Moved rolling scheduling for endpoint, wall and interface workers into the shared execution package.
- Moved single-contact job selection and its cost model into the shared scheduler.
- Shared the checks and result ownership used to restore joined heat state from cold storage or RAM.

### Optimisations

- Removed a second walk of the budget ancestry when funding a parallel batch owner.
- Reused the checked catalogue path when reading an interval catalogue image.
- Reused authenticated producer records when admitting an overlap reader.
- Read the durable finalisation gate once while checking it against the producer's four recorded pins.
- Reused the validated root verdict and runner identity when seeding interval one.
- Reused the authenticated root-runner hash in both stock seal paths.
- Reused the frozen heat-source identity during restore.
- Reused the validated packed-array edge span when walking record children.
- Reused stored enthalpy array views throughout the heat endpoint loop.
- Used the transported-cell index to reject duplicate cell IDs before field access.
- Carried the policy, source inventories, manifests and evidence already authenticated at prepared
  admission into the materialisation receipt.
- Reused the startup code identity throughout scheduler timing. Timing still checks live runtime and
  instrumentation changes.
- Sorted eligible positions once per paying-set search in the shared scheduler.
- Reused the checked ledger ancestry paths during worker fit preflight.
- Checked each required interval catalogue path once before using its saved file stat.

### Bugfixes

- Bounded the memory used to read wide maps during cold restore. Cancelled reads now release their
  temporary allocations.
- Kept interrupted one-shot worker returns available for retry and cleared each return only after it
  succeeded.
- Isolated the heat-plan content identity test so a reused worker cannot load the wrong copy of the
  tectonics package.

## 0.1.0.dev49 - 2026-11-26

### Tools

- Capture public development source and runtime information once when writing a binding.
- Fingerprint the same source bytes the public development and R12 loaders compile.
- Check late public development imports against the verified source list before they execute.
- Bind each profile result to the requested run and require its status to match the child process exit.
- Reuse verified loader identities inside each development smoke run.

## 0.1.0.dev48 - 2026-11-26

### Optimisations

- Consolidated the heat FINISH entry into the active implementation. It admits getter allocations
  before extraction and reuses the maximum operand width for exact equality checks.

## 0.1.0.dev47 - 2026-11-26

### Tectonics

- Removed the unused fixed-Cartesian belt solver from the working snapshot. Its shared solver
  dependencies and frozen historical implementation remain available.

## 0.1.0.dev46 - 2026-11-26

### Tectonics

- Removed the obsolete first-generation factory, piece assembly and provider adapter for diagnostic
  END capture. The active second-generation capture route remains in use.

## 0.1.0.dev45 - 2026-11-26

### Documentation

- Clarified what the tools, tectonics features and optimisations do in earlier changelog entries,
  including how regional models exchange results with the spherical plate network and how supplied
  plate splits, merges and ridge jumps are recorded.

## [0.1.0.dev44](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev44) - 2026-11-21

### Changed

- Made the graph, partition, owner, funding, bounds and geometry identifiers digests of each record's
  content. Code changes that move no values leave these identifiers intact. On load, a stored record's
  digest is still checked against its bytes.
- Bound a continued state and a solver's starting guess to the code that made them, outside the
  identifiers. A resumed or warm-started run under changed code is refused.
- Switched the profiling stack sampler off unless `ATLAS_PROFILE_SAMPLER=1`.
- Reissued the end pins for the new identity.

### Added

- Added tests that verify content-derived identifiers stay stable when the underlying data stay the
  same.
- Added tests for the record that carries content-derived identifiers and their bindings.
- Added tests of the identity rules for the moved records.
- Added tests that verify the profiling stack sampler stays off unless enabled.
- Updated two repository tests to pass the continued state's code identity.

### Notes

- The graph and partition identifiers and every identifier hashed from them move once at this version,
  affecting 14,582 of 42,126 identifier values in the reference chain. Each maps one to one except the
  old graph identifier, which was also the digest of its stored bytes. It splits into a content
  identifier and a byte digest.
- Decoded results equal dev43's apart from the identifiers and digests. No floating-point value differs.
- A build differing only by a comment gives the same identifiers.
- The reference chains took 1,536 s and, after resuming from a stop, 1,263 s plus a reused first step.
  Dev43 took 1,445 s. The second chain was at least as fast as dev43. Most of the first chain's extra
  time was in one root build.
- A resumed run reuses its stored first step under the same code. A changed build is refused before it
  starts.
- A changed build with its own valid pins and layout was never used to resume a stopped run, so a run
  never reached that identity check. The guard tests cover it.
- Old-store admission remains unproven by a run.

## [0.1.0.dev43](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev43) - 2026-11-20

### Changed

- Left four scheduling-only modules for machine measurement and work placement out of the run identity.
  A scheduling change alone no longer needs a new capture, new pins or cold caches.
- Changed the execution module to read the core count itself, so no kernel reads a value from a listed
  module.
- Reissued the end provider, end factory, runner and source table pins for the new identity.
- Removed internal reference numbers from code comments and kept the reasons.

### Added

- Added a test of the arithmetic runtime and the listed modules in the identity record.
- Added a test that a reuse override is refused in a proof run.

### Notes

- The reference chain took 1,445 s against 1,486 s for dev42 on the same machine.
- Decoded results equal dev42's apart from known identifiers and digests.

## [0.1.0.dev42](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev42) - 2026-11-20

Covers 21 Sep to 20 Nov 2026 (234 commits).

### Added

- Added the W01 to W08 tectonics chain and its I01 to I05 integration.
- Added a closed spherical network with shared plate boundaries, moved by supplied rotations while
  conserving material transfer.
- Added bridges that pass part of the spherical plate network to a regional model and return results to
  the same support and forcing.
- Added support for supplied plate splits, merges and ridge jumps, committed with the intervals they
  end.
- Added a matrix-free multigrid option for 3D regional Stokes solves, applying the velocity equations
  without storing the full matrix.
- Added the tectonics roadmap (`docs/ATLAS_ROADMAP.md`).
- Added completion plans 01 to 25 and their reviewed successors. They cover admission generation,
  preservation guards, heat correctness, comparison and extraction tools, geometry parity and restart
  validators.
- Started the optimisation programme to reduce repeated computation and storage work under existing
  numerical checks.
- Added measured geometry workers.
- Added measured heat workers.
- Added a compiled path for the directed-rounding dot products used in heat certificates. The numerical
  method and acceptance tolerances stay the same.
- Reduced heat arithmetic under the optimisation programme.
- Reduced pressure arithmetic under the optimisation programme.
- Added bounded lookahead to keep endpoint workers busy while preserving serial adoption order.
- Added lazy reads of the carried-start fields needed by each spatial operation, with a bounded
  whole-row fallback.
- Added optional reuse of verified pages between read batches of the same view, subject to freshness and
  memory bounds.
- Added a files query store that the prepared-state constructor declares for the snapshot loader.
- Added working snapshots of the optimisation package from 13 Nov, with issued pins and source tables
  for each batch and for the first and second result-moving breaks.
- Added the differential geometry phase with measured machine resources.
- Added offline development tools.
- Added local review tool guidance.

### Changed

- Replaced order-dependent sums with accurate, fixed-order reductions. Results across geometry, heat,
  cohorts, plates and regional reductions are independent of identifiers, labels and traversal order.
- Kept root, geometry and heat workers between batches.
- Ran source checks once per heat worker.
- Ran the heat predictor beside reconstruction.
- Moved self-checks and audits that repeated earlier proofs into tests and proof mode.
- Ran save-time equations only with proofs on.
- Reused issued rows, registries, trusted inputs, validated fields and fresh history results already
  computed upstream on the run route.
- Consolidated the documentation for status and entry points, method guides, the optimisation catalogue
  and category contracts.
- Checked out text with LF line endings everywhere.

### Fixed

- Fixed the LF receipt writers after the 28 and 29 Sep reviews.
- Fixed successor receipts after the 28 and 29 Sep reviews.
- Fixed the guard that checks candidate bytes against the evidence register before commit, following the
  28 and 29 Sep reviews.
- Fixed Windows R5 recovery after the 28 and 29 Sep reviews.
- Fixed public development defects from the 28 and 29 Sep reviews.
- Fixed exact heat capacity projection.
- Fixed decimal representation.
- Fixed power-plane traces.
- Fixed cached heat support keys.
- Fixed allocation refusal so it propagates without changing the numerical method.
- Fixed force range handling.
- Fixed history readers.
- Fixed proposal selection.
- Fixed junction operand order.
- Fixed ring edge reductions.
- Verified the checkpoint partition ID before compact restore.

### Removed

- Retired redundant reports.
- Removed repeated checks found by the repeated-work sweep.
- Removed duplicate dispatch checks.
- Removed duplicate measurement checks.
- Removed a redundant reconstruction assertion.
- Removed obsolete experiments.
- Removed obsolete receipts.
- Removed duplicate sources.
- Removed the sanitisation hash catalogue.

### Notes

- Sealed-mesh reuse stays disabled.
- Plan06 ships with D5 disabled.
- R4 acceptance is paused.

## [0.1.0.dev41](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev41) - 2026-09-21

- Added a velocity multigrid stage to the variable-viscosity Stokes solve for R4.4.

## [0.1.0.dev40](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev40) - 2026-09-21

- Changed the R4.4 convection settings to shorten the run time.
- Changed the generator registries to shorten the run time.

## [0.1.0.dev39](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev39) - 2026-09-21

- Added Anderson starts to the R4.4 convection cases.
- Added nonlinear starts to the R4.4 convection cases.
- Added cross-step starts to the R4.4 convection cases.
- Added preconditioner reuse to the R4.4 convection cases.
- Added source verification to the R4.4 convection cases.
- Added an R4.4 convection campaign example.

## [0.1.0.dev30](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev30) - 2026-09-19

- Added the R4.1 Stokes cases with review records.
- Added the R4.2 thermochemical cases with review records.
- Added the R4.3 variable-viscosity Stokes cases with review records.

## [0.1.0.dev25](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev25) - 2026-09-19

- Added R3 physical closure cases for local rock rheology and retained mechanical memory.
- Added the tectonics licence.
- Added the repository licensing page.

## [0.1.0.dev23](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev23) - 2026-09-19

- Changed the optimisation reference to remove repeated material.
- Added third-party notices.
- Added test records for the cleanup.

## [0.1.0.dev22](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev22) - 2026-09-18

- Added R1 plate reference data with its use policy.
- Added R2 precursor cases for plate-independent initial material volumes and temperature sampling.
- Added an R2 execution case that checks scaling against the original numerical tolerances and
  whole-request inventories.
- Optimised R2 execution by pruning candidates conservatively and admitting independent batches. The
  governing equations stay the same.

## [0.1.0.dev20](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev20) - 2026-09-18

- Added W01 boundary cases.
- Added W01 cases for the coordinate frames and rotations used to describe geological geometry and
  motion.
- Added W01 Earth material cases.
- Added W01 cases for describing starting geology before running the physical models.
- Added W01 geometry cases.
- Added the plate reference case.
- Extended the tectonics README.

## [0.1.0.dev10](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev10) - 2026-09-17

- Completed W02 material transport.
- Completed W02 regional transport, including material cohorts and their histories across regional
  cells.
- Added W02 optimisation foundations.

## [0.1.0.dev1](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev1) - 2026-09-17

- Added the tectonics plan.
- Added the optimisation reference covering execution costs, resource accounting and methods for
  avoiding repeated work.
- Added bounded, deduplicated array persistence with memory and storage measurements.
- Changed the remake kernels to validate their inputs.

## [0.1.0.dev0](https://github.com/Atlantispy/atlas/releases/tag/v0.1.0.dev0) - 2026-09-16

- Added the tectonics remake package.
- Documented its mathematical foundations.
- Added foundation cases.
- Added voxel storage notes.
