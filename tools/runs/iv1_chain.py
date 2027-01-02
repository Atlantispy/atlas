"""#91 Slice 2c (dev239): Resume resumes, never redoes. Each package_change keeps_* family (queries, enclosure,
heat_faces, measurements) is kept when the record leaves it out (KEPT_BY_DEFAULT); false is the explicit discard.
A package change continuation, which resumes no producer part way, still takes no resumed measurements.

Fast-loop r39 = r38 (e67f5afe) + design diffgeom-phase-optimisation-r1 section MA (G3, G6, G7, G13): the
  package's machine monitor and resources gate, loaded by path from the package root the chain runs, replace
  the driver's own copies. A start waits for the gate's start_need (was gate_bytes, the same bytes); free memory
  is the monitor's. Launches no longer sample cores. The optional legacy cores_sample_seconds is ignored.
  The halved idle count and GetSystemTimes branch are gone. CHECK3
  holds the guard to the limits its own receipt records and the floor to the gate's (the 12 GiB and 1 GiB go).
Fast-loop r38 = r37 (18c7cfa7) + design driver-r38-heat-width-r1 (0edbd2d9; decisions 1548-1550): the heat pool's
  width is the launch's own. check_pool takes the width the run recorded and requires every kept call to have run under it. The
  configuration's heat_workers stays as decision 1044's standard count and is compared with nothing (E-4 dropped).
Fast-loop r37 = r36 (2c25ac57) + design end-content-pin-r1 (74842d46) s3 build B: F3 checks the content pairs.
Fast-loop r36 = r33 (ee1224fb) + design interpreter-hash-once-r1 (4e0f2c94; decisions 1093, 1094).
  IH     the bind pins the interpreter copy twice: tree_sha256 (full hash, as before) and listing_sha256 (each
         file's path, size and modification time in nanoseconds; no file opened), from interpreter_pin. At chain
         start and on a resume interpreter_checks makes the listing: equal to the config's, tree_sha256 is the
         config's pin and no file of the tree is opened; otherwise, or with no listing_sha256 in the config, the
         tree is hashed in full as in r33 and a difference stops with r33's message. pre_checks.interpreter keeps
         its fields and gains verified_by ('listing' or 'hash') and listing_sha256; the resume key reads
         tree_sha256 only, so a run verified by listing and one verified by hash resume each other.
         Not caught (Reviewer N-1): a file changed with its size and time both put back; no step hashes the
         installed packages' .py files. A copy or disk that does not keep times only loses the saving (N-3).

Fast-loop r33 = r32 (db9e93c8) + requirements 2f05ebed items 4 and 11 (Designer on N-66) and N-65.
  N-65   superseded in dev308. The old saving-unit declaration is absent. Outside stops retain an unproved marker.
  item 4 at a pause (PAUSED or STEP_LIMIT_REACHED) the completed-heat folder of an interval producer journaled as
         passed is not a leftover whatever keep_query_leftovers says: it stays in place, is not listed as taken and
         does not brand the pause. A package change still moves it aside (r26 F-5); at any other stop the r24 and
         F-13 rules hold, and the key keeps its meaning for a stopped step's entries.

Fast-loop r32 = r31 (aacfc0bb) + decisions 818 and 821 (design step5-save-as-it-goes-r1 bba06377 s7b).
  B-1    a stop from outside is told by the earlier journal: RUNNING or INTERRUPTED with no failed exit of a step
         (and, through the release, every recorded identity dead). Such a resume on an unchanged package (resume key
         equal) is unbranded only when every kind of save point the arm holds is in OUTSIDE_STOP_PROVED, a table from
         kind to {ticket, arm, revisions}, empty here: a one-line revision enters a kind after its real kill (818, 821).
         The brand and journal name the stop and the kinds not proved. An unbranded resume
         journals the stop, the digests and each kind's ticket, arm and unit revisions.
         F-13 (N-20): a saved result (query entries, the completed-heat folder) is listed as taken only when the first
         launch is the interval producer that reads it (the measurement store: step 1, as S-1 already holds); a
         passed step's outputs held in place are not taken beyond the step itself, so they do not brand a pause.
  F-14   the release listing also looks for the package root and the interpreter root; the resuming driver and the
         processes above it are left out by id, a process above only if created before the one below it (831).
  821    The journal temporary is forced before rename. In-place reuse now trusts finished outputs.
         Moved and data-only saves check recorded outputs at entrance and stop on damage.
  B-2    a STEP_LIMIT_REACHED journal (stop_after) is a pause too: its resume is held to the same proof against the
         digests of its own start check. A pause request still in the journal folder at the chain's end is renamed
         .void (pause_void), so a later resume on that home does not pause on it (N-15). A pause exits 75, not 3
         (833: abort() ends with 3 on Windows).

Fast-loop r31 = r30 (70b3de5e) + B-1 and B-2 (decisions 808, 811, 815; ruling 27a; design step5-save-as-it-goes-r1
s7b; Reviewer Addenda 21-23, F-11).
  B-1    once, before the first launched step (or at the end when every step was reused), a resume that took a step
         or left a saved result in place (kept units, query leftovers, the stopped measurement store named, the
         completed-heat folder) is branded resume-after-stop with the change none and what it took, unless it is a
         proved pause (B-2) at a clean boundary. Under a package change today's brand stands. A resume that took
         nothing is a fresh run on the same home: not branded. Until the real kill-and-resume run passes (815) every
         stop that is not a recorded pause is branded; lifting that needs a new revision.
  B-2    a pause request (PAUSE-REQUEST.json, schema atlas.chain-pause-request.r1, reason, utc) in the journal folder
         is looked for before each launch. A valid one: renamed .taken, the pause journaled (request hash, the step it
         stopped before, the package and interpreter tree digests of this run's start check), status PAUSED, exit 75.
         A malformed one is renamed .refused, journaled under pause_refused, and the chain runs on. The resume of a
         PAUSED journal proves both digests equal to the pause record's (new check), else needs a recorded package
         change (then branded as a fix) or stops: a person decides.

Fast-loop r30 = r29 (08356940) + R-2, R-3, R-4 (decision 789; design step5-save-as-it-goes-r1 eec33b8e s7b), F-9
(Reviewer Addendum 20) and the Designer's lead 777:
  R-2    A released last passing step without a checkpoint can take one after acceptance
         (resume.checkpoint_taken). Only unfinished checks run again. See R-4 for overlap.
  R-3    a reader-files-only change whose first launch is not step 7 or 8 no longer stops: reader_files_only is dropped
         for this resume (resume.reader_files_only_dropped) and the chain runs as under an ordinary package change
         (D-1b, D-3). A step reused as recorded under reader files only before that point stops: a person decides.
  R-4    an overlapped pair's producer that passed, whose reader did not pass, is reused with
         no checkpoint of its own; its reader runs alone by the sequential route, and r19's K-2 sets the stopped
         reader's files aside (resume.pair_producer_kept).
  F-9    S-1's words go only to a tree that takes them: config member takes_resumed_measurements (default false; a
         ticket sets it for a tree made with make_s1_measurements_r1). Otherwise resume.measurements says so.
  777    package_change_checks takes the package tree's members from package_checks' hash of the same run when its
         digest is the pre-check's (one hash of the package tree per resume, not two).

Fast-loop r29 = r28 (0667eb0f) + R-1 and the driver half of S-1 (decision 764; design
step5-save-as-it-goes-r1 3942586a s7b, s7c; conditions 750, 753, 757):
  R-1a   after a kill, the package tree's time test runs after the resume key; under a recorded package change whose
         checks passed in full for this resume (P-1 earlier tree, new hashes, put-back tree; P-2) those checks stand
         in its place (resume.release.package). The interpreter tree keeps the time test always.
  R-1b   a RUNNING/INTERRUPTED journal without a person's release record: on a diagnostic tree without capture the
         driver releases it itself when (1) the process listing succeeds, is not empty and names no earlier journal
         folder or tree, and (2) every process identity the earlier journal recorded ({pid, created_ticks}: the
         driver's own, each launched step's, each probe's, an overlapped pair's tracking) is gone. A launch with no
         identity (every journal before r29) needs a person's record, as today; so does a proof or real tree and a
         capture. The record (atlas.chain-release.driver.r1: journal hash, the resume's config, listing time,
         identities tested) is written to the new journal folder and pinned in resume.release. The driver records
         its identity at its start, each step's child from Popen, each probe's before it is waited on.
  S-1    a resume whose first launch is step 1 names the stopped attempt's measurement folder, as settle moved it
         aside, to the producer (--resume-measurements, added_argv; resume.measurements): only with an equal resume
         key, no package change (F-6) unless its record says keeps_measurements (with its reason, as keeps_queries),
         a diagnostic tree and no capture. Needs a package with the S-1 patch (make_s1_measurements_r1.py).
  Not built: the heavy lock note (V-4; no lock path in the config); a Release chain (this driver launches none).

Fast-loop r28 = r27 (0769b792) with D-10's refusal text naming a change of reader files only.

Fast-loop r27 = r26 (ae04e8fe) + D-3, driver half (decisions 726, 731; step5-save-as-it-goes-r1 95d8a008 s2):
under a package change other than reader files only step 5 starts seeded and names the earlier profile
(--reuse-previous-run, --reuse-previous-run-sha256) as added_argv; P-5 retired; intervals 2 is refused only after a
change of reader files only (D-10; D-7 lifted). Needs a package with the D-3 patch (make_d3_seed_across_r1.py).

Fast-loop r26 = r25 (b90b6eb5) + F-5 (decision 723; Reviewer Addendum 2): the completed-heat folder is moved
aside under any package change, also one whose record says keeps_queries. Later: it stays when the record says
keeps_heat_faces (with keeps_heat_faces_reason), and after a producer that failed, as the queries do.

Fast-loop r25 = r24 (251efc5f) + F-4 (Reviewer Addendum 1): under a package change other than reader files only,
a step recorded as failed is not reused; it and the later steps run again.

Fast-loop r24 = r23 (1e044605) + U-1 (decisions 709, 716; step5-save-as-it-goes-r1 098861a9 s2-s3):
  D-1    a resume across a package change keeps a brand file already in the home (it begins with the banner) and
         records the new reason with the earlier one as `also`; another file at that name is refused.
  HEAT   a resume moves the step's completed-heat folder aside unless the query entries are kept.

Fast-loop r23 = r22 (e8a7b524) + U-3 (decision 710; step5-save-as-it-goes-r1 098861a9 s4; review N-6):
  KQ     issue record package_change.keeps_queries (bool, default false; true from Slice 2c) and, when true, keeps_queries_reason (a
         non-empty string: the fix reviewer's reason that no changed file can alter a geometry query's result).
         With it and keep_query_leftovers true, a resume across that change leaves the stopped step's query
         entries in place and journals their count, as MSS does without a change. Both are journaled in
         resume.package_change. Without it, as r22: the query leftovers are set aside.

Fast-loop r22 = r21 (9f981a6d) with one condition (decision 623; next-producer-open-r1 b75a96cd s5a, D-10): with
`intervals` 2 every package change is refused before the first launch, also one of reader files only.

Fast-loop r21 = r20 (4cd88a82), extended in #124 for optional config key `intervals` (positive integer >= 1,
default 1; originally decision 593, next-producer-open-r1 s5a): for each k >= 2, steps 4k+1..4k+4 run interval k
(`--interval k`; the producer gets `--parent-adopted-sha256` = adopted-interval-{k-1:04d}.json's journaled digest;
folders run-interval-{k:04d} and reader-interval-{k:04d}; bookings interval{k} and reader-interval{k}; CHECK3 under
journal key check3_interval{k}, keeping check3 for k=1 and check3_interval2 for k=2). Refused with capture,
continuation, stop_after or overlap; refused before any launch when step 5 would run unseeded. A resume step with no
earlier entry says so in resume.reason. Absent or 1: r20. Optional `open_proofs` true: --open-proofs on producer
commands only (steps 4k+1); refused with resume_from or capture.
Set `full_core` true to request --full-core on the independent reader and finaliser.
This choice survives restart, unlike producer open_proofs. `overlap` takes effect only with `full_core` true.
A failed full reader proof stops the chain at finalisation even with `record_failed_steps` enabled.

Fast-loop r20 = r19 (01349b50) + optional config key `stop_after` = '1-root-producer': step 1 runs and is
checked and checkpointed as before, then the chain ends STEP_LIMIT_REACHED (exit 0); only on a fresh sequential run
(no resume_from, capture or overlap). Decision 568 (Worker 1's step-1 replay).

Fast-loop r19 = r18 (242ee0a6) + settle() holds every leftover when the last reused step is a producer with no
checkpoint, except its reader's own units, which are set aside (decision 467, Reviewer K-2; step 5's
undeclared sealed store member was set aside).

Fast-loop r18 = r17 (a9ce45a5) + settle() holds a leftover that is an output of a step reused in this journal
(place 3) instead of refusing it as a passed step's output (decision 458; previously refused a passed, uncheckpointed
step 5 producer). The refusal stands for every other passed step's output.

Fast-loop r17 = r16 (2818f47d) + the CHECK3 reader pin moved to reader r4 (decision 448; equal reread-bracket
stamps accepted, order by sequence): CHECK3_READER_SHA only.

Fast-loop r16 = r15 build r5 (75b7b77f) + recheck-removal-r1 s5 D1-D3 (decision 328; C4, ND26, ND24, ND38):
  D1     no tree hash at a passed step or at a resume: a checkpoint lists each file with its size
         (tree_inventory(hashed=False)). Settle uses it to identify leftovers and unfinished adoption.
  D2     unchanged() is gone: the pin validated when the receipt was read is handed on as it is.
  D3     run A's measurement store is not hashed by the driver; the receipt's record of it is still tested.
  D1c    settle_continuation journals file counts and bytes for the three trees.
  D4     not built: layout_check_r1.py checks more than the start checks (fast-loop-r16/NOTES.md).

Fast-loop r15 = r14 (3f2a339e) + the recording switch together with the overlap (driver-r15-switch-with-overlap-r1
29462209, decision 322; review W-3, P-1 to P-3, Q-1 to Q-3):
  E1     an overlap with record_failed_steps is no longer refused at configuration (capture still refuses the switch).
  E2     a pair's reader exit code goes through place 1 (recorded when the switch is on); a pair's producer exit code
         is still refused: the pair stops and a resume records it (place 3) and runs the reader as an ordinary step.
  E3     a recorded pair reader gets no checkpoint (r12), so its passed producer gets its own, with the pair's mark:
         a resume still reuses the two together. No route hands it a producer that is itself recorded or reused (P-1).
  E4    no gate for a producer recorded at place 2 while its reader waits: the pair stops; a resume runs the reader.
  E5    step 5's CHECK3 receiving: a refusal is recorded when the switch is on (every step 5); a reused step 5 with no
         receiving file on disk is received for the first time. P-6 (a package change) stays r14's refusal.
  With the switch off nothing changes.

Fast-loop r14 = r13 (2c222b75) + mid-step saving + RUNQ out of the resume key + P-6 + errata 1 s5 B7 + R-5
(mid-step-saving-r1 8565a7f2, decisions 267, 297-300, review M-1, M-4, M-5; resume-after-pin-change-r1 s2 P-6;
end-check-removal-r1 errata 1 s5, decision 275; r12 build review R-5):
  MSS    optional config key `keep_query_leftovers` (bool). True: a resume's settle leaves the stopped step's query
         entries (files of the queries tree beyond the last reused checkpoint) where they are and journals their
         count; the store tests each entry when asked for it (ruling 7). Never across a package change (M-1, taken
         further; decision 299); there, and when absent or false, as r13. The checkpointed query files are still
         required unchanged; `final` still refuses any leftover.
  RUNQ   the resume key compares the audited environment without the queue's own RUNQ_* values (decision 298) or
         ATLAS_RESOURCES; both are still journaled.
  B7     the package files are hashed once at the start: record_check reads RECORD's digests against tree_digest's
         (S-6b), sizes by stat. C4 (errata 1 s5) is the checkpoint of the three run trees in `passed`, not a package
         hash: no package tree is hashed after a step in r13, so nothing is removed (notes).
  R-5    capture with record_failed_steps is refused at configuration.
  P-6    under a package change (RP) a reused step 5 is not received again: its journaled CHECK3 receiving record is
         read by its journaled hash and used as it is (resume-after-pin-change-r1 s2, decision 300, ruling 7). An
         ordinary resume and a continuation receive again, as r13.

Fast-loop r13 = r12 (08f9543a) + the o4 overlap stage + K43 (wired-arm-r1 s4; end-check-removal-r1 errata 1 s3;
decisions 273, 275, 292):
  O4     optional config key `overlap` {stages, wait_seconds, wait_basis, bookings, helpers} (chain_overlap_r4.py
         86f02d4b): absent, every stage runs as in r12. A listed stage launches its producer and an admitted-ahead
         reader together; the producer's checks (CHECK3 receiving included) run before the gate is published. The
         pair is journaled as its two real steps plus a `<N>-<mode>-overlap` record reuse passes over; one checkpoint,
         taken after both ended, covers both (`pair`); a resume reuses a pair whole or stops. A refused reader start
         gate runs the reader afterwards as an ordinary step. The first-launch work is one method for both routes.
         Refused at configuration: an `interval` overlap with capture.
  K43    no end-of-run re-checks and no profile hash or probe before each launch: the start checks (install_checks
         'pre', the config, profile and driver pins) are the checks. The journal has no post_checks; the resume key
         compares start values only (a journal's post_check_failure still reuses nothing); P-1 and P-4 read the
         earlier journal's start values only.

Fast-loop r12 = r11 (32f1d146) + recording a FAILED earlier step, driver only (failed-step-recording-r1 1256c6f3,
decisions 278, 285, 290; review notes S-5, S-6, S-7):
  REC    config `record_failed_steps` (bool, required; schema r11). Tests of how a step ended go through `prior`: off,
         refused as before; on, recorded neutrally in the journal's `recorded` list and the run branded (brand_recorded:
         an existing brand is kept, S-7). Place 1 a step's exit code; place 2 check_receipt's status, errors and
         reserved bytes; place 3 a resume reuses an ended, non-passed step whose command and outputs hold (no
         checkpoint; its exit recorded). A unit holding a reused step's output is kept (resume.kept). Items a step's
         own record (reopen.json, reopen-final.json) lists as `recorded` are copied into its entry and recorded. A
         recorded step gets no checkpoint. Reader and finalise launches get --record-failed-prior when on, journaled
         as added_argv, never part of the compared command. The end is COMPLETED_RECORDED when anything was recorded.
         A missing output, the data tests and the driver's own readings still stop. No cap test here (decision 290).
  S-5    a resume or continuation from a journal holding `recorded` items or a brand, or from a home holding the brand
         file, is branded before its first step.
  RFO    issue record package_change.reader_files_only true: step 5 compared seeded; a launched finalise gets
         --reuse-previous-run <earlier profile> --reuse-previous-run-sha256 <hash> (added_argv); the first launch must
         be 7-interval-finalise or 8-interval-adopt, else the chain stops before launching anything.

Fast-loop r11 = r10 + resume after a reviewed pin change, driver only (resume-after-pin-change-r1 6f9eda1c + errata 1
4822c40d; errata 2 0fd5dd01 changes the run sequence only):
  RP     a resume whose earlier journal's package tree differs from this run's, and whose pinned issue record's
         `package_change` names that earlier tree, may reuse steps 1-4 only if: P-1 the present table with the
         named files' old hashes put back digests to the earlier tree at its start and end; P-2 the earlier
         profile is the journaled one and equals this profile as data; P-3 each reused
         command is equal once the two profile words are set aside; P-4 reused receipts carry the earlier
         journal's execution identity and the earlier profile as producer identity;
         P-5 step 5 runs unseeded. Any failed test stops the chain; no member, or another earlier tree: today's
         rule. An earlier journal without check3_selection stops. Such a run is branded NOT SCIENTIFICALLY
         PERMISSIBLE (journal key on every save, file in the run's home, printed lines). Not with a continuation.

Fast-loop r10 = r9 + the capture mode, driver only (capture-route-r1 c48a3977 + errata 1 f712b0d0; errata 2
f3ff84cb withdraws its section 5):
  CAP    config `capture` (bool; refused with a continuation). Issue test F3 as in an ordinary run. Before step
         5 starts, the failure record must be absent (C-1). Step 5 exiting 0 stops
         at once, unaccepted. Step 5 exiting non-zero is judged before the closing checks: status CAPTURED and a
         `capture` block only for the provider's own id refusal with ids that differ from the record's; else
         STOPPED with the reason. Exit code stays 1 for all but PASS.

Fast-loop r9 = r8 (266aed41) + two edits, driver only (driver-save-retry-r1 129d4b73 + errata 1 51bb83a6):
  E2     save retries os.replace on PermissionError (any open handle on the journal refuses it), 0.2 s apart for up
         to 30 s, then raises as before; the full text stays in CHAIN-JOURNAL.tmp. Journal key save_retries counts
         saves that had to wait.
  E1     an unexpected exception's stop also journals stop_traceback; a ChainStop gets none.

Fast-loop r8 = r7 (df689a38) + one change, driver only (when the job guard kills the tree, the journal stays RUNNING):
  K9     config `resume_release` {path, sha256} (else null): resume_from may name a RUNNING/INTERRUPTED journal only
         with a release record (schema atlas.chain-release.r1: journal_sha256 = resume_from's sha, ticket, killed_utc,
         reason), and only while no live process's command line names the earlier journal directory or the attempt,
         store or queries tree (one process listing; a failed or empty listing refuses). Review C1's end-of-run key,
         which a killed run never writes, is replaced for such a journal by: no file in the package or interpreter
         tree has mtime or ctime at or after the earlier run's start. R1/R2 otherwise unchanged; journaled as
         resume.release.

Fast-loop r7 = r6 (800e6277) + two changes, driver only:
  K7     decision 68: CHECK3 is journaled neutrally: reader r3 (status RECORDED plus measured values) and the journal
         key `check3` = {status RECORDED, measured values}; no NOT_ESTABLISHED/FAIL wording and no CHECK3 final
         label (the run's label is PASS). diagnostic_only true / scientific_acceptance false unless the measured
         heat peak is below the reread peak (heat_peak_below_reread_peak True). Replaces K4's labels.
  K8     Reviewer r2 ruling (DIAGNOSTIC): check_pool's largest-call condition (all configured workers computed faces)
         is journaled as heat_pool.largest_call_all_workers_computed instead of stopping.

Fast-loop r6 = r5 (1ef9203d) + one fix (Reviewer r5 F1): the all-or-none rule reads `covers` from the earlier
journal, so a resume_key difference or a step-1 reuse failure refuses too (r5 read it from the last reused step's
checkpoint, None before the first reuse, and would rerun everything and set the retained trees aside).

Fast-loop r5 = r4 (1bb1c489) + one change, driver only (Reviewer F1):
  K5     in continuation, once step 5's acceptance and the CHECK3 receive have passed, one checkpoint of the three
         trees (R2's form) marks every retained step passed (`covers` = steps 1-5), so a stop in steps 6-8 leaves a
         journal that resumes by R1/R2 (from step 6) instead of losing the route. A resume uses that checkpoint for
         all five steps or refuses. It keeps the recorded CHECK3 reception.

Fast-loop r4 = r3 (91bc1f87) + two changes, driver only:
  K3     the CHECK3 reader is r2 (d97d45a0, Michael decision 47): a reread group of < 2 samples or a bracket shorter
         than the cadence is NOT_ESTABLISHED.
  K4     a CHECK3 comparison never stops the chain (Michael decision 48: diagnostic checks do not stop runs). PASS,
         NOT_ESTABLISHED and FAIL are journaled as check3_comparison; steps 6-8 run; the final label names a non-PASS
         status (PASS_DIAGNOSTIC_CHECK3_NOT_ESTABLISHED / PASS_DIAGNOSTIC_CHECK3_FAIL_RECORDED, diagnostic_only true,
         scientific_acceptance false). The reader's integrity refusals still stop (INVALID_EVIDENCE).

Fast-loop r3 = r2 (58a9a1fc) + two changes, driver only:
  K1     config continuation true (with resume_from): continue an r4 journal that STOPPED only at the interval CHECK3
         comparison, with steps 1-5 journaled as passed. Steps 1-5 are reused without checkpoints (r4 has none): each
         one's command, expected output names and the run-wide key must match. Acceptance runs once
         and the CHECK3 receive writes check3-received-r2.json before steps 6-8 launch.
  K2     F3 refuses an issue record whose status is not REVIEWED (decision 45 item 1).

Fast-loop r2 = r1 (770218b2, reviewed) + W4 and review C1, driver only:
  F3     before run B can launch: issue_record (pinned, with the grid path run B reads) names the live issued-label
         pins issued for this grid, and the
         grid hashes to GRID_SHA with the pinned graph/partition ids.
  F2/F4  superseded: reused entries carry the producing journal's identity without reopening finished receipts.
  C1     the resume key must also equal the earlier journal's post_checks (r13 K43: withdrawn); a post_check_failure
         reuses nothing.

Fast-loop r1 (W1+W2), driver only:
  F5/F6  before the first launch: disk headroom for one usual-size store, staging and the query quota.
  R2     After acceptance, passed() marks the step accepted and records any checkpoint due.
  R1     Reuse follows the journal in order while commands, expected output names and the resume
         key permit it. A released interruption can owe a checkpoint. Before launching, settle
         identifies leftovers and protects adopted files, verdicts and outputs of passed steps.

Additive r3c: the interval producer must cross the accepted CHECK3 recording reader before its independent reader.
No journal selects executable code or authorises its own clock (1954: recorder and reached-source bindings cut).
Root mode keeps its original semantics.
Source/runtime/native clock/bootstrap qualification and final selected input bindings remain prerequisites.

IV1 chain r3b: one admitted ticket, the eight guarded fresh-route steps, fail closed.

    <interpreter root>/python.exe -B -I tools/runs/iv1_chain.py --config CHAIN-CONFIG.json --config-sha256 SHA

Order (fresh route; the build has no launcher). Both routes come from the config (r5: producer
atlas_runtime.py fresh, reader atlas_tectonics/_private/integration/reopen_fresh_restart.py):
  1 root producer   <producer route> --mode root --launch
  2 root reader     <reader route> --mode root --launch
  3 root finalise   <reader route> --mode root --finalise
  4 root adopt      <reader route> --mode root --adopt
  5-8               the same for --mode interval (run B)

r2 keeps every r1 rule and binds no build: package, interpreter, .pth, delivery, entries, routes and
the optional layout tool are all pinned in the config. New in r2: any reparse point is refused
(st_file_attributes), roots included; the package top level is exact (RT-1); RECORD maps one-to-one
onto the package tree (pip --target records scripts as ../../bin/) and duplicate rows are refused
(L3); suffix checks ignore case (L1); PYTHONUSERBASE is refused at launch (L2); the steps' python
must be a file of the pinned interpreter tree; the .pth set and its single line are checked, or
their absence required; a producer-style probe (no -I, PYTHON* stripped) must show hash seed 0,
-B, no user site-packages and sys.path inside the two trees; idle cores come from GetSystemTimes
when psutil is absent.

New in r3, for r6's heat call records (keyed on field names; mapped against the fix chat's cand-r1 pool and the
R6-1 changes of its cand-r3, see MAPPED and r3/FIELD-MAP-r1.md): the configuration must declare
ATLAS_HEAT_WORKERS_STRICT=1; run B must record heat_workers_strict true and register the 'heat-worker-fallback'
stage (run A, which advances nothing, is judged only when it records the flag); no pass may fall back (no phase
row or stage naming it; the registered name in observed_stages is not one); the pool must record no worker
problem, event or caller work, and every kept call ran strict in at least two workers (r6 pools no serial call
without a fallback, so r2's serial-by-design branch is gone); H3 rows report NOT_BOUND only while no assembly
observer is bound, and every worker that computes faces must report the compiled route (r3b: boundary-power
faces aside, below). R6-1 (strict passing with no
worker computing): a cand-r1-lineage pool leaves no record of a call that never starts workers, so its records
cannot close R6-1 and the configuration pins the heat pool member reviewed as R6-1-closed at the seal (heat_pool;
refuter F1). cand-r3 records such a call as a worker problem with an event (refused here) and raises under strict
(a FAILED receipt); the backstop stays that every configured worker computed faces in the largest call.

New in r3b (pre-review IV1-r3-1, IV1-r3-2): a worker whose faces in a call were all boundary-power (Neumann) faces
never loads H3, because the kernel returns their prescribed transfer first (functionals_kernel_owned _face :201-205), so it reports
NOT_OBSERVED. Such workers are accepted only while together they computed no more faces than the call has Neumann
faces (faces - to_reconstruct); every other worker that computed faces must report 'compiled'. Scope: the fresh
route, whose driver registers the fallback stage. A prepared migrated interval records no observed_stages (cand-r5
prepared_interval_driver.py :422-436), so run B's stage rule refuses it; IV2+ on that route needs a chain revision.
Line references cite pool r4 144c6386 (cand-r5, the final set) and the fresh driver 1245987e (cand-r1 to cand-r5).

TC conditions (TC-DECISIONS-r1.md): no automatic retry and nothing deleted on a stop.
The journal records each step's command, exit, status and output hashes. Launches add times and free RAM.
Optional commit_interval combines guarded reading with post-exit publication. Its synthetic finalise and
adopt steps retain distinct checkpoints. Install checks before (r13 K43: not after); pool checks
only between steps; a bounded wait for each launch's start-gate RAM. Standard library only.
"""
import argparse
import copy
import ctypes
import errno
import functools
import gzip
import hashlib
import importlib.util                                    # r39: monitor and gate
import itertools
import json
import math                                              # o4: overlap config
import os
import operator
import re
import secrets                                           # o4: gate nonce
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import traceback
import types                                             # o4: helper loading
from datetime import datetime, timezone
from pathlib import Path

CONFIG_SCHEMA = 'atlas.iv1-chain-config.r11'                           # r12: + record_failed_steps
FIRST_LAUNCH = ('7-interval-finalise', '8-interval-adopt')             # RFO: the only steps a reader-files-only resume launches
CONTINUE_FROM = 'atlas.iv1-chain-journal.r4'                           # K1: the one journal shape continued
CONTINUE_STOP = 'interval CHECK3 sampled comparison failed'            # K1: the one stop continued (r3 and earlier)
CHECK3_MEASURED = {'heat_peak_tree_rss_bytes', 'heat_samples', 'reread_peak_tree_rss_bytes', 'reread_samples',  # K7
                   'reread_bracket_ns', 'sample_interval_ns', 'comparison_decidable', 'heat_peak_below_reread_peak'}
RETAINED = ('1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt', '5-interval-producer')
UPGRADE = 'cross_version_upgrade'        # a package_change record's mode: an older save on an updated build
REVIEWED = 'REVIEWED'                                                  # K2: the issue record status F3 accepts
JOURNAL_SCHEMA = 'atlas.iv1-chain-journal.r7'
JOURNAL_EVENTS_NAME = 'CHAIN-JOURNAL.events.jsonl'
CHAIN_VALIDITY = {'production_acceptance': False, 'scientific_acceptance': False, 'experimental': True}
EARLIER_SCHEMAS = ('atlas.iv1-chain-journal.r4', 'atlas.iv1-chain-journal.r5', 'atlas.iv1-chain-journal.r6',
                   JOURNAL_SCHEMA)   # r4 has no checkpoints, so nothing is reused
SELECTED_FIRST = 'import sys; sys.path[:0] = sys.argv[1:]\n'    # a probe's words: selected_pythonpath_roots
LIMITS_PROBE = (SELECTED_FIRST + 'import json\n'
                'from atlas_tectonics._private.integration import run_prepared_restart as R\n'
                'from atlas_tectonics._private.integration.geometry import endpoint_factory as E\n'
                'print(json.dumps({**{k: R.COMPACT_STORE_LIMITS[k] for k in ("max_store_bytes", "max_staging_bytes")}, '
                '"grid_sha": E.GRID_SHA}))')
OWNED = ('adopted-', 'reader-verdict-')  # leftovers of these names are never moved: a person decides
SAVE_TRIES, SAVE_WAIT_SECONDS = 150, .2     # 30 s: any open handle on the journal refuses the replace (WinError 5)
REPARSE = stat.FILE_ATTRIBUTE_REPARSE_POINT
SEALED = {'root': 'SEALED_ROOT_AWAITING_READER', 'interval': 'SEALED_INTERVAL_AWAITING_READER'}
REOPENED = {'root': 'PASS_ROOT_REOPENED_PENDING_FINALISE', 'interval': 'PASS_INTERVAL_REOPENED_PENDING_FINALISE'}
READER_PASS = {'root': 'PASS_ROOT_INDEPENDENT_REOPEN', 'interval': 'PASS_INTERVAL_INDEPENDENT_REOPEN'}
ADOPTED = 'ADOPTED_AFTER_INDEPENDENT_READER'
COMMIT_READER_PASS = {'root': 'PASS_ROOT_COMMIT_RECORDS', 'interval': 'PASS_INTERVAL_COMMIT_RECORDS'}
COMMIT_ADOPTED = 'ADOPTED_AFTER_COMMIT_RECORDS'
ADOPTED_STATUSES = frozenset((ADOPTED, COMMIT_ADOPTED))
PHASES = ('producer', 'reader', 'finalise', 'adopt')
STRICT = 'ATLAS_HEAT_WORKERS_STRICT'                     # pool strict(): unset or '' off, '1' on, anything else fails
FALLBACK_STAGE = 'heat-worker-fallback'                  # the guard's phase when a pass falls back (driver _stages)
OBSERVERS = ('ATLAS_PLAN15_ASSEMBLY_CONTRACT', 'ATLAS_PLAN15_ASSEMBLY_CONTRACT_SHA256')   # pool _observer_bound()
BOUND_ROW = ('native_binding_costs', 'native_binding_parent')          # a bound worker's admission (pool r4 :1248-1256)
BINDING_ERRORS = ('native_binding_error', 'native_binding_cleanup_error')
MAPPED = ('cand-r1 pool 6402bfca3fa7a4ff8d71187fbf91db4cf997d84ba42233f3570768b029c587fd and driver '
          '1245987e7b2b4ea8587208589d734de7a109aa7d890dbb39237a88a05a4e4d18, with the R6-1 changes of cand-r3 pool '
          'a00568259054b8722638ab334d4c1913017aaabc99971ec293ee76f1a2424a22 (field names; r3/FIELD-MAP-r1.md); '
          're-verified against pool r4 144c6386012b2e4aec9c5d5cb8658df06925cb216265a77573343fa3f886aeb3 (cand-r5)')
FIELDS = {'schema', 'python', 'interpreter', 'package', 'pth', 'delivery', 'entries', 'routes', 'layout_check',
          'environment', 'profile', 'journal_directory', 'bookings', 'heat_workers', 'heat_pool', 'ram_wait_seconds',
          'ram_poll_seconds', 'check3', 'resume_from',
          'issue_record', 'continuation', 'resume_release', 'capture', 'record_failed_steps'}
CAPTURE_FAILURE = 'thermal-mesh-failure-01.json.gz'      # JC:406: the joined control's END failure record (run-interval)
CAPTURE_ERROR = 'issued closure or partition identity differs'          # PRV:151: the provider's own id refusal
AUDITED = ('ATLAS_', 'RUNQ_', 'OMP_', 'OPENBLAS_', 'MKL_', 'NUMEXPR_', 'PYTHONHASHSEED')  # journaled child environment
AUDITED_EXACT = ('NUMBA_DISABLE_JIT', 'NUMBA_CACHE_DIR')
THREADS = ('OMP_NUM_THREADS', 'OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')
PROBE = ('import json, os, site, sys; u = site.getusersitepackages(); print(json.dumps({'
         '"executable": sys.executable, "prefix": sys.prefix, "base_prefix": sys.base_prefix, "path": sys.path[1:], '
         '"hash_randomization": sys.flags.hash_randomization, "dont_write_bytecode": sys.flags.dont_write_bytecode, '
         '"enable_user_site": site.ENABLE_USER_SITE, "user_site": u, "user_site_exists": os.path.exists(u)}))')


IDENTITY_PROBE = (
    SELECTED_FIRST +
    'import hashlib, json, atlas_tectonics as a, atlas_tectonics.integration.reuse as r\n'
    'with r.ExecutionContext("scipy") as c:\n'
    '    rt = json.dumps({"schema": "atlas.kernel-execution.v7", "backend": c.backend, '
    '"runtime": c._runtime}, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")\n'
    '    print(json.dumps({**c.provenance, "runtime_sha256": hashlib.sha256(rt).hexdigest(), '
    '"version": a.__version__}))'
)


def validate_intervals(intervals=1):
    require(type(intervals) is int and intervals >= 1, 'intervals must be a positive integer (>= 1)')
    return intervals


def stage_name(k):
    return 'root' if k == 0 else 'interval' if k == 1 else f'interval{k}'


def _stage_index_or_none(stage):
    if type(stage) is not str:
        return None
    if stage == 'root':
        return 0
    if stage == 'interval':
        return 1
    if stage.startswith('interval'):
        tail = stage[8:]
        if tail and tail.isascii() and tail.isdigit() and tail[0] != '0':
            value = int(tail)
            if value >= 2:
                return value
    return None


def stage_index(stage):
    value = _stage_index_or_none(stage)
    require(value is not None, f'invalid chain stage name: {stage!r}')
    return value


def stage_mode(stage):
    return 'root' if stage_index(stage) == 0 else 'interval'


def check3_key(k):
    return 'check3' if k == 1 else f'check3_interval{k}'


def booking_stages(intervals=1):
    n = validate_intervals(intervals)
    return tuple(stage for k in range(n + 1) for mode in (stage_name(k),) for stage in (mode, f'reader-{mode}'))


def interval_steps(k):
    mode = stage_name(k)
    return tuple(f'{k*4+index}-{mode}-{phase}' for index, phase in enumerate(PHASES, 1))


def chain_steps(intervals=1):
    n = validate_intervals(intervals)
    return tuple(step for k in range(n + 1) for step in interval_steps(k))


def _parse_step(name, *, allow_overlap=False):
    parts = name.split('-') if type(name) is str else []
    if len(parts) != 3 or not parts[0] or not parts[0].isascii() or not parts[0].isdigit() or parts[0][0] == '0':
        return None
    k = _stage_index_or_none(parts[1])
    if k is None:
        return None
    number = int(parts[0])
    if parts[2] in PHASES:
        if number != k * 4 + PHASES.index(parts[2]) + 1:
            return None
        return number, k, parts[1], parts[2]
    if allow_overlap and parts[2] == 'overlap' and number == k * 4 + 1:
        return number, k, parts[1], parts[2]
    return None


def is_step(name, intervals=1):
    n = validate_intervals(intervals)
    parsed = _parse_step(name)
    return parsed is not None and parsed[1] <= n


def step_number(name):
    parsed = _parse_step(name, allow_overlap=True)
    require(parsed is not None, f'invalid chain step name: {name!r}')
    return parsed[0]


def step_interval(name):
    parsed = _parse_step(name, allow_overlap=True)
    require(parsed is not None, f'invalid chain step name: {name!r}')
    return parsed[1]


def complete_adopted_intervals(steps):
    count = 0
    while (count + 1) * 4 <= len(steps):
        chunk = steps[count * 4:(count + 1) * 4]
        if ([s.get('step') for s in chunk] == list(interval_steps(count))
                and all(passed_in(s) and type(s.get('checkpoint')) is dict for s in chunk)):
            count += 1
        else:
            break
    return count


def folder(kind, stage):
    """r21: the package's run/reader folder of a stage (run_fresh_interval mode_output, reopen reader_output)."""
    n = stage_index(stage)
    return f'{kind}-{stage_mode(stage)}' + ('' if n <= 1 else f'-{n:04d}')


def pinned_sibling_config(earlier, journal_path, home=None):
    """Return the parsed sibling CHAIN-CONFIG.json matching earlier['config_sha256'], or None."""
    expected_cfg_sha = earlier.get('config_sha256') if type(earlier) is dict else None
    journal_path = Path(journal_path)
    candidates = [journal_path.parent.parent / 'CHAIN-CONFIG.json', journal_path.parent / 'CHAIN-CONFIG.json']
    if home is not None:
        candidates.append(Path(home) / 'CHAIN-CONFIG.json')
    seen = set()
    for config_candidate in candidates:
        norm = _norm_path(config_candidate)
        if norm in seen:
            continue
        seen.add(norm)
        if os.path.lexists(config_candidate):
            try:
                raw = config_candidate.read_bytes()
                cfg = json.loads(raw)
            except (OSError, ValueError) as error:
                raise ChainStop(f'unreadable or corrupt sibling config {config_candidate}: {error}') from error
            if hashlib.sha256(raw).hexdigest() == expected_cfg_sha:
                require(isinstance(cfg, dict), f'pinned sibling config must be a JSON object: {config_candidate}')
                return cfg
    return None


def earlier_extent(earlier, journal_path, home=None):
    """Return (configured_extent_or_None, max_recorded_interval) from earlier journal or pinned sibling config."""
    steps = earlier.get('steps') if type(earlier) is dict else None
    require(type(steps) is list and all(type(s) is dict and type(s.get('step')) is str for s in steps),
            'earlier journal lacks a valid steps list')
    max_recorded = max((step_interval(s['step']) for s in steps), default=0)
    if 'intervals' in earlier:
        extent = earlier['intervals']
        validate_intervals(extent)
        return extent, max_recorded
    cfg = pinned_sibling_config(earlier, journal_path, home)
    if cfg is not None:
        extent = cfg.get('intervals', 1)
        validate_intervals(extent)
        return extent, max_recorded
    return None, max_recorded


def validate_resume_extent(earlier, journal_path, intervals, home=None):
    """Enforce intervals <= earlier_extent (or conservative legacy fallback 1 <= intervals <= max_recorded)."""
    validate_intervals(intervals)
    extent, max_recorded = earlier_extent(earlier, journal_path, home)
    require(max_recorded <= intervals,
            f'source journal recorded interval {max_recorded} beyond configured intervals={intervals}')
    if extent is not None:
        require(intervals <= extent,
                f'cannot extend {earlier.get("status")} run beyond configured intervals={extent} '
                f'(requested intervals={intervals}): use a continuation')
    else:
        require(max_recorded >= 1 and intervals <= max_recorded,
                f"cannot determine earlier run's configured extent for intervals={intervals}: "
                f"missing earlier['intervals'] and matching pinned CHAIN-CONFIG.json "
                f'(recorded max interval={max_recorded})')
    return extent, max_recorded


def validate_continuation(continuation, intervals=1):
    """Validate config['continuation'] (bool or {'source_intervals': k} with 1 <= k < intervals)."""
    validate_intervals(intervals)
    if type(continuation) is bool:
        require(not continuation or intervals == 1, 'legacy continuation=true requires intervals=1')
        return None
    if type(continuation) is dict:
        require(set(continuation) == {'source_intervals'},
                "continuation dict must hold only 'source_intervals'")
        k = continuation['source_intervals']
        require(type(k) is int and not isinstance(k, bool) and 1 <= k < intervals,
                f"continuation source_intervals must be an integer 1 <= k < intervals ({intervals})")
        return k
    require(False, "continuation must be true, false, or {'source_intervals': k}")


class StepLimit(Exception):
    """r20: the configured last step passed; the chain ends here."""


class ChainStop(Exception):
    """A fail-closed stop: recorded, never retried here."""


class Paused(Exception):
    """B-2: a pause by request at a step boundary; the chain ends PAUSED."""


# #91 Slice 2c: Resume resumes, never redoes. A package change keeps each completed-work family its record leaves out;
# false is the explicit discard.
KEPT_BY_DEFAULT = 'resume keeps completed work (default); false is the explicit discard'


def require(condition, message):
    if not condition:
        raise ChainStop(message)


def utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')


def sha_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def _unique(pairs):
    keys = [key for key, _ in pairs]
    require(len(keys) == len(set(keys)), 'duplicate JSON member names')
    return dict(pairs)


def read_json(path, pin=None):
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(pin is None or digest == pin, f'{path} sha256 {digest} differs from its pin {pin}')
    return json.loads(raw, object_pairs_hook=_unique), digest


@functools.lru_cache(maxsize=1)
def issue_record(path, sha256):
    """The issue record the configuration names, read under its hash once per launch. Callers don't change it."""
    return read_json(path, sha256)


def load_json(path):
    """A file Atlas wrote."""
    return json.loads(Path(path).read_bytes())


def read_journal_head(path, pin=None, *, save=None, ordinary=False, exists=False):
    """Read and pin-check a journal head without expanding ``events``.

    ``save`` confines ``path`` to an ordinary file inside ``save`` before opening.
    ``ordinary`` (when ``save`` is None) enforces ordinary-path protection during discovery before a root is known.
    """
    if (save is not None or ordinary) and not exists:
        require(os.path.lexists(path), f'{path} is missing')
    if save is not None:
        path = ordinary_file(path, save)
    elif ordinary:
        path = check3_ordinary_file(path)
    raw = Path(path).read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    require(pin is None or digest == pin, f'{path} sha256 {digest} differs from its pin {pin}')
    return json.loads(raw), digest


def replay_events(path, head, *, save=None, verify=False):
    """``head`` with its archived intervals put back. ``events.bytes`` ends the finished part of the log.

    ``save`` confines the sibling events log to an ordinary file inside ``save`` (no symlinks/escapes).
    ``verify`` enables outside-copy authentication (schema, size, SHA-256, trailing newline).
    """
    if 'events' not in head:
        return head
    ev = head['events']
    ev_path = Path(os.path.abspath(path)).parent / JOURNAL_EVENTS_NAME
    if verify:
        require(head.get('schema') == JOURNAL_SCHEMA, f'{path}: events require schema {JOURNAL_SCHEMA}')
        require(type(ev) is dict and ev.get('name') == JOURNAL_EVENTS_NAME
                and type(ev.get('bytes')) is int and ev['bytes'] >= 0 and is_sha(ev.get('sha256')),
                f'{path}: invalid events reference')
    if verify or save is not None:
        require(os.path.lexists(ev_path), f'{ev_path} is missing')
    if save is not None:
        ev_path = ordinary_file(ev_path, save)
    total = ev['bytes']
    with open(ev_path, 'rb') as stream:
        if verify:
            size = os.fstat(stream.fileno()).st_size
            require(size >= total, f'{ev_path} is shorter ({size}) than recorded events.bytes ({total})')
        raw = stream.read(total)
    if verify:
        require(len(raw) == total, f'{ev_path} ended before recorded events.bytes ({total})')
        actual = hashlib.sha256(raw).hexdigest()
        require(actual == ev['sha256'], f'{ev_path} sha256 {actual} differs from recorded {ev["sha256"]}')
        require(total == 0 or raw.endswith(b'\n'), f'{ev_path} committed prefix does not end with a newline')
    archived_steps, archived_reused, archived_check3 = [], [], {}
    for line in (raw.split(b'\n')[:-1] if total else ()):
        rec = json.loads(line)
        archived_steps.extend(rec['steps'])
        if 'check3' in rec:
            archived_check3[check3_key(rec['k'])] = rec['check3']
        if 'reused' in rec:
            archived_reused.extend(rec['reused'])
    merged = {k: v for k, v in head.items() if k != 'events'}
    merged['steps'] = archived_steps + list(head.get('steps') or [])
    merged.update(archived_check3)
    if archived_reused:
        resume = dict(head.get('resume') or {})
        resume['reused'] = archived_reused + list(resume.get('reused') or [])
        merged['resume'] = resume
    return merged


def read_journal(path, pin=None, *, save=None, verify=False, exists=False):
    head, digest = read_journal_head(path, pin, save=save, exists=exists)
    if type(head) is not dict or 'events' not in head:
        return head, digest
    return replay_events(path, head, save=save, verify=verify), digest


def _node_identity(node):
    return (node['package_tree_sha256'], node['profile_sha256'], node['execution_identity'])


def _journal_node(sha, doc):
    return {
        'sha256': sha,
        'doc': doc,
        'profile_sha256': doc.get('profile_sha256'),
        'execution_identity': member(doc, 'pre_checks', 'execution_identity', 'execution_identity'),
        'package_tree_sha256': member(doc, 'pre_checks', 'package', 'tree_sha256'),
        'steps': {step['step']: step for step in doc['steps']},
    }


_MISSING = object()


def _project_history_resume(resume):
    """Keep only ``from`` and the fields ``_asides`` reads (no ``reused``, ``brand_rule``, or ``mixed.groups``)."""
    if type(resume) is not dict:
        return None
    out = {}
    if 'from' in resume:
        out['from'] = resume['from']
    left = resume.get('leftovers')
    if type(left) is dict and type(left.get('aside')) is str:
        out['leftovers'] = {'moved': bool(left.get('moved')), 'aside': left['aside']}
    mix = resume.get('mixed')
    if type(mix) is dict:
        pmix = {}
        if type(mix.get('archive')) is str:
            pmix['archive'] = mix['archive']
        reopen_asides = [p for p in (mix.get('reopen_asides') or ()) if type(p) is str]
        if reopen_asides:
            pmix['reopen_asides'] = reopen_asides
        if pmix:
            out['mixed'] = pmix
    return out


def _project_launch_resume(resume):
    """Keep only the compact launch-lineage fields of ``resume`` (no ``reused``, ``brand_rule.taken`` items, or ``mixed.groups``)."""
    if type(resume) is not dict:
        return None
    out = {}
    if 'from' in resume:
        out['from'] = resume['from']
    mix = resume.get('mixed')
    if type(mix) is dict and 'origin' in mix:
        out['mixed'] = {'origin': mix['origin']}
    if 'rerun_from' in resume:
        out['rerun_from'] = resume['rerun_from']
    if member(resume, 'brand_rule', 'taken') == []:
        out['brand_rule'] = {'taken': []}
    pc = resume.get('package_change')
    if type(pc) is dict:
        out['package_change'] = {
            'keeps_queries': bool(pc.get('keeps_queries')),
            'keeps_enclosure': bool(pc.get('keeps_enclosure')),
        }
    return out


def _projected_launch_node(sha, facts):
    """Compact ``_lineage`` node carrying only projected launch facts (``steps=None``, ``path`` kept for legacy upgrades)."""
    return {
        'sha256': sha,
        'path': facts['path'],
        'doc': {'resume': facts['resume']},
        'profile_sha256': facts['profile_sha256'],
        'execution_identity': facts['execution_identity'],
        'package_tree_sha256': facts['package_tree_sha256'],
        'steps': None,
    }


BRAND = 'NOT SCIENTIFICALLY PERMISSIBLE'          # decision 129; banner of reuse-previous-run-identity-r1.md:100-106
BANNER = ('#'*80 + '\n'
          '#  NOT SCIENTIFICALLY PERMISSIBLE                                              #\n'
          '#  This run reuses another run or reports another tree\'s execution identity.   #\n'
          '#  No result may be adopted, published or used as evidence.                    #\n'
          + '#'*80 + '\n')
BRAND_FILE = 'NOT-SCIENTIFICALLY-PERMISSIBLE.txt'


def member(node, *keys):
    for key in keys:
        node = node.get(key) if type(node) is dict else None
    return node


if os.name == 'nt':
    _GET_LONG_PATH_NAME = ctypes.WinDLL('kernel32', use_last_error=True).GetLongPathNameW
    _GET_LONG_PATH_NAME.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
    _GET_LONG_PATH_NAME.restype = ctypes.c_uint32
else:
    _GET_LONG_PATH_NAME = None


def _long_abspath(path):
    """Lexical absolute path with existing Windows 8.3 short components expanded (reparse points untouched)."""
    abs_path = os.path.abspath(path)
    if _GET_LONG_PATH_NAME is None:
        return abs_path
    cur = abs_path
    tail = []
    while True:
        needed = _GET_LONG_PATH_NAME(cur, None, 0)
        if needed:
            buf = ctypes.create_unicode_buffer(needed)
            length = _GET_LONG_PATH_NAME(cur, buf, needed)
            if 0 < length < needed:
                return os.path.join(buf.value, *reversed(tail)) if tail else buf.value
        parent, leaf = os.path.split(cur)
        if not leaf or parent == cur:
            return abs_path
        tail.append(leaf)
        cur = parent


def _norm_path(path):
    return os.path.normcase(_long_abspath(path))


def _commands_match(then, now):
    """Compare two commands, allowing path-position spelling differences (e.g. Windows 8.3 short vs long)."""
    if then == now:
        return True
    if type(then) is not list or type(now) is not list or len(then) != len(now):
        return False
    path_indices = {0}
    if len(now) > 3 and then[1] == '-X' and now[1] == '-X':
        path_indices.add(3)
    if '--profile' in now and '--profile' in then and now.index('--profile') == then.index('--profile'):
        path_indices.add(now.index('--profile')+1)
    for idx, (a, b) in enumerate(zip(then, now, strict=True)):
        if a == b:
            continue
        if (idx in path_indices and type(a) is str and type(b) is str
                and Path(a).is_absolute() and Path(b).is_absolute() and same_path(a, b)):
            continue
        return False
    return True


def profile_words(argv, path, digest):
    """P-3: the command with its profile path and hash set aside, or None if they are not `path`, `digest`."""
    if type(argv) is not list or argv.count('--profile') != 1 or argv.count('--profile-sha256') != 1:
        return None
    words = list(argv)
    for flag, value in (('--profile', path), ('--profile-sha256', digest)):
        at = words.index(flag)+1
        if at >= len(words) or type(words[at]) is not str or (
                not same_path(words[at], value) if flag == '--profile' else words[at] != value):
            return None
        words[at] = None
    return words


def spec_aside(argv):
    """o4: the command with the value after --overlap-spec set aside (None); any other command unchanged.
    #126: a --save-root pair is dropped, its paths being already rebased."""
    if type(argv) is list and '--save-root' in argv:
        at = argv.index('--save-root')
        argv = argv[:at] + argv[at+2:]
    if type(argv) is not list or '--overlap-spec' not in argv:
        return argv
    words = list(argv)
    at = words.index('--overlap-spec')+1
    if at < len(words):
        words[at] = None
    return words


def seed_aside(argv):
    """Ignore the measurement pair in a pre-dev847 step 5 command."""
    if type(argv) is list and '--seed-receipt-sha256' in argv:
        at = argv.index('--seed-receipt-sha256')
        if argv[at+2:at+3] == ['--seed-store-sha256']:
            return argv[:at]+argv[at+4:]
    return argv


def is_sha(value):
    return type(value) is str and len(value) == 64 and all(c in '0123456789abcdef' for c in value)


def folded(name, suffixes):
    """Case-insensitive suffix test (L1)."""
    return name.casefold().endswith(suffixes)


def same_path(a, b):
    return _norm_path(a) == _norm_path(b)


def relative(path, root):
    """The posix name of path inside the tree at root, or None when it lies outside (lexically: reparse
    points are refused inside the trees, so lexical and real containment agree there)."""
    path, root = Path(_long_abspath(path)), Path(_long_abspath(root))
    if path == root or root not in path.parents:
        return None
    return path.relative_to(root).as_posix()


def inside(path, root):
    return same_path(path, root) or relative(path, root) is not None


def child_environment(declared):
    """Use hash seed 0 and the declared ATLAS switches. Only a declaration may disable JIT."""
    environment = {k: v for k, v in os.environ.items()
                   if not k.upper().startswith('PYTHON') and k.upper() != 'NUMBA_DISABLE_JIT'
                   and k.upper() not in declared}
    undeclared = sorted(k for k in environment if k.upper().startswith('ATLAS_'))
    require(not undeclared, f'undeclared ATLAS_* variables in the environment: {undeclared}')
    environment.update(declared)
    environment['PYTHONHASHSEED'] = '0'
    return environment


def refuse_reparse(path):
    """Any reparse point (symlink, junction, mount point, cloud placeholder, ...) is refused."""
    info = os.lstat(path)
    require(not info.st_file_attributes & REPARSE, f'reparse point: {path}')
    return info


def ordinary_file(path, folder):
    """#126: ``path``, a regular file under ``folder`` reached through no link, junction or other reparse point (the
    folder itself included): an imported save's own files, or a copied interpreter's .pth, are what is read."""
    path, folder = Path(os.path.abspath(path)), Path(os.path.abspath(folder))
    long, long_folder = Path(_long_abspath(path)), Path(_long_abspath(folder))      # 8.3 names compare equal
    require(long_folder in long.parents, f'not inside {folder}: {path}')
    require(stat.S_ISREG(refuse_reparse(path).st_mode), f'not a regular file: {path}')
    for parent, long_parent in zip(path.parents, long.parents, strict=True):
        refuse_reparse(parent)
        if long_parent == long_folder:
            return path


_package_tree = {}                       # 777: package root -> (digest, members) of this run's package_checks


def tree_inventory(root, hashed=True, *, listing_members=None):
    """Exact complete file set: {posix path: sha256}; reparse points refused everywhere, root included.
    r16 (D1): hashed=False gives {posix path: size} and opens no file.
    r36 (IH): hashed='listing' gives {posix path: [size, mtime_ns]} and opens no file."""
    root = Path(root)
    require(os.path.lexists(root), f'tree root missing: {root}')
    require(stat.S_ISDIR(refuse_reparse(root).st_mode), f'tree root is not a directory: {root}')
    members, size, pending = {}, 0, [root]
    while pending:
        folder = pending.pop()
        with os.scandir(folder) as listing:
            names = sorted(entry.name for entry in listing)
        for name in names:
            path = folder/name
            info = refuse_reparse(path)
            if stat.S_ISDIR(info.st_mode):
                pending.append(path)
                continue
            require(stat.S_ISREG(info.st_mode), f'not a regular file: {path}')
            relative_name = path.relative_to(root).as_posix()
            if listing_members is not None:
                listing_members[relative_name] = [info.st_size, info.st_mtime_ns]
            members[relative_name] = (sha_file(path) if hashed is True else
                                                          [info.st_size, info.st_mtime_ns] if hashed == 'listing'
                                                          else info.st_size)
            size += info.st_size
    return len(members), size, members


def tree_digest(root, hashed=True):
    count, size, members = tree_inventory(root, hashed=hashed)
    return inventory_digest(members), count, size, members


def inventory_digest(members):
    encoded = json.dumps(members, sort_keys=True, separators=(',', ':')).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest()


def delivery_digest(materialiser, pin, root, *, members=None):
    """The sealed delivery rule: materialiser.delivery_inventory(root), Plan26's encoding (delivery_inventory_r1.py)."""
    raw = Path(materialiser).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin, 'materialiser differs from its pin')
    module = type(sys)('_inventory_only')
    exec(compile(raw, str(materialiser), 'exec'), module.__dict__)
    delivery = (module.delivery_inventory(Path(root)) if members is None
                else module.delivery_inventory(Path(root), members=members))
    encoded = json.dumps(delivery, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(encoded).hexdigest(), len(delivery)


def package_checks(config):
    """Package tree discovery, entries are its files, delivery sealed and inside it."""
    package = config['package']
    digest, count, size, members = tree_digest(package['root'])
    _package_tree[package['root']] = (digest, members)                    # 777: package_change_checks reuses it
    for name, entry in config['entries'].items():
        require(relative(entry['path'], package['root']) in members,
                f'entry {name} is not a file of the package tree: {entry["path"]}')
        require(sha_file(entry['path']) == entry['sha256'], f'entry differs from its pin: {entry["path"]}')
    # Refuter F1: a cand-r1-lineage pool records nothing for a call that never starts workers, so only the pool's
    # code closes R6-1; the configuration pins the member reviewed as R6-1-closed (cand-r3 lineage) at the seal.
    pool = config['heat_pool']
    require(members.get(pool['member']) == pool['sha256'], f'heat pool {pool["member"]} is not the pinned R6-1-closed pool')
    delivery = config['delivery']
    if delivery is None:        # data_only: recorded as not checked (Chain: the run is branded)
        return {'tree_sha256': digest, 'files': count, 'bytes': size, 'delivery_sha256': None, 'delivery_members': None}
    require(inside(delivery['inventory_root'], package['root']),
            f'delivery inventory root is outside the package: {delivery["inventory_root"]}')
    selected = (members if 'atlas_shared' in package['top_level'] and
                same_path(delivery['inventory_root'], package['root']) else None)
    found, delivered = delivery_digest(delivery['materialiser']['path'], delivery['materialiser']['sha256'],
                                       delivery['inventory_root'], members=selected)
    require(found == delivery['sha256'], f'delivery inventory {found} differs from {delivery["sha256"]}')
    return {'tree_sha256': digest, 'files': count, 'bytes': size,
            'delivery_sha256': found, 'delivery_members': delivered}


def site_pth(members):
    """.pth files Python reads from this tree: its prefix and Lib/site-packages (site.getsitepackages on Windows)."""
    found = []
    for name in members:
        folder, _, leaf = name.rpartition('/')
        if folded(leaf, ('.pth',)) and folder.casefold() in ('', 'lib/site-packages'):
            found.append(name)
    return sorted(found)


def startup_hooks(members):
    """sitecustomize/usercustomize (module or package) in the interpreter's own import folders: site runs them."""
    found = set()
    for name in members:
        lowered = name.casefold()
        for folder in ('', 'dlls/', 'lib/', 'lib/site-packages/'):
            head = lowered[len(folder):].split('/', 1)[0] if lowered.startswith(folder) else ''
            if head.split('.', 1)[0] in ('sitecustomize', 'usercustomize'):
                found.add(name)
    return sorted(found)


def interpreter_checks(config, earlier_pth=None):
    """Interpreter tree discovery, the steps' python is its file, no ._pth, exactly the configured .pth (or none).

    #126 (A, Michael): under a recorded ``pth_substitution`` (chain_restart rewrote the one .pth line for a copied
    save) the tree is hashed, and with the substituted file's recorded hash put back it must be the pinned tree. With
    ``earlier_pth`` (the earlier journal's .pth hash) put back it is ``earlier_pth_tree_sha256``: the tree the earlier
    run saw if only that line changed since. Both come from this one hashing; a moved save whose .pth differs from
    the earlier journal's is hashed for the second even when its listing matches."""
    root, pth = config['interpreter']['root'], config['pth']
    pin, change = config['interpreter'], config.get('pth_substitution')
    listing_digest = None
    verified_by = 'hash'
    hashed = change is not None or ('save_root' in config and pth is not None and is_sha(earlier_pth)
                                    and earlier_pth != pth['sha256'])      # nothing more is hashed for an unmoved save
    if not hashed and pin.get('tree_sha256') is not None and pin.get('listing_sha256') is not None:
        listing_digest, count, size, members = tree_digest(root, hashed='listing')
    if listing_digest is not None and listing_digest == pin['listing_sha256']:
        digest = pin['tree_sha256']
        verified_by = 'listing'
    else:
        digest, count, size, members = tree_digest(root)
    require(relative(config['python'], root) in members, f'python is not a file of the interpreter tree: {config["python"]}')
    require(not any(folded(name, ('._pth',)) for name in members), 'a ._pth file is present in the interpreter tree')
    hooks = startup_hooks(members)
    require(not hooks, f'startup hook modules in the interpreter tree: {hooks}')
    found = site_pth(members)
    result = {'tree_sha256': digest, 'files': count, 'bytes': size, 'pth_files': found}
    if listing_digest is not None:
        result.update(verified_by=verified_by, listing_sha256=listing_digest)
    if pth is None:
        require(not found, f'.pth files present where none is expected: {found}')
        return result
    require(found == [relative(pth['path'], root)], f'.pth files are {found}, expected only {pth["path"]}')
    raw = Path(pth['path']).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pth['sha256'], '.pth differs from its pin')
    lines = [line.rstrip() for line in raw.decode('utf-8-sig').splitlines()]          # as site.py reads it
    paths = [line for line in lines if line.strip() and not line.startswith('#')]
    require(len(paths) == 1 and same_path(os.path.join(os.path.dirname(os.path.abspath(pth['path'])), paths[0]),
                                          config['package']['root']),
            f'.pth must hold exactly one line naming the package root, holds {paths}')
    require(change is None or pin.get('tree_sha256') in (None, inventory_digest({**members, found[0]: change['from_sha256']})),
            'the interpreter is not the pinned tree with its one recorded .pth line rewritten')
    if verified_by == 'hash' and is_sha(earlier_pth):
        result['earlier_pth_tree_sha256'] = inventory_digest({**members, found[0]: earlier_pth})
    return {**result, 'pth_sha256': pth['sha256']}


def probe_check(config, environment):
    """Launch the steps' python as the producers are launched (no -I, PYTHON* stripped, PYTHONHASHSEED=0):
    hash seed 0, -B, no user site-packages, prefixes and every sys.path entry inside the two trees, and the
    package root on sys.path exactly when a .pth is configured."""
    root, package = config['interpreter']['root'], config['package']['root']
    done = run_child([config['python'], '-B', '-c', PROBE], env=environment, cwd=root,
                          capture_output=True, text=True, timeout=120)
    require(done.returncode == 0, f'producer-style probe exited {done.returncode}: {done.stderr[-300:]}')
    found = json.loads(done.stdout.strip().splitlines()[-1], object_pairs_hook=_unique)
    outside = [entry for entry in found['path'] if not (inside(entry, root) or inside(entry, package))]
    on_path = any(same_path(entry, package) for entry in found['path'])
    require(found['hash_randomization'] == 0 and found['dont_write_bytecode'] == 1,
            f'producer-style probe: hash seed 0 or -B not in force: {found}')
    require(not found['user_site_exists'] and same_path(found['prefix'], root) and same_path(found['base_prefix'], root)
            and not outside, f'producer-style probe: imports can leave the pinned trees: {found}')
    require(on_path == (config['pth'] is not None),
            f'producer-style probe: package root on sys.path is {on_path}, .pth configured is {config["pth"] is not None}')
    return found


def selected_pythonpath_roots(package_root):
    """The selected package root, then a checkout's sibling shared/src (as atlas_tectonics/__init__ adds it): a
    probe imports from these first, so an installed copy or a missing .pth never decides what it reports."""
    package = Path(package_root).resolve()
    shared = package.parent.parent/'shared'/'src'
    return [str(package)] + ([str(shared)] if package.name == 'src' and shared.is_dir() else [])


def identity_check(config, environment):
    """Preflight: probe and journal the staged package's execution identity (a record, compared with nothing)."""
    done = run_child([config['python'], '-B', '-c', IDENTITY_PROBE,
                      *selected_pythonpath_roots(config['package']['root'])], env=environment,
                          cwd=config['interpreter']['root'], capture_output=True, text=True, timeout=120)
    require(done.returncode == 0, f'execution identity probe exited {done.returncode}: {done.stderr[-300:]}')
    lines = done.stdout.strip().splitlines()
    require(lines, 'execution identity probe printed nothing')
    found = json.loads(lines[-1], object_pairs_hook=_unique)
    require(type(found) is dict and is_sha(found.get('execution_identity'))
            and is_sha(found.get('runtime_sha256'))
            and type(found.get('version')) is str and bool(found['version']),
            f'execution identity probe: {found}')
    return found


def store_limits(config, environment):
    """F5: the compact store limits the disk headroom check adds."""
    done = run_child([config['python'], '-B', '-c', LIMITS_PROBE,
                      *selected_pythonpath_roots(config['package']['root'])], env=environment,
                          cwd=config['interpreter']['root'], capture_output=True, text=True, timeout=120)
    require(done.returncode == 0, f'store limits probe exited {done.returncode}: {done.stderr[-300:]}')
    return json.loads(done.stdout.strip().splitlines()[-1])


def issue_checks(config, *, expected_grid_sha, require_reviewed=True):
    """F3 (W4): run B's live issued-label pins named by the pinned issue record still hold, in seconds instead of
    15 minutes into run B: each pin was issued for this grid, and the grid file hashes to
    GRID_SHA with the pinned graph and partition ids.
    r37 (content pin): the grid names the reference capture's ids; the record's 'content' block ties each live id
    to them by content: for the graph and the partition, the captured id's digest equals the reference id's
    digest, both made by one reduction file, each naming the capture receipt it was measured on. A missing or
    unequal pair refuses (a value change needs the long route: new grid, new proof, new reference digests).
    Pins whose issue the record does not know (identity UNKNOWN) or off the live route are journaled, not checked."""
    part = config['issue_record']
    record, digest = issue_record(part['path'], part['sha256'])
    pins, grid = record.get('pins'), record.get('grid')
    require(type(pins) is list and type(grid) is dict and is_sha(grid.get('sha256')) and is_sha(grid.get('graph_id'))
            and is_sha(grid.get('partition_id')), 'issue record malformed')
    if require_reviewed:
        require(record.get('status') == REVIEWED, f'F3: issue record status is {record.get("status")!r}, not {REVIEWED}')
    content = record.get('content')
    require(type(content) is dict and type(content.get('reduction')) is dict
            and is_sha(content['reduction'].get('sha256')), 'F3: issue record has no content block')
    for kind, grid_key in (('graph', 'graph_id'), ('partition', 'partition_id')):
        pair = content.get(kind)
        require(type(pair) is dict and all(is_sha(pair.get(k)) for k in (
                'id', 'digest', 'receipt_sha256', 'reference_id', 'reference_digest', 'reference_receipt_sha256')),
                f'F3: issue record content pair for the {kind} is missing')
        require(pair['reference_id'] == grid[grid_key], f'F3: the {kind} reference is not the grid\'s id')
        require(pair['digest'] == pair['reference_digest'], f'F3: the {kind} content differs from the reference '
                f'({pair["digest"]} != {pair["reference_digest"]}): a value change takes the long route')
    checked, skipped = [], []
    for pin in pins:
        issue = pin.get('issue') if type(pin) is dict else None
        if not (pin.get('live_route') is True and type(issue) is dict and is_sha(issue.get('identity'))):
            skipped.append(pin.get('name') if type(pin) is dict else repr(pin))
            continue
        inputs = issue.get('inputs')
        require(type(inputs) is dict and inputs.get('grid_sha256') == grid['sha256'],
                f'F3: {pin["name"]} was issued for another grid')
        require(pin['value'] in (content['graph']['id'], content['partition']['id']),
                f'F3: {pin["name"]} is not the captured id the content pair binds')
        checked.append(pin['name'])
    require(checked, 'F3: the issue record names no live issued pin')
    require(grid['sha256'] == expected_grid_sha,
            f"F3: issue record grid {grid['sha256']} does not match qualification GRID_SHA {expected_grid_sha}")
    data, _ = read_json(part['grid_path'], grid['sha256'])
    require(data.get('graph_id') == grid['graph_id'] and data.get('partition_id') == grid['partition_id'],
            'F3: the grid file names other graph or partition ids')
    return {'record_sha256': digest, 'record_status': record.get('status'), 'checked': checked, 'skipped': skipped}


def accepted_statuses(name):
    parsed = _parse_step(name)
    if parsed is None:
        return frozenset()
    _, k, _, phase = parsed
    mode = 'root' if k == 0 else 'interval'
    if phase == 'producer':
        return frozenset((SEALED[mode],))
    if phase == 'adopt':
        return ADOPTED_STATUSES
    cold = REOPENED if phase == 'reader' else READER_PASS
    return frozenset((cold[mode], COMMIT_READER_PASS[mode]))


def live_processes():
    """K9, F-14: every live process's id, parent id, creation time (FILETIME ticks) and command line, from one
    listing; a failed or empty listing refuses."""
    done = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command',
                           'Get-CimInstance Win32_Process | ForEach-Object { @{p=[int64]$_.ProcessId; '
                           'q=[int64]$_.ParentProcessId; t=$(if ($_.CreationDate) { $_.CreationDate.ToFileTimeUtc() } '
                           'else { 0 }); c=[string]$_.CommandLine} } | ConvertTo-Json -Compress'],
                          capture_output=True, text=True, timeout=120)
    require(done.returncode == 0, f'K9: process listing exited {done.returncode}')
    rows = json.loads(done.stdout or 'null')
    require(type(rows) is list and len(rows) > 1, 'K9: process listing is empty')
    return [row for row in rows if type(row) is dict and type(row.get('c')) is str]


def own_line(rows):
    """F-14 (831): the ids of this process and of the processes above it; a process above is taken only if it was
    created before the one below it (a parent's id may have been used again). Not in the listing: none."""
    by_id = {row.get('p'): row for row in rows}
    mine, row = set(), by_id.get(os.getpid())
    while row is not None and row['p'] not in mine:
        mine.add(row['p'])
        parent = by_id.get(row.get('q'))
        row = parent if parent is not None and parent.get('t', 0) < row.get('t', 0) else None
    return mine


DIAGNOSTIC = 'DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION'     # R-1, S-1: as run_fresh_interval's diagnostic_tree reads it
DRIVER_RELEASE = 'atlas.chain-release.driver.r1'          # R-1 (V-3): a release the driver wrote
PAUSE_REQUEST, PAUSE_SCHEMA, PAUSED_EXIT = 'PAUSE-REQUEST.json', 'atlas.chain-pause-request.r1', 75  # B-2; 833: not 3
OUTSIDE_STOP_PROVED = {}     # B-1 (818, 821): kind -> {'ticket', 'arm', 'revisions': {unit: revision}}; empty until a real kill
MEASUREMENT_STORE = 'initial-measurements.sqlite'        # S-1: the producer's store (RFI:128)
_child_hook = [None]                                     # R-1: the chain notes each probe's identity here


_KERNEL32 = None


def _kernel32():
    """kernel32 with the four process calls typed, made on first use and kept for the process."""
    global _KERNEL32
    if _KERNEL32 is None:
        from ctypes import wintypes
        kernel = ctypes.WinDLL('kernel32', use_last_error=True)
        kernel.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.GetProcessTimes.argtypes = (wintypes.HANDLE,) + (ctypes.POINTER(wintypes.FILETIME),)*4
        kernel.GetProcessTimes.restype = wintypes.BOOL
        kernel.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
        kernel.WaitForSingleObject.restype = wintypes.DWORD
        kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
        _KERNEL32 = kernel
    return _KERNEL32


def _process_snapshot(pid):
    """R-1: creation FILETIME and running state from one handle (as atlas_shared.machine.windows_process.process_snapshot);
    None when no process has that pid. Any other failure to read it stops."""
    from ctypes import wintypes
    require(type(pid) is int and 0 < pid <= 0xFFFFFFFF, f'R-1: process id {pid!r} is not a native DWORD')
    kernel = _kernel32()
    handle = kernel.OpenProcess(0x1000 | 0x00100000, False, pid)        # QUERY_LIMITED_INFORMATION | SYNCHRONIZE
    if not handle:
        error = ctypes.get_last_error()
        require(error in (87, 1168), f'R-1: cannot open process {pid} (Win32 {error})')
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        require(kernel.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)),
                f'R-1: cannot read the creation time of process {pid} (Win32 {ctypes.get_last_error()})')
        ticks = times[0].dwHighDateTime << 32 | times[0].dwLowDateTime
        state = kernel.WaitForSingleObject(handle, 0)
        require(ticks > 0 and state in (0, 0x102), f'R-1: process {pid} gives no creation time or exit state')
        return ticks, state == 0x102
    finally:
        kernel.CloseHandle(handle)


def process_identity(pid):
    """R-1: {pid, created_ticks} of a process this driver holds or just started (an exited child's too)."""
    snapshot = _process_snapshot(pid)
    require(snapshot is not None, f'R-1: process {pid} is gone before its identity was read')
    return {'pid': pid, 'created_ticks': snapshot[0]}


def process_alive(identity):
    """R-1 (V-2): that very process (pid and creation ticks) still runs."""
    snapshot = _process_snapshot(identity['pid'])
    return snapshot is not None and snapshot[1] and snapshot[0] == identity['created_ticks']


def is_identity(value):
    return (type(value) is dict and {'pid', 'created_ticks'} <= set(value) and
            all(type(value[k]) is int and value[k] > 0 for k in ('pid', 'created_ticks')))


def _identities_in(value):
    """Every {pid, created_ticks} inside an overlapped pair's tracking."""
    if is_identity(value):
        yield {'pid': value['pid'], 'created_ticks': value['created_ticks']}
    elif type(value) is dict:
        for item in value.values():
            yield from _identities_in(item)
    elif type(value) is list:
        for item in value:
            yield from _identities_in(item)


def free_aside(home):
    """The first free folder for a restart's leftovers. Its name is short, so that their long names still fit in a
    Windows path."""
    return next(path for index in itertools.count(1) if not os.path.lexists(path := Path(home)/f'a{index}'))


def recorded_identities(earlier):
    """R-1 (V-2): every identity the earlier journal recorded, and the launches it recorded none for."""
    found, unknown = [], []
    for label, value in [('driver', earlier.get('driver_identity'))] + [
            ('probe', value) for value in earlier.get('child_identities', [])]:
        (found.append(value) if is_identity(value) else unknown.append(label))
    for step in earlier['steps']:
        if 'reused_from' in step:                       # released with the journal that launched it
            continue
        if step['step'].endswith('-overlap'):
            for role in ('producer', 'reader'):
                part = step.get(role)
                if type(part) is dict and 'tracking' in part:
                    ids = list(_identities_in(part['tracking']))
                    (found.extend(ids) if ids else unknown.append(f"{step['step']}:{role}"))
        elif 'start_utc' in step:
            (found.append(step['identity']) if is_identity(step.get('identity')) else unknown.append(step['step']))
    return found, unknown


def run_child(argv, *, timeout, capture_output=False, text=False, **kwargs):
    """subprocess.run, but the child's identity is noted (and journaled) before it is waited on (R-1: probes)."""
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen(argv, text=text, **kwargs) as child:
        try:
            if _child_hook[0] is not None:
                _child_hook[0](process_identity(child.pid))
            out, err = child.communicate(timeout=timeout)
        except BaseException:
            child.kill()
            child.wait()
            raise
        return subprocess.CompletedProcess(argv, child.poll(), out, err)


def diagnostic_profile(profile):
    """R-1, S-1: the profile says a diagnostic tree (rulings 4a, 27). Unreadable: not diagnostic."""
    try:
        return profile['qualification_status'] == DIAGNOSTIC
    except (KeyError, TypeError):
        return False


def newest_before(root, started_utc, label):
    """K9: no file in the tree written or created at or after the earlier run's start; the newest time."""
    latest = max(max(s.st_mtime, s.st_ctime) for s in (p.stat() for p in Path(root).rglob('*') if p.is_file()))
    require(latest < datetime.fromisoformat(started_utc).timestamp(),
            f'K9: a file in the {label} tree was written at or after the earlier run started')
    return datetime.fromtimestamp(latest, timezone.utc).isoformat()


DEFERRED_TIME = 'deferred_to_package_release'     # cross_version_upgrade: Chain.package_release settles it


def _key(text):
    return os.path.normcase(text).replace(chr(92), '/')


def release_checks(config, earlier, digest, trees, profile, config_sha, *, copied=False, defer_interpreter_time=False):
    """K9 / R-1: a pinned person's release record naming this journal, or (R-1b, diagnostic tree, no capture) none and
    every identity the earlier journal recorded gone; then no live process names its trees, and no file in the
    interpreter tree was written or created at or after the earlier run's start. The package tree's test (or the
    package change checks in its place, R-1a) runs after the resume key: Chain.package_release."""
    if config['resume_release'] is not None:
        record, record_sha = read_json(config['resume_release']['path'], config['resume_release']['sha256'])
        require(type(record) is dict and record.get('schema') == 'atlas.chain-release.r1' and
                record.get('journal_sha256') == digest and
                all(type(record.get(k)) is str and record[k] for k in ('ticket', 'killed_utc', 'reason')),
                'K9: the release record does not name this journal')
        release = {'written_by': 'person', 'record': {'path': config['resume_release']['path'], 'sha256': record_sha},
                   'ticket': record['ticket'], 'killed_utc': record['killed_utc']}
    else:
        require(diagnostic_profile(profile) and not config['capture'],
                f'resume_from journal is {earlier.get("status")}: step processes may still run; a person decides '
                '(R-1: the driver releases a diagnostic chain without capture only)')
        identities, unknown = recorded_identities(earlier)
        require(not unknown, f'R-1: launched with no recorded process identity: {unknown[:3]}: a person decides')
        alive = [identity for identity in identities if process_alive(identity)]
        require(not alive, f'R-1: {len(alive)} recorded process(es) still alive: {alive[:2]}: a person decides')
        release = {'written_by': 'driver', 'identities_tested': len(identities)}
        identities_tested = identities
    names = ([str(Path(config['resume_from']['path']).parent)] + [str(root) for root in trees.values()] +
             [config['package']['root'], config['interpreter']['root']])              # F-14: the home's two roots
    before = member(earlier, 'pre_checks', 'probe', 'base_prefix')    # an interpreter replaced since: its processes too
    if type(before) is str and not same_path(before, config['interpreter']['root']):
        names.append(before)
    keys = {_key(os.path.normpath(candidate)) for name in names for candidate in (name, _long_abspath(name))}
    listed_utc = utc()
    rows = live_processes()
    mine = own_line(rows)
    alive = [row['c'] for row in rows if row.get('p') not in mine and any(key in _key(row['c']) for key in keys)]
    require(not alive, f'K9: {len(alive)} live process(es) still name the earlier trees: a person decides')
    release.update(live_processes_naming_trees=0, left_out_own_line=sorted(mine), earlier_started_utc=earlier['started_utc'],
                   newest_file_utc={} if copied else      # #126: copying resets file times; see package_release
                   {'interpreter': DEFERRED_TIME} if defer_interpreter_time else
                   {'interpreter': newest_before(config['interpreter']['root'], earlier['started_utc'], 'interpreter')})
    if release['written_by'] == 'driver':                       # V-3: written to the journal folder at the start
        release['driver_record'] = {'schema': DRIVER_RELEASE, 'journal_sha256': digest,
                                    'resumed_by': {'config_sha256': config_sha, 'journal_directory': config['journal_directory']},
                                    'listing_utc': listed_utc, 'identities_tested': identities_tested}
    return release


def judge_capture(path, issue_part):
    """CAP: a capture's ending (acceptance check). (True, block) only if the failure record is a regular file, decodes as
    the operands probe decodes it (PRB:28-31), holds the provider's own id refusal, and its graph or partition id
    differs from the issue record's. Any failure or exception: (False, block with the reason)."""
    path = Path(path)
    block = {'path': str(path)}
    try:
        record, _ = issue_record(issue_part['path'], issue_part['sha256'])
        block.update(old_graph_id=record['grid']['graph_id'], old_partition_id=record['grid']['partition_id'])
        require(path.is_file() and not path.is_symlink(), f'capture: no regular failure record at {path}')
        block.update(sha256=sha_file(path), bytes=path.stat().st_size)
        with gzip.open(path, 'rt', encoding='utf-8') as stream:
            data = json.load(stream)
        error = data.get('error') if type(data) is dict else None
        require(error == CAPTURE_ERROR, f"capture: the failure record's error is {error!r}, not the id refusal")
        graph = data['closed_graph']
        require(type(graph) is dict and is_sha(graph.get('partition_id')) and type(graph.get('support_ids')) is list,
                'capture: the failure record holds no closed graph with a partition id and support ids')
        canonical = json.dumps(graph, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()
        block.update(error=error, graph_id=hashlib.sha256(canonical).hexdigest(),
                     graph_id_source='sha256 of the canonical text of closed_graph',
                     partition_id=graph['partition_id'], partition_id_source='closed_graph.partition_id',
                     support_ids=len(graph['support_ids']))
        require(block['graph_id'] != block['old_graph_id'] or block['partition_id'] != block['old_partition_id'],
                "capture: the failure record's ids equal the issue record's: nothing captured")
    except Exception as error:  # noqa: BLE001 - a judging that raises is a failed capture; the journal is saved
        block['reason'] = f'{type(error).__name__}: {error}'
        return False, block
    return True, block


def passed_in(entry):
    """Journaled as passed: exit 0 and its accepted status (r4 journals included; reuse also needs a checkpoint)."""
    return type(entry) is dict and entry.get('exit') == 0 and entry.get('status') in accepted_statuses(entry.get('step'))


def adoption_settled(before, now):
    """An adoption can be killed after it extends the catalogue and before its journal knows."""
    was = (before or {}).get('interval-catalog.json')
    require(type(was) is not int or now.get('interval-catalog.json') == was,
            'interval-catalog.json holds an adoption its journal does not. Resume once with the build and settings '
            'that stopped, so that the adoption finishes, then make the change')


def grown_logs(before, now):
    """Shared interface and legacy query logs with a tail beyond the checkpoint."""
    return {name: {'was': was, 'now': now[name]} for name, was in before.items()
            if name.endswith(('.interfaces.cache', '.interfaces.log', '.queries.cache', '.queries.log')) and type(was) is int and now.get(name, 0) > was}


def cut_log(path, size, target, *, imported_sp):
    """Cut a log back to its earlier size. The rest is safely in the new file `target` before the log changes."""
    if imported_sp is not None:
        imported_sp.ordinary_leaf(path, existing=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with path.open('r+b') as log, target.open('xb') as tail:
        log.seek(size)
        shutil.copyfileobj(log, tail)
        tail.flush()
        os.fsync(tail.fileno())
        log.truncate(size)
        os.fsync(log.fileno())


def leftover_units(root, before):
    """Outermost names under root that hold no file of the checkpoint (before: posix name -> sha256)."""
    kept = {'/'.join(name.split('/')[:i]) for name in before for i in range(1, name.count('/')+1)}
    units, pending = [], ['']
    while pending:
        folder = pending.pop()
        with os.scandir(Path(root)/folder) as listing:
            names = sorted(entry.name for entry in listing)
        for name in names:
            child = f'{folder}/{name}' if folder else name
            if child in kept:
                pending.append(child)
            elif child not in before:
                units.append(child)
    return sorted(units)


def layout_check(config, environment, out, pins=None):
    """Optional pinned Plan20 layout tool (r5: layout_check_r1.py): exit 0, printed status PASS, record written."""
    check = config['layout_check']
    if check is None:
        return None
    args = list(check['args'])
    for at in range(1, len(args) if pins else 0):       # #126 (A): the values of the named options only
        if args[at-1] in pins:
            args[at] = pins[args[at-1]]
    script = check['script']
    require(sha_file(script['path']) == script['sha256'], 'layout check tool differs from its pin')
    done = run_child([check['python'], '-I', '-B', script['path'], '--out', str(out), *args],
                          env=environment, capture_output=True, text=True, timeout=600)
    lines = done.stdout.strip().splitlines()
    printed = json.loads(lines[-1], object_pairs_hook=_unique) if lines else {}
    require(done.returncode == 0 and printed.get('status') == 'PASS' and out.is_file(),
            f'layout check did not pass: {printed.get("failures") or done.stderr[-300:]}')
    return {'record': str(out), 'record_sha256': sha_file(out), 'printed': printed}


CARRIED_LAYOUT_SCRIPTS = ('--payload-audit', '--materialiser')     # #126: the layout tool's two pinned script arguments
CARRIED = 'carried-scripts'


def carried_place(folder, path, pin):
    """#126: where ``carry_scripts`` puts the script recorded at ``path`` under ``pin`` (short: saves sit deep in
    Windows paths; the whole pin is what every reader of the copy checks)."""
    return Path(folder)/pin[:16]/Path(path).name


def carry_scripts(config, folder, save):
    """#126 (Michael): the five small pinned scripts a resume opens (delivery materialiser, CHECK3 reader, layout tool
    and its two pinned script arguments) are copied into ``folder`` (a ``carried-scripts`` folder inside the save) and
    named there in ``config``, so a moved save holds them. One already inside ``save`` stays where it is. The pins are
    untouched."""
    def carried(path, pin):
        if inside(path, save):
            return path
        source, copy = Path(path), carried_place(folder, path, pin)
        if copy.is_file() and sha_file(copy) == pin:       # a staging tried again, even with the original gone
            return str(copy)
        require(source.is_file(), f'a pinned script is neither carried in the save nor at its recorded place: {path}')
        raw = source.read_bytes()
        require(hashlib.sha256(raw).hexdigest() == pin, f'a pinned script differs from its pin: {path}')
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_bytes(raw)
        return str(copy)
    for holder in (member(config, 'delivery', 'materialiser'), member(config, 'check3', 'reader'),
                   member(config, 'layout_check', 'script')):
        if type(holder) is dict:
            holder['path'] = carried(holder['path'], holder['sha256'])
    args = member(config, 'layout_check', 'args') or []
    for option in CARRIED_LAYOUT_SCRIPTS:
        if option in args and option+'-sha256' in args:
            at = args.index(option)+1
            require(at < len(args) and args.index(option+'-sha256')+1 < len(args),
                    f'layout_check.args: {option} and its pin each need a value')
            args[at] = carried(args[at], args[args.index(option+'-sha256')+1])
    return config


def check_switches(config):
    """Use the selected package's vocabulary. Older targets accepted any upper-case ATLAS_* name."""
    settings, = shared_modules(config['package']['root'], ('atlas_shared.execution.run_settings',))
    names = config['environment'].keys() - AUDITED_EXACT
    supported = getattr(settings, 'SUPPORTED_VARIABLES', None)
    if supported is None:
        unsupported = sorted(k for k in names if not k.startswith('ATLAS_') or k != k.upper())
    else:
        unsupported = sorted(names.difference(supported, OBSERVERS))
    require(not unsupported, f'unsupported environment switch(es): {unsupported}')


def install_checks(config, when, earlier=None):
    """Pre- and post-run checks of the pinned layout (TC condition 3; pre-review a-c; RT-1; L1-L3).

    #126 (A, Michael): a configured `pth_substitution` stands only for the `earlier` journal's interpreter with
    its one recorded .pth line rewritten; that is settled here, before the layout tool is given the rewritten file's
    pin and this tree's digest in place of the two it was configured with."""
    require('PYTHONUSERBASE' not in os.environ, 'PYTHONUSERBASE is set: unset it before launch (L2)')
    environment = child_environment(config['environment'])
    old = earlier.get('pre_checks') if type(earlier) is dict else None
    earlier_pth = member(old, 'interpreter', 'pth_sha256')      # a first run calls interpreter_checks as before
    package, pins = package_checks(config), None
    check_switches(config)
    interpreter = interpreter_checks(config) if earlier_pth is None else interpreter_checks(config, earlier_pth)
    as_earlier = (interpreter.get('earlier_pth_tree_sha256') if 'pth_substitution' in config
                  else interpreter['tree_sha256']) == member(old, 'interpreter', 'tree_sha256')
    if 'pth_substitution' in config:
        require(as_earlier,
                'the .pth substitution is not the earlier run\'s interpreter with its one recorded line rewritten')
        pins = {'--pth-sha256': config['pth']['sha256'], '--pi1-tree-sha256': interpreter['tree_sha256']}
    result = {'package': package, 'interpreter': interpreter,
            'probe': probe_check(config, environment),
            'execution_identity': identity_check(config, environment),
            'layout_check': layout_check(config, environment, Path(config['journal_directory'])/f'layout-{when}.json',
                                         pins)}
    result['check3_selection'] = check3_bindings(config)
    machine_modules(config)            # r39: the tree's monitor and gate load before any launch
    return result


_machine = {}                            # (package root, tree pin) -> selected monitor and gate


def machine_modules(config):
    """Compile the two selected machine modules once from the checked package."""
    root = config['package']['root']
    checked = _package_tree.get(root)
    require(checked is not None, 'machine sources need a checked package tree')
    key = (root, checked[0])
    if key not in _machine:
        _machine[key] = shared_modules(root, ('atlas_shared.machine.resources_monitor',
                                              'atlas_shared.machine.resources_gate'))
    return _machine[key]


def wait_for_ram(MM, need, limit, poll):
    started = time.monotonic()
    while True:
        available = MM.free_memory()
        if available >= need:
            return round(time.monotonic()-started, 3), available
        require(time.monotonic()-started < limit, f'RAM_WAIT_TIMEOUT: {available} B available < {need} B after {limit} s')
        time.sleep(poll)


def find_key(node, key):
    found = []
    if isinstance(node, dict):
        for name, value in node.items():
            if name == key:
                found.append(value)
            found.extend(find_key(value, key))
    elif isinstance(node, list):
        for value in node:
            found.extend(find_key(value, key))
    return found


def parent_bound(config):
    """The pool binds the Plan15 assembly observer when either contract variable is set (pool r4 :1233-1239);
    the chain passes on only declared ATLAS_* names, so the configuration decides."""
    return any(name in config['environment'] for name in OBSERVERS)


def fallback_rows(node, path='receipt'):
    """Where the receipt names the fallback stage: the guard's phase() appends a phases row and sets stage."""
    found = []
    if isinstance(node, dict):
        if node.get('name') == FALLBACK_STAGE or node.get('stage') == FALLBACK_STAGE:
            found.append(path)
        for key, value in node.items():
            found.extend(fallback_rows(value, f'{path}.{key}'))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(fallback_rows(value, f'{path}[{index}]'))
    return found


def check_heat_record(receipt, mode):
    """r6 producer receipt (fresh driver :235, :323): strict heat workers recorded, and no pass fell back to the
    caller. The fallback stage is always listed in observed_stages (driver _stages); only a phase row means one did."""
    if mode == 'interval' or 'heat_workers_strict' in receipt:
        require(receipt.get('heat_workers_strict') is True, f'run {mode} does not record strict heat workers')
    if mode == 'interval':
        # Refuter F4: the detector below can fire only where the driver registered the stage (fresh driver :360-361).
        stages = receipt.get('observed_stages')
        require(type(stages) is list and FALLBACK_STAGE in stages,
                f'run B does not register the {FALLBACK_STAGE} stage, so a fallback could go unrecorded')
    rows = fallback_rows(receipt)
    require(not rows, f'run {mode} records a heat-worker fallback at {rows}')


def check_rows(rows, bound):
    """H3 rows (pool r4 :1527-1538, :1233-1239): a compiled kernel reports NOT_BOUND only while no assembly
    observer is bound. The bound branch is read from code, not run (FIELD-MAP-r1.md 3.4): re-verify before a bound IV1."""
    for row in rows:
        require(not any(key in row for key in BINDING_ERRORS), 'a heat worker records a native binding error')
        route = row.get('candidate_heat_route')
        if type(route) is dict and route.get('route') == 'compiled':
            observation = route.get('assembly_observation')
            status = observation.get('status') if type(observation) is dict else None
            require(status == ('OBSERVED' if bound else 'NOT_BOUND'),
                    f'a compiled heat worker reports {status} while the assembly observer is {"" if bound else "not "}bound')
        admitted = [key for key in BOUND_ROW if key in row]
        if bound:
            require(not row.get('faces') or len(admitted) == len(BOUND_ROW),
                    'a bound heat worker computed faces without its admission row keys')
        else:
            require(not admitted, f'a heat worker row carries {admitted} although no assembly observer is bound')


def restored_agrees(checked, pool):
    """Only live legacy reconstruction enters the pool and the CHECK3 reconstruction journal."""
    result = checked.get('result') if type(checked) is dict else None
    entries = result.get('entries') if type(result) is dict else None
    calls = pool.get('calls_total') if type(pool) is dict else None
    require(type(entries) is int and entries >= 0 and type(calls) is int and calls >= 0
            and (entries == 0) == (calls == 0),
            'CHECK3 reconstruction entries and the heat pool disagree on live reconstruction')


def check_pool(receipt, bound):
    """Heat pool report of a finished run B (TC D-IV1-2) in r6's records: computed in workers, strict, no fallback,
    no worker problem or event, no caller work."""
    reports = find_key(receipt, 'heat_first_pass')
    require(len(reports) == 1 and type(reports[0]) is dict, 'run B must record exactly one heat_first_pass report')
    report = reports[0]
    totals, calls = report.get('totals'), report.get('calls')
    workers = report.get('workers')    # r38 E-3: the width this launch set, as the run recorded it
    require(type(workers) is int and workers >= 1, 'pool report lacks a positive integer worker count')
    require(type(totals) is dict and type(calls) is list, 'pool report lacks totals or calls')
    require(workers >= 2 or not calls,
            f'the launch set the heat pool to {workers!r} workers: below two the heat ran in the caller. The science '
            f'is unaffected (the same faces, computed serially); this run cannot show the pool, so rerun on a freer host')
    assert isinstance(totals, dict) and isinstance(calls, list)          # narrowing only; require() raised otherwise
    fields = ('calls', 'faces', 'collected', 'in_caller', 'fallbacks', 'restarts')
    require(all(type(totals.get(name)) is int for name in fields), f'pool totals must hold integer {fields}')
    require(totals['fallbacks'] == 0 and totals['restarts'] == 0 and report.get('fallbacks') == [],
            'heat pool fell back or restarted')
    # R6-1: cand-r3 records a call that never starts workers (unmetered, failed meter, ledger below 2) only as a
    # worker problem with an event, never as a call (FIELD-MAP-r1.md 4.4); a started pass's problem counts there too.
    problems = report.get('worker_problems')
    require(type(problems) is int and problems == 0 and report.get('worker_events') == [],
            f'the heat pool records {problems} worker problems, events {report.get("worker_events")}')
    # #91 Slice 1A: a resumed call takes the faces its save holds (saved_faces) and computes only the rest. dev248+
    # totals count them; an earlier receipt's are accounted from its calls only when every call was kept.
    require(all(type(call) is dict for call in calls) and totals['calls'] >= len(calls),
            'pool report calls are not records, or more than its totals count')
    counts = ('faces', 'collected', 'in_caller', 'saved_faces')
    require(all(type(call.get(name, 0 if name == 'saved_faces' else None)) is int and call.get(name, 0) >= 0
                for call in calls for name in counts)
            and all(call['collected']+call.get('saved_faces', 0) == call['faces'] for call in calls),
            "a heat call's faces are not its collected and saved faces")
    kept_all = totals['calls'] == len(calls)
    saved = totals.get('saved_faces', sum(call.get('saved_faces', 0) for call in calls) if kept_all else 0)
    require(type(saved) is int and saved >= 0, 'pool totals hold no integer saved face count')
    require(totals['faces'] == totals['collected']+saved, 'pool collected fewer faces than it was given')
    agree = operator.eq if kept_all else operator.le                  # kept calls are all, or some, of the counted
    require(totals['faces'] >= 0 and totals['collected'] >= 0
            and agree(sum(call['faces'] for call in calls), totals['faces'])
            and agree(sum(call['collected'] for call in calls), totals['collected'])
            and agree(sum(call.get('saved_faces', 0) for call in calls), saved),
            'pool totals disagree with the calls they count')
    # The caller computes a pooled face only after a fallback or a worker problem (pool r4 :1045, :1054), so with
    # neither allowed none may remain, whether or not every call was kept (only the last 16 are, pool r4 :187).
    require(totals['in_caller'] == 0, 'pool totals show faces computed in the caller')
    paths = receipt.get('f13_paths')
    direct = 0
    if type(paths) is list:
        for row in paths:
            if type(row) is dict and row.get('route') == 'direct_hho_k2':
                saves = row.get('predictor_saves', {})
                require(type(row.get('workers')) is int and row['workers'] == 1
                        and row.get('face_rows_reused') == 0 and not calls
                        and type(saves) is dict and ('predictor_saves' not in row or (
                            saves.get('taken') in ([], ['direct'])
                            and saves.get('written') in ([], ['direct'])
                            and saves.get('finish_taken') == []
                            and saves.get('finish_written') == [])),
                        'direct heat conflicts with saved predictors or pool work')
                direct += 1
    if not calls:
        # A direct step has no reconstruction pass. An empty report alone also fits
        # legacy heat computed in the caller, so require the kernel record for every step.

        def _restored(row):
            if type(row) is not dict or type(row.get('predictor_saves')) is not dict:
                return False
            saves = row['predictor_saves']
            return (saves.get('taken') == ['low-high']
                    or (saves.get('taken') == [] and saves.get('finish_taken') == ['issue']))

        # At width one the serial loop bypasses the pool, so live heat can also leave calls empty.
        advice = ' At width one, live heat runs in the caller. Rerun on a freer host.' if workers == 1 else ''
        require(totals['calls'] == totals['faces'] == totals['collected'] == 0
                and type(paths) is list and bool(paths) and direct + sum(map(_restored, paths)) == len(paths),
                'pool report lacks calls, and not every heat call was restored from its saved pair or finish issue' + advice)
        restored_pairs = sum(1 for row in paths if row.get('predictor_saves', {}).get('taken') == ['low-high'])
        restored_issues = len(paths) - restored_pairs - direct
        return {'workers': workers, 'calls_total': 0, 'calls_kept': 0, 'workers_per_call': [], 'faces_per_worker': [],
                'in_caller_total': 0, 'worker_problems': problems, 'all_calls_kept': True, 'faces': totals['faces'],
                'assembly_observer_bound': bound, 'route_counts': {}, 'largest_call_all_workers_computed': None,
                'restored_pairs': restored_pairs, 'restored_issues': restored_issues,
                **({'direct_calls': direct, 'direct_workers': 1} if direct else {})}
    used, worker_faces, largest = [], [], None
    for call in calls:
        require(call.get('fallback') is None and call.get('second_fallback') is None and
                call.get('worker_traceback') is None and call.get('restarted') is False, 'a heat call fell back')
        require(call.get('strict') is True, 'a heat call ran without strict heat workers')
        require(call.get('configured') == workers,    # r38 E-3: one launch, one width
                f'a heat call ran under {call.get("configured")!r} workers, not the launch\'s {workers}: the pool was set twice')
        given, wanted = call.get('faces'), call.get('to_reconstruct')
        require(type(given) is int and type(wanted) is int and 0 < wanted <= given,
                'a heat call lacks its face and reconstruction counts')
        if call.get('saved_faces', 0) == given:
            # every face of the call came from its save: no worker started, none computed
            require(call['collected'] == 0 and call['in_caller'] == 0 and call.get('processes') == [],
                    'a heat call restored from its save also computed faces')
            continue
        processes, count = call.get('processes'), call.get('workers')
        # r6 pools a call with fewer than two workers only with a fallback (pool r4 :1021) and never hands it a
        # small face set (functionals_kernel_owned.py:325-333), so r2's serial-by-design branch is gone. workers(budget, faces) may
        # size a call below the setting (pool r4 :245-289); each call must use all it started.
        require(type(count) is int and 2 <= count <= workers and type(processes) is list and len(processes) == count,
                'a heat call did not run every worker it started')
        require(all(type(row) is dict for row in processes), 'a heat worker row is not a record')
        faces = [row.get('faces') for row in processes]
        require(all(type(value) is int and value >= 0 for value in faces) and any(faces),
                'a heat call lacks per-worker face counts')
        # Faces go one at a time to whichever worker is ready; one still starting when a short call ends computes
        # nothing and is ended by the caller (pool r4 :634 records ended_by_caller as forced and not ended by
        # itself): only such a worker may exit non-zero.
        # S-6: a cap/integrity test of the pool's own workers, not of how an earlier step ended: it stays stopping.
        require(all(row.get('exit_code') == 0 or (row.get('faces') == 0 and row.get('ended_by_caller') is True)
                    for row in processes), 'a heat worker exited non-zero')
        require(call.get('in_caller') == 0 and sum(faces) == call.get('collected'),
                'the caller computed faces the workers should have')
        check_rows(processes, bound)
        # Refuter F2, tightened by the smoke and pre-review IV1-r3-1: check_rows judges compiled routes only. A worker
        # reports its route after each face it computes (pool r4 :1658-1676) and loads H3 only to certify a face, so
        # one whose faces were all boundary-power (Neumann) faces reports NOT_OBSERVED (functionals_kernel_owned _face :201-205).
        # Any other route ('unavailable: ...', OBSERVATION_FAILED, none) ran outside the compiled H3 route or hid it.
        # NOT_OBSERVED workers together may hold no more faces than the call's Neumann faces (faces - to_reconstruct,
        # pool r4 :953-954, :1007-1009); every kept call has faces to reconstruct, so then at least one worker per
        # call reports 'compiled'. The fix chat's r6d cells (2 and 8 workers on 36 faces) show every worker compiled.
        reported = [row['candidate_heat_route'] if type(row.get('candidate_heat_route')) is dict else None
                    for row in processes if row.get('faces')]
        require(all(type(route) is dict and route.get('route') in ('compiled', 'NOT_OBSERVED') for route in reported),
                'a heat worker computed faces without reporting the compiled heat route')
        unobserved = sum(row['faces'] for row in processes
                         if row.get('faces') and row['candidate_heat_route'].get('route') == 'NOT_OBSERVED')
        require(unobserved <= given - wanted,
                f"heat workers that never loaded H3 computed {unobserved} faces, more than the call's "
                f'{given - wanted} boundary-power faces')
        used.append(count)
        worker_faces.append(faces)
        if largest is None or call['collected'] > largest['collected']:
            largest = call
    # every kept call restored from its saves (largest None): this run cannot show how the pool was used
    # TC 23:4x and the R6-1 backstop: every configured worker computed faces in the largest call, where all are
    # ready long before it ends. A run whose heat stayed in the caller has no kept call and stopped above.
    # K8: diagnostic (how the pool was used, not what it computed; a call sized below the setting is lawful): journaled.
    largest_all = None if largest is None else (largest['workers'] == workers
                                                and all(row['faces'] > 0 for row in largest['processes']))
    routes = {}
    for call in calls:
        for row in call['processes']:
            route = row.get('candidate_heat_route')
            observation = route.get('assembly_observation') if type(route) is dict else None
            key = (f'{route.get("route")}/{observation.get("status") if type(observation) is dict else None}'
                   if type(route) is dict else repr(route))
            routes[key] = routes.get(key, 0) + 1
    return {'workers': workers, 'calls_total': totals['calls'], 'calls_kept': len(calls), 'workers_per_call': used,
            'faces_per_worker': worker_faces, 'in_caller_total': totals['in_caller'], 'worker_problems': problems,
            'all_calls_kept': totals['calls'] == len(calls), 'faces': totals['faces'], 'assembly_observer_bound': bound,
            'route_counts': routes, 'largest_call_all_workers_computed': largest_all}


def check_receipt(path, status, *, pin, prior):
    """prior(ok, what): place 2, the status tests (decision 285); production_acceptance stays a refusal."""
    receipt = load_json(path)
    status_ok = receipt.get('status') == status
    clean_ok = receipt.get('errors') == [] and receipt.get('final_reserved_bytes') == 0
    prior(status_ok, f'{path} status {receipt.get("status")} is not {status}')
    prior(clean_ok, f'{path} records errors or retained reservations')
    require(receipt.get('production_acceptance') is False, f'{path} production_acceptance is not False')
    return receipt, pin


# #91 Slice 2b: reader r6 = r5 (ae485a7e; 1954: no source binding) that also accepts a forward window with no
# reconstruction entry, a step whose heat calls all reopened their saved pairs; producer_checks binds that to the pool.
CHECK3_READER_SHA = '3bd74817addcd673314476b3922ecac46bf3b2bc772d98664deb25eafd6e68b5'
CHECK3_READER = Path(__file__).resolve().with_name('check3_receiving_diagnostic_r6.py')    # the file of that pin
CHECK3_CLOCK = 'time.monotonic_ns; same-host system monotonic clock'
CHECK3_PHASES = (
    'actual-composed-heat-forward', 'heat-low-predictor', 'heat-certified-polygon-reconstruction',
    'heat-worker-fallback', 'heat-conservative-finish', 'heat-finish-correction',
    'heat-finish-closed-guard', 'heat-finish-issue', 'heat-native-projection',
    'heat-projection-decode', 'heat-projection-exact', 'heat-result-packaging',
    'heat-checkpoint-save', 'heat-exterior-finish', 'endpoint-store-publish')
CHECK3_R3_PHASES = (*CHECK3_PHASES[:13], 'heat-checkpoint-r3-checks', *CHECK3_PHASES[13:])
def check3_config(config):
    part = shape(config['check3'], {'reader', 'heat_phases', 'clock'}, 'check3')
    pinned(part['reader'], 'CHECK3 reader')
    require(Path(part['reader']['path']).is_absolute() and part['reader']['sha256'] == CHECK3_READER_SHA,
            'CHECK3 reader is not the absolute accepted receiving source')
    require(type(part['heat_phases']) is list and tuple(part['heat_phases']) in (CHECK3_PHASES, CHECK3_R3_PHASES),
            'CHECK3 phase list is not the selected driver inventory')
    require(part['clock'] == CHECK3_CLOCK, 'CHECK3 selected same-host clock differs')
    return part


def check3_ordinary_file(path):
    require(Path(path).is_absolute(), 'CHECK3 requires absolute selected paths')
    path = Path(os.path.abspath(path))
    require(stat.S_ISREG(refuse_reparse(path).st_mode), f'CHECK3 file is not regular: {path}')
    for parent in path.parents:
        require(stat.S_ISDIR(refuse_reparse(parent).st_mode), f'CHECK3 ancestor is not ordinary: {parent}')
    return path


def profile_source_selection(config, profile):
    """Resolve the workspace and the native root for this profile."""
    require(type(profile.get('workspace')) is str and Path(profile['workspace']).is_absolute(),
            'CHECK3 requires the absolute selected workspace')
    workspace = Path(os.path.abspath(profile['workspace']))
    native = Path(os.path.abspath(workspace / profile['native_root']))
    require(same_path(native, config['package']['root']) and inside(native, workspace),
            'CHECK3 native root differs from selected installed package/workspace')
    return workspace, native


def check3_bindings(config):
    """Independent config selection, never authority copied from a journal."""
    part = check3_config(config)
    reader_path = check3_ordinary_file(part['reader']['path'])
    require(sha_file(reader_path) == part['reader']['sha256'], 'CHECK3 accepted reader source changed')
    return {'heat_phases': part['heat_phases'], 'clock': part['clock'],
            'reader': {'path': str(reader_path), 'sha256': part['reader']['sha256']}}


def check3_artifacts(receipt_path):
    path = Path(receipt_path)
    return {'guard': path.with_suffix('.guard.json'),
            'producer_journal': path.with_suffix('.check3-producer.jsonl'),
            'sample_journal': path.with_suffix('.check3-samples.jsonl')}


def guard_within_receipt(config, guard, receipt):
    """CHECK3: the in-run guard is no weaker than the limits its own receipt records, and its floor the gate's."""
    _, RG = machine_modules(config)
    limits, held = guard.get('limits'), receipt.get('guard_limits')
    require(type(limits) is dict and type(held) is dict and type(limits.get('rss_bytes')) is int
            and type(held.get('rss_bytes')) is int and 0 < limits['rss_bytes'] <= held['rss_bytes']
            and type(limits.get('free_floor_bytes')) is int and limits['free_floor_bytes'] >= RG.FLOOR_BYTES,
            'CHECK3 guard weakens the resource policy its receipt records')


def receive_check3(config, binding, profile_sha, receipt_path, receipt, captured, *, execution_identity, move=None,
                   origin=None):
    """Authenticate the actual final producer/guard records, then cross the accepted reader boundary."""
    identities = receipt.get('identities')
    require(type(identities) is dict and identities.get('producer_identity') == profile_sha
            and identities.get('runtime_identity') == execution_identity,
            'CHECK3 producer does not bind selected profile and execution identity')
    path = check3_ordinary_file(receipt_path)
    producer_pin = captured.get(str(Path(receipt_path)))
    require(is_sha(producer_pin), 'CHECK3 producer receipt changed after capture')
    receipt = moved(move, receipt, origin)              # #126: a shared save's records name where they were written
    artifacts = check3_artifacts(receipt_path)
    for artifact in artifacts.values():
        check3_ordinary_file(artifact)
        pin = captured.get(str(artifact))
        changed = f'CHECK3 required producer/guard artifact changed after capture: {artifact}'
        require(is_sha(pin), changed)
    guard_sha = captured[str(artifacts['guard'])]
    guard = moved(move, load_json(artifacts['guard']), origin)
    supervisor = receipt.get('supervisor')
    require(type(supervisor) is dict and type(supervisor.get('receipt')) is str
            and same_path(supervisor['receipt'], artifacts['guard'])
            and type(guard.get('guardian')) is dict
            and type(guard['guardian'].get('pid')) is int and guard['guardian']['pid'] > 0
            and supervisor.get('pid') == guard['guardian']['pid']
            and supervisor.get('limits') == guard.get('limits')
            and supervisor.get('ownership') == guard.get('ownership'),
            'CHECK3 final guard differs from authenticated producer supervisor binding')
    nonce, parent = guard.get('nonce'), guard.get('parent')
    require(guard.get('schema') == 'atlas.private.continuation-guard.r3'
            and type(nonce) is str and len(nonce) == 32 and all(c in '0123456789abcdef' for c in nonce)
            and type(parent) is dict and set(parent) == {'pid', 'created_ticks'}
            and all(type(parent[k]) is int and parent[k] > 0 for k in parent)
            and parent['pid'] != guard['guardian']['pid']
            and guard.get('sample_interval') == .25,
            'CHECK3 final guard identity/schema/cadence differs')
    guard_within_receipt(config, guard, receipt)
    producer_ref, sample_ref = receipt.get('check3_producer'), guard.get('check3_samples')
    for reference, target in ((producer_ref, artifacts['producer_journal']),
                              (sample_ref, artifacts['sample_journal'])):
        require(type(reference) is dict and set(reference) == {'path', 'sha256', 'records', 'complete', 'schema'}
                and type(reference.get('path')) is str and same_path(reference['path'], target)
                and reference.get('sha256') == captured[str(target)], 'CHECK3 journal is not the captured actual output')

    # Compile only the independently pinned accepted reader bytes. No journal authorises executable code.
    reader_path = Path(binding['reader']['path'])
    raw = reader_path.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == CHECK3_READER_SHA, 'CHECK3 reader changed before loading')
    namespace = {'__file__': str(reader_path), '__name__': '_plan31_check3_receiving'}
    exec(compile(raw, str(reader_path), 'exec'), namespace)
    result = namespace['evaluate'](producer_ref, sample_ref, guard,
        expected_nonce=nonce, expected_parent=parent,
        expected_heat_phases=binding['heat_phases'], expected_clock=binding['clock'])
    measured = result.get('measured')
    require(result.get('schema') == 'atlas.check3.sampled-result.r2' and result.get('status') == 'RECORDED'   # K7
            and type(measured) is dict and set(measured) == CHECK3_MEASURED
            and measured['heat_peak_below_reread_peak'] in (True, False, None)
            and result.get('sampled_only') is True and result.get('continuous_peak_guarantee') is False
            and result.get('scientific_acceptance') is False, 'CHECK3 reader result contract differs')
    return {'schema': 'atlas.iv1-chain-check3-receiving.r1', 'selection': binding,
            'producer': {'path': str(path), 'sha256': producer_pin},
            'guard': {'path': str(artifacts['guard']), 'sha256': guard_sha},
            'producer_journal': producer_ref, 'sample_journal': sample_ref,
            'expected_nonce': nonce, 'expected_parent': parent, 'result': result}



class Chain:
    _carries = None, ()         # (last interval adopted in this process, end-carry names left on disk afterwards)
    _aside_from = 0             # first interval whose set-aside scratch has not yet been cleanly retired
    _live_read = False          # True once every failure dump in self.attempt has been hashed in this process

    _admitted = functools.cached_property(lambda self: {})      # (folder, save) -> bool from _safe_in_save
    _dumps = functools.cached_property(lambda self: {})         # (size, sha256) -> Path kept for that failure dump
    _kept_dumps = functools.cached_property(lambda self: set()) # currently retained dump Paths (O(1) membership)

    @functools.cached_property
    def _save(self):
        """The folder this save lies in."""
        return (self.move[2] if self.move is not None else
                os.path.commonpath([os.path.abspath(self.attempt), os.path.abspath(self.store)]))

    def _clearable(self, folder, save):
        """Whether ``folder`` lies in ``save`` with no link on the way, settled once. None: unreadable now, ask again."""
        key = folder, save
        if key not in self._admitted:
            try:
                self._admitted[key] = _safe_in_save(folder, save)
            except OSError:
                return None
        return self._admitted[key]

    @functools.cached_property
    def _asides(self):
        """Set-aside folders named by this run's journals, latest allocation per normalised base path winning,
        oldest first among surviving distinct folders. Read once: no folder is set aside after the first launch."""
        written_at = self.move[1] if self.move is not None else self._save
        sp = self._history_sp or (self.move[0] if self.move else self.save_points_module())
        history = journal_history(
            self.earlier, self._save, sp, written_at, verify=self.imported_save() is not None,
            admitted=self._admitted_history_doc, on_admit=self._remember_history_doc)
        found, prev_mix = {}, (None, 0)

        def claim(path, holder, key=None):
            if key is None:
                key = _norm_path(path)
            if holder is False:
                found.pop(key, None)                    # unfinished later allocation supersedes any stale recycled claim
                return
            entry = Path(path), Path(path)/holder
            if found.get(key) != entry:
                found.pop(key, None)                    # recycled name with new role moves to its newer position
                found[key] = entry

        for doc in reversed([self.journal, *history]):
            left, mix = (member(doc, 'resume', key) or {} for key in ('leftovers', 'mixed'))
            if mix:
                norm_archive = _norm_path(mix['archive'])
                reopens = mix.get('reopen_asides') or ()
                if norm_archive != prev_mix[0]:
                    claim(mix['archive'], 'trailing', norm_archive)
                    seen = 0
                else:
                    seen = prev_mix[1]
                for path in reopens[seen:]:
                    claim(path, 'trailing')
                prev_mix = norm_archive, max(seen, len(reopens))
            else:
                prev_mix = None, 0
            if left.get('aside'):
                claim(left['aside'], '' if left.get('moved') else False)
        self._drop_history_views()
        return list(found.values())

    finished = late = None      # class defaults: the reused step whose checks had ended; the one owed its checkpoint

    @staticmethod
    def acceptance_ended(step, doc):
        """Whether ``step``'s checks had ended when its journal ``doc`` stopped."""
        if 'accepted' in step:
            return True
        if (doc.get('schema') == CONTINUE_FROM or not passed_in(step)
                or any(item['step'] == step['step'] for item in doc.get('recorded', []))):
            return False
        if step['step'].endswith('-producer') or 'reused_from' in step:
            return type(step.get('checkpoint')) is dict and step is not doc['steps'][-1]
        return True

    def __init__(self, config, config_sha, config_path, *, home_admission=None, checked_profile=None):
        self.config, self.config_sha, self.config_path = config, config_sha, config_path
        self.home_admission = home_admission
        if checked_profile is None:
            profile, self.profile_sha = read_json(config['profile']['path'], config['profile']['sha256'])
            self.source_selection = None
        else:
            profile, self.source_selection = checked_profile
            self.profile_sha = config['profile']['sha256']
        self.raw_profile, self.move = profile, save_move(config, profile)       # #126: one rebase for profile and journals
        profile = self.profile = moved(self.move, profile, profile=True)
        self.profile_path = config['profile']['path']
        workspace = Path(profile['workspace'])
        self.attempt = Path(profile['output_directory'])
        self.store = Path(profile['store_directory'])
        self.queries = workspace/profile['completed_query_directory']
        self.journal_dir = Path(config['journal_directory']).absolute()
        self.env = {}                                   # built after the pre-checks, inside the journaled try
        self.journal = {'schema': JOURNAL_SCHEMA, 'config_sha256': config_sha, 'profile_sha256': self.profile_sha,
                        'chain_sha256': sha_file(__file__), 'records_mapped_against': MAPPED, 'started_utc': utc(),
                        'intervals': config.get('intervals', 1), **CHAIN_VALIDITY,
                        'steps': [], 'status': 'RUNNING', 'driver_identity': process_identity(os.getpid()),
                        'child_identities': []}                                 # R-1: from the start
        if self.move is not None:                       # #126: where this journal is written, after where the profile was
            self.journal['save_roots'] = [self.move[1], self.move[2]]
            self.note_workspaces(None)
        _child_hook[0] = self.note_child
        self.key_differs = False                        # S-1: the resume key differed (stop_reuse from resume_key)
        self.trees = {'attempt': self.attempt, 'store': self.store, 'queries': self.queries}
        self.launched, self.checkpoint, self.earlier, self.reusable, self.copied = False, None, None, {}, False
        self.written = {}                               # the last step checkpoint this journal wrote, which the next is listed against
        self._archived_through = -1
        self._archive_disabled = False
        self._events_stream = None
        self._events_hasher = None
        self._events_bytes = 0
        self.released = False
        self.overlap_stages = config['overlap']['stages'] if 'overlap' in config and config.get('full_core') else []
        self.whole = None                               # o4: the pair whose producer was reused; its reader must be too
        self.run_log = None
        self.producer_profile_words = self.reader_profile_words = ()
        self.reader_profile_selected = frozenset()
        self.package_change = None                     # RP: set by resume_key when the rule applies
        self._issued_commit = self._saved_commit = None
        self._admitted_commit = {}
        self.earliest_affected_step = None
        self.checkpoint_cost = None
        self.mixed_restart = None
        self._lineage = None
        self._admitted_history = {}
        self._history_sp = None
        self.admission_changes = set()
        self.reused_recorded = []                      # R-3: steps reused as recorded (place 3)
        self.pause_proved, self.brand_checked = False, False   # B-2, B-1
        self.continuation = config['continuation']
        self.source_intervals = validate_continuation(self.continuation, config.get('intervals', 1))
        resume = config['resume_from']
        if resume is not None:
            imported = self.imported_save()
            head, digest = read_journal_head(
                resume['path'], resume['sha256'],
                save=imported, ordinary=(imported is None))
            if self.move is None and type(head) is dict and head.get('save_roots'):   # #126: moved back home
                self.move = save_move(config, self.raw_profile, head)
                imported = self.imported_save()
                if imported is not None:
                    ordinary_file(resume['path'], imported)
            earlier = (replay_events(resume['path'], head, save=imported, verify=imported is not None)
                       if type(head) is dict and 'events' in head else head)
            if self.move is not None:       # #126: the history of where this save was written, then here
                history = earlier.get('save_roots') if type(earlier) is dict else None
                history = list(history) if type(history) is list and history else [self.move[1]]
                self.journal['save_roots'] = history if same_path(history[-1], self.move[2]) else history+[self.move[2]]
                # K9: copied since the earlier run wrote this journal (not a save moved before that run and restarted in place)
                self.copied = not same_path(written_root(self.move, earlier), self.move[2])
                self.note_workspaces(earlier)
                earlier = moved(self.move, earlier, written_root(self.move, earlier))
            steps = earlier.get('steps') if type(earlier) is dict else None
            require(type(steps) is list and earlier.get('schema') in EARLIER_SCHEMAS and
                    all(type(s) is dict and type(s.get('step')) is str for s in steps) and
                    len({s['step'] for s in steps}) == len(steps), 'resume_from is not a chain journal')
            self.released = earlier.get('status') in ('RUNNING', 'INTERRUPTED')
            release = (release_checks(
                config, earlier, digest, self.trees, profile, config_sha, copied=self.copied,
                # a diagnostic resume whose record names a build change: the time test follows its checks
                defer_interpreter_time=not self.copied and diagnostic_profile(profile) and not config['capture']
                and member(issue_record(config['issue_record']['path'], config['issue_record']['sha256'])[0],
                           'package_change', 'mode') == UPGRADE) if self.released else None)
            self.earlier, self.resume_dir = earlier, Path(resume['path']).parent
            self.reusable = {s['step']: s for s in steps}
            self.journal['resume'] = {'from': {'path': resume['path'], 'sha256': digest}, 'reused': [],
                                      'rerun_from': None, 'reason': None}
            self._bind_commit_restore(imported)
            if release is not None:
                self.journal['resume']['release'] = release
            if self.continuation is False:
                validate_resume_extent(earlier, resume['path'], config.get('intervals', 1), self.home())
        if self.continuation is True:
            old = self.earlier
            require(old.get('schema') == CONTINUE_FROM, f'continuation reads only an {CONTINUE_FROM} journal')
            require(old.get('status') == 'STOPPED' and old.get('stop') == CONTINUE_STOP,
                    f'continuation needs a journal stopped only by "{CONTINUE_STOP}"')
            require(tuple(s['step'] for s in old['steps']) == RETAINED and all(passed_in(s) for s in old['steps']),
                    f'continuation needs exactly steps {RETAINED} journaled as passed')
        elif self.source_intervals is not None:
            old = self.earlier
            source_k = self.source_intervals
            target_n = config.get('intervals', 1)
            require(old.get('status') == 'PASS',
                    f'continuation requires a PASS source journal, got {old.get("status")!r}')
            require('unfinished_step' not in old and 'post_check_failure' not in old and 'recorded' not in old,
                    'continuation refuses a journal with unfinished_step, post_check_failure, or recorded items')
            expected_steps = list(chain_steps(source_k))
            require([s['step'] for s in old['steps']] == expected_steps,
                    f'continuation requires exact sequential steps for source_intervals={source_k}')
            require(complete_adopted_intervals(old['steps']) == source_k + 1,
                    f'continuation requires all {source_k + 1} intervals cleanly adopted with checkpoints')
            extent, max_recorded = earlier_extent(old, resume['path'], self.home())
            if extent is not None:
                require(extent == source_k,
                        f'continuation source_intervals={source_k} differs from earlier configured intervals={extent}')
            else:
                require(max_recorded == source_k,
                        f'continuation source_intervals={source_k} differs from recorded extent {max_recorded}')
            self.journal['continued_from'] = {
                'path': resume['path'],
                'sha256': digest,
                'status': old['status'],
                'source_intervals': source_k,
                'target_intervals': target_n,
                'adopted_intervals': source_k + 1,
                'first_executed_step': interval_steps(source_k + 1)[0],
            }

    def stop_reuse(self, reason):
        """This step and every later one rerun."""
        if self.continuation:                                   # K1: a retained step never reruns
            raise ChainStop('continuation refuses: '+reason)
        covers = next((s['checkpoint']['covers'] for s in (self.earlier or {}).get('steps', [])   # r6: also before
                       if type(s) is dict and type(s.get('checkpoint')) is dict and 'covers' in s['checkpoint']), None)
        if covers and covers[-1] not in self.journal['resume']['reused']:     # K5: all covered steps or none
            raise ChainStop(f'resume refuses: one continuation checkpoint covers {covers}; '+reason)
        if self.reusable:
            self.journal['resume']['reason'] = reason
        self.reusable = {}

    def note_workspaces(self, earlier):
        """#126: the workspace and interpreter that records written at each root of this save name (a journal's
        ``written_with``), then the ones here: ``moved`` takes a record's paths under either, when outside the save,
        from the first to the second. A journal from before any move names its interpreter in its probe. Names this
        root held before the ones here (the save continued in place on another checkout or interpreter, any number of
        times) are kept in order in ``written_before``: the earlier records still carry them."""
        known = earlier.get('written_with') if type(earlier) is dict else None
        before = earlier.get('written_before') if type(earlier) is dict else None
        before = [names for names in before if type(names) is dict] if type(before) is list else []
        def named(profile, root, interpreter, package):
            # a workspace that is the save itself moves with the save; its package folder may now be elsewhere
            workspace = profile['workspace']
            return {'workspace': None if same_path(workspace, root) else workspace, 'interpreter': interpreter,
                    'package': package}
        raw = self.raw_profile
        first = named(raw, self.move[1], member(earlier, 'pre_checks', 'probe', 'base_prefix'),
                      os.path.abspath(os.path.join(raw['workspace'], raw['native_root'])))
        here = named(self.profile, self.move[2], self.config['interpreter']['root'], self.config['package']['root'])

        def remember(names):            # compared as written: moved() maps each spelling a record may carry
            if names != here and names not in before:
                before.append(names)
        # one entry per folder, however spelt: a folder's earlier holders go to written_before, in order
        groups, seen_known = {_norm_path(self.move[1]): (self.move[1], first)}, set()
        for root, names in (known.items() if type(known) is dict else ()):
            if type(names) is not dict:
                continue
            norm = _norm_path(root)
            if norm in seen_known:
                remember(groups[norm][1])
            seen_known.add(norm)
            groups[norm] = (root, names)
        active = _norm_path(self.move[2])
        if active in groups:
            remember(groups.pop(active)[1])
        self.move[4].clear()
        self.move[4].update({root: names for root, names in groups.values()})
        self.move[4][self.move[2]] = here
        self.journal['written_with'] = dict(self.move[4])
        if before:
            self.journal['written_before'] = before
            self.move[4][None] = before
        else:                           # drop what the provisional note_workspaces(None) recorded
            self.journal.pop('written_before', None)
    def pth_substituted(self, old):
        """#126 (A, Michael): this moved save's interpreter tree, with the earlier journal's .pth hash in place of the
        one line chain_restart rewrote, is the tree ``old`` recorded (interpreter_checks earlier_pth_tree_sha256)."""
        as_earlier = member(self.journal['pre_checks'], 'interpreter', 'earlier_pth_tree_sha256')
        if self.move is None or not is_sha(as_earlier) or as_earlier != member(old, 'interpreter', 'tree_sha256'):
            return False
        if 'pth_substitution' in self.config:
            self.journal['pth_substitution'] = dict(self.config['pth_substitution'])
        return True

    def resume_key(self):
        """R1's run-wide key: package and interpreter trees, profile, execution identity, audited environment, each
        equal at the earlier run's start (K43, decisions 273, 275: the end half is gone; nothing writes end values)."""
        pre, old = self.journal['pre_checks'], self.earlier.get('pre_checks')

        def kept(env):      # decision 298 / #144: ticket values and ATLAS_RESOURCES may differ between runs
            return ({k: v for k, v in env.items()
                     if not k.upper().startswith('RUNQ_') and k.upper() != 'ATLAS_RESOURCES'}
                    if type(env) is dict else env)
        pairs = {'profile': (self.profile_sha, self.earlier.get('profile_sha256')),
                 'environment': (kept(self.journal['environment']), kept(self.earlier.get('environment'))),
                 'package tree': (member(pre, 'package', 'tree_sha256'), member(old, 'package', 'tree_sha256')),
                 'interpreter tree': (member(pre, 'interpreter', 'tree_sha256'), member(old, 'interpreter', 'tree_sha256')),
                 'execution identity': (member(pre, 'execution_identity', 'execution_identity'),
                                        member(old, 'execution_identity', 'execution_identity'))}
        change = self.package_change_checks(pre, old)               # RP: None unless the rule applies
        if change is not None:
            upgrade = change.get('mode') == UPGRADE
            for name in ('package tree',) if upgrade else ('profile', 'package tree'):    # P-1, P-2 stand in for these
                pairs.pop(name)
            if change.get('execution_identity_matched') or upgrade:     # an upgrade record authorises both differences;
                pairs.pop('execution identity')                         # P-1 keeps the strict interpreter test
            if upgrade:
                pairs.pop('interpreter tree')
        differ = [name for name, (now, then) in pairs.items() if then is None or now != then]
        if 'interpreter tree' in differ and self.pth_substituted(old):
            differ.remove('interpreter tree')
        # #126 (D, Michael): a moved save whose setup differs stops with the reason, never redoing completed work
        # (a save still where it was written, rebased only for its workspace, gets the usual answer below)
        require(self.move is None or same_path(self.move[1], self.move[2]) or not differ,
                f'the moved save setup differs from its earlier run: {differ}; '
                'completed work is not redone: resume it where the recorded setup matches')
        if 'post_check_failure' in self.earlier:
            differ.append('post_check_failure')
        if differ:
            self.key_differs = True                                     # S-1: no stopped store is taken
            require(change is None, f'package change refuses resume: {differ}')
            self.stop_reuse(f'differs from the earlier journal or is not journaled there: {differ}')
        elif change is not None:
            # (an upgrade names no files: its admission modules are compared by extension_admission, its record's)
            admission_changes = set() if change.get('mode') == UPGRADE else changed_admission_steps(
                change, require_reviewed=not (diagnostic_profile(self.profile) and not self.config['capture']))
            if self.source_intervals is not None:
                require(not admission_changes,
                        f'package change continuation refuses shared resource admission changes: {sorted(admission_changes)}')
            self.brand(change)
            self.admission_changes = admission_changes

    def _bind_commit_restore(self, imported):
        # Keep the authoritative source even if this attempt fails before mixed rebind.
        resume = self.journal['resume']
        pending = member(self.earlier, 'resume', 'pending_commit_restore')
        if pending:
            if not member(self.earlier, 'resume', 'mixed'):
                raise ChainStop(f'Resume the interrupted mixed restart from {pending["path"]} on its original build')
            reader = pending['reader']
        else:
            committed = member(self.earlier, 'resume', 'mixed', 'committed')
            if not committed:
                return
            last = committed[-1]
            reader = interval_steps(last['interval'])[1]
            if last['action'] != 'restore' or last['step'] != reader or passed_in(self.reusable.get(reader)):
                return
        resume['pending_commit_restore'] = dict(resume['from'], reader=reader,
                                                imported=imported is not None or bool(pending and pending['imported']))

    def reopen_mixed_restart(self):
        record = member(self.earlier, 'resume', 'mixed')
        if record is None or self.source_intervals is not None:
            return
        legacy_unfinished = (
            'trailing' not in record
            and 'trailing_archived' not in record
            and not any(row['action'] != 'park' for row in record['committed'])
            and not any(step['step'] in record['groups'] for step in self.earlier['steps'])
        )
        all_parked = False
        if self.package_change is not None:     # another update
            if 'pending_commit_restore' in self.journal['resume']:
                raise ChainStop('Resume the interrupted mixed restart on its original build before another update')
            # Once all is set aside, the home holds this journal's work only
            parked = {row['interval'] for row in record['committed'] if row['action'] == 'park'}
            all_parked = parked.issuperset(row['interval'] for row in record['intervals'])
            if all_parked and 'trailing' not in record and not legacy_unfinished:
                return
        require(not self.key_differs and self.home_admission is not None and self.home_admission.owner.assigned(),
                'pending mixed history requires its matching diagnostic home and admitting owner')
        aside = Path(record['archive'])
        require(same_path(aside.parent, self.attempt.parent)
                and not any(inside(aside, root) or inside(root, aside) for root in self.trees.values())
                and re.fullmatch(r'(?:a|resume-aside-)[1-9][0-9]*', aside.name),
                'protected archive is outside its assigned aside')
        aside = self.save_points_module().ordinary_path(aside)
        origin = record['origin']
        imported = self.imported_save()
        save = self._save
        confine = imported if imported is not None else (save if inside(origin['path'], save) else None)
        if imported is not None:
            raw_original, _ = read_journal(origin['path'], origin['sha256'], save=imported, verify=True)
        else:
            orig_path = ordinary_file(origin['path'], confine) if confine is not None else check3_ordinary_file(origin['path'])
            raw_original = replay_events(orig_path, load_json(orig_path), save=confine, verify=False)
        original = moved(self.move, raw_original, written_root(self.move, raw_original))      # #126
        if confine is not None:
            written_at = self.move[1] if self.move is not None else save
            self._record_admitted_history(
                origin['path'], origin['sha256'], confine, written_at,
                imported is not None, raw_original, rebased_resume=original.get('resume'))
        trailing = None
        if 'trailing' in record or legacy_unfinished:
            complete_intervals = complete_adopted_intervals(original['steps'])
            total_intervals = max(self.config.get('intervals', 1) + 1, len(original['steps']) // 4 + 1)
            attempt_prefixes, store_names = MixedRestart.trailing_names(complete_intervals, total_intervals)
            if 'trailing' in record:
                raw_trailing = record['trailing']
                require(type(raw_trailing) is dict
                        and set(raw_trailing) <= {'attempt', 'store'}
                        and all(type(u) is str and u in attempt_prefixes for u in raw_trailing.get('attempt', ()))
                        and all(type(n) is str and n in store_names for n in raw_trailing.get('store', ())),
                        'mixed history names unassigned trailing outputs')
                trailing = {
                    'attempt': list(raw_trailing.get('attempt', ())),
                    'store': list(raw_trailing.get('store', ())),
                }
            elif not any(step_interval(step['step']) >= complete_intervals for step in self.earlier['steps']):
                aside_trailing = aside / 'trailing'
                live_attempt = tree_inventory(self.attempt, hashed=False)[2] if os.path.lexists(self.attempt) else {}
                live_store = tree_inventory(self.store, hashed=False)[2] if os.path.lexists(self.store) else {}
                recovered_attempt = sorted({
                    top for rel in live_attempt
                    if (top := rel.split('/', 1)[0]) in attempt_prefixes
                    and not os.path.lexists(aside_trailing / 'attempt' / top)
                })
                recovered_store = sorted(
                    name for name in live_store
                    if name in store_names
                    and not os.path.lexists(aside_trailing / 'store' / name)
                )
                if recovered_attempt or recovered_store:
                    trailing = {'attempt': recovered_attempt, 'store': recovered_store}
                elif all_parked:
                    return
        damaged = self.earlier
        try:
            self.earlier = original
            change = self.package_change_checks(self.journal['pre_checks'], original['pre_checks'])
        finally:
            self.earlier = damaged
        diagnostic_resume = diagnostic_profile(self.profile) and not self.config['capture']
        require(change is not None and (change['reviewed'] or diagnostic_resume),
                'mixed history no longer binds its original reviewed change')
        self.brand(change)
        self.admission_changes = changed_admission_steps(change, require_reviewed=not diagnostic_resume)
        self.mixed_restart = MixedRestart(self, aside, record['groups'], record['intervals'],
                                          origin, original, resuming=True, trailing=trailing)
        self.journal['resume']['mixed'] = copy.deepcopy(record)

    def package_change_checks(self, pre, old):
        """RP P-1, P-2 and the earlier proof for P-4 (integrity checks: any failure stops the chain), or None when the
        trees are equal or the record names no change from the earlier journal's tree (today's rule)."""
        now_tree, then_tree = member(pre, 'package', 'tree_sha256'), member(old, 'package', 'tree_sha256')
        if then_tree is None:
            return None
        part = self.config['issue_record']
        record, record_sha = issue_record(part['path'], part['sha256'])
        change = record.get('package_change')
        if type(change) is not dict or change.get('earlier_tree_sha256') != then_tree:
            return None
        mode = change.get('mode', 'patch_p1')
        require(mode in ('patch_p1', UPGRADE), f'package change: unknown mode {mode!r}')
        upgrade = mode == UPGRADE
        if not upgrade and now_tree == then_tree:
            return None
        earlier_exec, now_exec = member(old, 'execution_identity'), member(pre, 'execution_identity')
        earlier_identity = member(earlier_exec, 'execution_identity')    # K43: the start value only
        now_identity = member(now_exec, 'execution_identity')
        old_rt, now_rt = member(earlier_exec, 'runtime_sha256'), member(now_exec, 'runtime_sha256')
        old_ver, now_ver = member(earlier_exec, 'version'), member(now_exec, 'version')
        old_interp, now_interp = member(old, 'interpreter', 'tree_sha256'), member(pre, 'interpreter', 'tree_sha256')
        if upgrade:
            # a record staged against another journal (an earlier upgrade's, carried in a later configuration) is no
            # change from this one: every recorded earlier value must be this journal's
            anchors = {'earlier_execution_identity': earlier_identity, 'earlier_version': old_ver,
                       'earlier_runtime_sha256': old_rt, 'earlier_interpreter_tree_sha256': old_interp}
            if any(change.get(key) != value for key, value in anchors.items()):
                return None
            require(all(type(change.get('keeps_'+family)) is bool for family in
                        ('queries', 'enclosure', 'heat_faces', 'measurements')),
                    'package change: an upgrade record states each of its four keeps')
            require(diagnostic_profile(self.profile) and not self.config['capture'],
                    'package change: an upgrade needs a diagnostic profile and no capture')
        require(self.continuation is not True, 'package change: a continuation is refused')
        files, profile, readers = change.get('files'), change.get('earlier_profile'), record.get('readers')
        only = change.get('reader_files_only', False)                       # RFO
        require(type(only) is bool, 'package change: reader_files_only must be true or false')
        earliest = change.get('earliest_affected_step')
        if earliest is not None:
            require(is_step(earliest, self.config.get('intervals', 1)),
                    f'package change: earliest_affected_step {earliest!r} is not a configured step')
            require(not only or earliest in FIRST_LAUNCH,
                    f'package change: reader_files_only cannot target earliest_affected_step {earliest!r}')
        keeps = change.get('keeps_queries', True)                          # KQ (U-3)
        require(type(keeps) is bool, 'package change: keeps_queries must be true or false')
        reason = change.get('keeps_queries_reason', KEPT_BY_DEFAULT if 'keeps_queries' not in change else None)
        require(not keeps or type(reason) is str and bool(reason.strip()),
                'package change: keeps_queries true needs keeps_queries_reason, the fix reviewer\'s reason '
                '(review N-6)')
        keeps_e = change.get('keeps_enclosure', True)                      # the saved enclosures, as keeps_queries
        require(type(keeps_e) is bool, 'package change: keeps_enclosure must be true or false')
        reason_e = change.get('keeps_enclosure_reason', KEPT_BY_DEFAULT if 'keeps_enclosure' not in change else None)
        require(not keeps_e or type(reason_e) is str and bool(reason_e.strip()),
                'package change: keeps_enclosure true needs keeps_enclosure_reason, the reason of the fix reviewer')
        keeps_h = change.get('keeps_heat_faces', True)                     # the saved heat faces, as keeps_queries
        require(type(keeps_h) is bool, 'package change: keeps_heat_faces must be true or false')
        reason_h = change.get('keeps_heat_faces_reason', KEPT_BY_DEFAULT if 'keeps_heat_faces' not in change else None)
        require(not keeps_h or type(reason_h) is str and bool(reason_h.strip()),
                'package change: keeps_heat_faces true needs keeps_heat_faces_reason, the reason of the fix reviewer')
        require(keeps == keeps_e, 'package change: keeps_queries and keeps_enclosure share the query store: '
                'keep both or discard both')
        keeps_m = change.get('keeps_measurements', self.source_intervals is None)   # S-1 (F-6); a continuation takes none
        require(type(keeps_m) is bool, 'package change: keeps_measurements must be true or false')
        reason_m = change.get('keeps_measurements_reason', KEPT_BY_DEFAULT if 'keeps_measurements' not in change else None)
        require(not keeps_m or type(reason_m) is str and bool(reason_m.strip()),
                'package change: keeps_measurements true needs keeps_measurements_reason, the fix reviewer\'s reason')
        if self.source_intervals is not None:
            require(diagnostic_profile(self.profile),
                    'package change continuation requires a diagnostic profile')
            require(record.get('status') == REVIEWED,
                    'package change continuation requires a REVIEWED issue record')
            require(not only, 'package change continuation refuses reader_files_only')
            require(not keeps_m, 'package change continuation refuses keeps_measurements')   # its issuer writes false
            keeps_m, reason_m = False, None                     # a continuation resumes no producer part way
            require(earliest is not None and is_step(earliest, self.config.get('intervals', 1)),
                    'package change continuation requires a valid earliest_affected_step')
            require(step_number(earliest) > 4 * (self.source_intervals + 1),
                    f'package change continuation cannot target earliest_affected_step {earliest!r} '
                    f'inside adopted intervals 0..{self.source_intervals}')

        def named(row):
            return (type(row) is dict and type(row.get('path')) is str and row['path'] and
                    all(row.get(k) is None or is_sha(row.get(k)) for k in ('old_sha256', 'new_sha256')) and
                    (row.get('old_sha256'), row.get('new_sha256')) != (None, None) and
                    (type(row.get('old_copy')) is str or row.get('old_sha256') is None and row.get('old_copy') is None) and
                    type(row.get('diff')) is dict and type(row['diff'].get('path')) is str and
                    is_sha(row['diff'].get('sha256')))
        require(type(files) is list and (files == [] if upgrade else bool(files)) and all(named(row) for row in files) and
                len({row['path'] for row in files}) == len(files) and type(profile) is dict and
                type(profile.get('path')) is str and is_sha(profile.get('sha256')) and
                (upgrade or type(readers) is list and readers),     # an upgrade has no diff for anyone to have read
                'package change: the issue record\'s package_change is malformed '
                '(files with path, old/new hash, old_copy and diff; earlier_profile; readers)')
        root = self.config['package']['root']
        cached = _package_tree.get(root)                                    # 777: hashed once per run
        digest, members = cached if cached is not None and cached[0] == now_tree else tree_digest(root)[::3]
        require(digest == now_tree, 'package change P-1: the package tree differs from its pre-check')
        for row in files:
            require(members.get(row['path']) == row['new_sha256'], f'package change P-1: {row["path"]} is not at its new hash')
        earlier = dict(members)
        for row in files:
            if row['old_sha256'] is None:
                earlier.pop(row['path'])
            else:
                earlier[row['path']] = row['old_sha256']
        put_back = hashlib.sha256(json.dumps(earlier, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()
        require(upgrade or put_back == then_tree,
                'package change P-1: with the named files put back the tree is not the earlier '
                'journal\'s: a file differs that the record does not name, or an old hash is wrong')
        raw = Path(profile['path']).read_bytes()        # read once: checked against the journal's pin, then parsed
        require(profile['sha256'] == self.earlier.get('profile_sha256') and hashlib.sha256(raw).hexdigest() == profile['sha256'],
                'package change P-2: the earlier profile file is not the one the earlier journal recorded')
        earlier_profile = json.loads(raw, object_pairs_hook=_unique)
        require(type(earlier_profile) is dict and
                moved(self.move, earlier_profile, profile=True) == self.profile,               # #126
                'package change P-2: the profiles differ')
        require(is_sha(earlier_identity), 'package change: the earlier journal holds no execution identity')
        identity_matched = now_identity == earlier_identity
        identity_change = None
        if upgrade:
            # the build itself changed: nothing of the old build is put back or compared file by file. What changed is
            # recorded; the earlier journal's values are the anchors checked above.
            changed = [axis for axis, differs in (
                ('package', now_tree != then_tree), ('version', now_ver != old_ver), ('runtime', now_rt != old_rt),
                ('interpreter', now_interp != old_interp and not self.pth_substituted(old))) if differs]
            require(changed or not identity_matched, 'package change: the upgrade record names no change from the earlier run')
            # the admission modules (resources monitor and gate) are compared only where the hashed package holds them
            # and is the tree the earlier run hashed; a checkout takes them from its sibling shared/src, unrecorded
            admission = extension_admission(root, self.config['package']['top_level'], members, now_tree != then_tree)
            return {'record_sha256': record_sha, 'reviewed': record.get('status') == REVIEWED, 'mode': UPGRADE,
                    'files': files, 'earlier_tree_sha256': then_tree, 'earlier_profile': profile,
                    'runtime_identity': earlier_identity, 'reader_files_only': only,
                    'earliest_affected_step': earliest, 'execution_identity_matched': identity_matched,
                    'interpreter_matched': 'interpreter' not in changed,
                    'upgrade': {'mode': UPGRADE, 'changed': changed, 'admission_dependencies': admission,
                                'earlier_tree_sha256': then_tree, 'current_tree_sha256': now_tree,
                                'earlier_version': old_ver, 'current_version': now_ver,
                                'earlier_runtime_sha256': old_rt, 'current_runtime_sha256': now_rt,
                                'earlier_interpreter_tree_sha256': old_interp, 'current_interpreter_tree_sha256': now_interp,
                                'earlier_execution_identity': earlier_identity, 'current_execution_identity': now_identity},
                    'keeps_queries': keeps, 'keeps_queries_reason': reason if keeps else None,
                    'keeps_enclosure': keeps_e, 'keeps_enclosure_reason': reason_e if keeps_e else None,
                    'keeps_heat_faces': keeps_h, 'keeps_heat_faces_reason': reason_h if keeps_h else None,
                    'keeps_measurements': keeps_m, 'keeps_measurements_reason': reason_m if keeps_m else None}
        if identity_matched:
            if old_rt is not None:
                require(is_sha(old_rt) and is_sha(now_rt) and old_rt == now_rt,
                        'package change: invalid or shifted runtime_sha256 while execution_identity matched')
        else:
            require(is_sha(old_rt) and is_sha(now_rt) and old_rt == now_rt,
                    'package change: execution identity changed without matching runtime_sha256')
            require(type(old_ver) is str and bool(old_ver) and type(now_ver) is str and bool(now_ver)
                    and old_ver != now_ver,
                    'package change: execution identity changed without a package version change')
            identity_matched = True
            identity_change = {'earlier': earlier_identity, 'current': now_identity,
                               'earlier_version': old_ver, 'current_version': now_ver,
                               'runtime_constituents': 'matched'}
        return {'record_sha256': record_sha, 'reviewed': record.get('status') == REVIEWED,
                'files': files, 'earlier_tree_sha256': then_tree, 'earlier_profile': profile,
                'runtime_identity': earlier_identity, 'reader_files_only': only,
                'earliest_affected_step': earliest, 'execution_identity_matched': identity_matched,
                **({'execution_identity': identity_change} if identity_change is not None else {}),
                'keeps_queries': keeps, 'keeps_queries_reason': reason if keeps else None,       # KQ
                'keeps_enclosure': keeps_e, 'keeps_enclosure_reason': reason_e if keeps_e else None,
                'keeps_heat_faces': keeps_h, 'keeps_heat_faces_reason': reason_h if keeps_h else None,
                'keeps_measurements': keeps_m, 'keeps_measurements_reason': reason_m if keeps_m else None}   # S-1

    def brand(self, change):
        """RP brand (decision 129: BR3 on every save from here, BR6 as one file in the run's home above its folders)."""
        self.package_change = change
        self.earliest_affected_step = change.get('earliest_affected_step')
        brand = {'brand': BRAND, 'reason': 'resume-across-package-change',
                 'previous_profile_sha256': change['earlier_profile']['sha256']}
        self.journal['not_scientifically_permissible'] = brand
        self.journal['resume']['package_change'] = {
            'record_sha256': change['record_sha256'], 'files': change['files'],
            'earlier_tree_sha256': change['earlier_tree_sha256'], 'earlier_profile_sha256': change['earlier_profile']['sha256'],
            'reader_files_only': change['reader_files_only'], 'keeps_queries': change['keeps_queries'],   # KQ
            'keeps_queries_reason': change['keeps_queries_reason'],
            'keeps_enclosure': change['keeps_enclosure'], 'keeps_enclosure_reason': change['keeps_enclosure_reason'],
            'keeps_heat_faces': change['keeps_heat_faces'],
            'keeps_heat_faces_reason': change['keeps_heat_faces_reason'],
            'keeps_measurements': change['keeps_measurements'],                                          # S-1
            'keeps_measurements_reason': change['keeps_measurements_reason']}
        if change.get('earliest_affected_step') is not None:
            self.journal['resume']['package_change']['earliest_affected_step'] = change['earliest_affected_step']
        if 'execution_identity' in change:
            self.journal['resume']['package_change']['execution_identity'] = change['execution_identity']
        if 'upgrade' in change:         # each upgrade in its own journal; an existing brand file stays as it is (S-7)
            brand['upgrade'] = change['upgrade']
            self.journal['resume']['package_change'].update(
                mode=UPGRADE, upgrade=change['upgrade'],
                earlier_execution_identity=change['upgrade']['earlier_execution_identity'],
                current_execution_identity=change['upgrade']['current_execution_identity'])
        path = self.home()/BRAND_FILE          # r24 D-1 (098861a9 s2): a branded home stays branded, both reasons kept
        if os.path.lexists(path):
            raw = path.read_bytes() if path.is_file() else b''
            require(raw.startswith(BANNER.encode('utf-8')), f'brand: {path} is not a brand file')
            try:
                earlier = json.loads(raw[len(BANNER.encode('utf-8')):])['reason']
            except (ValueError, TypeError, KeyError):
                earlier = None
            require(type(earlier) is str, f'brand: {path} holds no reason after its banner')
            if earlier != brand['reason']:
                brand['also'] = earlier
        self.journal['resume']['package_change']['brand_file'] = str(self.brand_file(brand, keep=True))

    def brand_file(self, brand, keep):
        """The brand file in the run's home (F11:1266-1274, shared). keep: an existing file stays as it is (S-7);
        else an existing file must hold this brand's text."""
        home = self.home()
        require(len(home.parts) > 1, f'brand: the run has no home folder above its folders: {home}')
        text = BANNER + json.dumps(brand, indent=1, sort_keys=True) + '\n'
        path = home/BRAND_FILE
        if os.path.lexists(path):
            require(path.is_file() and (keep or path.read_bytes() == text.encode('utf-8')), f'brand: {path} differs')
        else:
            path.write_bytes(text.encode('utf-8'))
        return path

    def brand_recorded(self, reason='recorded-failed-step', **extra):
        """Decision 285: the first recorded item brands the run. A brand already there is kept and the reason added
        beside it; its file is never written a second time (S-7)."""
        brand = self.journal.get('not_scientifically_permissible')
        if brand is not None:
            if reason != brand['reason']:
                brand.setdefault('also', reason)
            return
        brand = {'brand': BRAND, 'reason': reason, **extra}                   # B-1: the change and what was taken
        self.journal['not_scientifically_permissible'] = brand
        self.journal['diagnostic_only'] = True
        brand['brand_file'] = str(self.brand_file(brand, keep=True))

    def pause_point(self, name):
        """B-2 (decision 811): before a launch, a pause request in the journal folder. A valid one ends the chain
        PAUSED here, at a step boundary; a malformed one is not obeyed, and the chain runs on and says so."""
        path = self.journal_dir/PAUSE_REQUEST
        if not os.path.lexists(path):
            return
        try:
            digest = sha_file(path)
            request = json.loads(path.read_bytes())
            valid = (type(request) is dict and request.get('schema') == PAUSE_SCHEMA and
                     all(type(request.get(key)) is str and request[key] for key in ('reason', 'utc')))
        except (OSError, ValueError):
            digest, valid = None, False
        if not valid:
            os.replace(path, self.journal_dir/'PAUSE-REQUEST.refused.json')
            self.journal.setdefault('pause_refused', []).append({'sha256': digest, 'before': name, 'reason': 'malformed'})
            self.save()
            return
        taken = self.journal_dir/'PAUSE-REQUEST.taken.json'
        os.replace(path, taken)
        pre = self.journal['pre_checks']
        self.journal['pause'] = {'request': {'path': str(taken), 'sha256': digest}, 'reason': request['reason'],
                                 'before': name, 'package_tree_sha256': member(pre, 'package', 'tree_sha256'),
                                 'interpreter_tree_sha256': member(pre, 'interpreter', 'tree_sha256')}
        self.journal['unfinished_step'] = name
        raise Paused(f'paused by request before {name}')

    def pause_resume(self):
        """B-2: a PAUSED journal resumes unbranded only when this start check's package and interpreter tree digests
        equal its pause record's (ledger B2-01). A differing tree with a recorded package change is a resume across
        a fix (branded as today); without one it stops."""
        pause, pre, old = self.earlier.get('pause'), self.journal['pre_checks'], self.earlier.get('pre_checks')
        if self.earlier.get('status') == 'STEP_LIMIT_REACHED':      # r32: stop_after is a pause by choice too
            pause = {'request': None, 'before': self.earlier.get('step_limit'),
                     'package_tree_sha256': member(old, 'package', 'tree_sha256'),
                     'interpreter_tree_sha256': member(old, 'interpreter', 'tree_sha256')}
        require(type(pause) is dict, 'B-2: a PAUSED journal without its pause record: a person decides')
        now = {'package_tree_sha256': member(pre, 'package', 'tree_sha256'),
               'interpreter_tree_sha256': member(pre, 'interpreter', 'tree_sha256')}
        paused_as_started = (pause.get('package_tree_sha256') == member(old, 'package', 'tree_sha256') and
                             pause.get('interpreter_tree_sha256') == member(old, 'interpreter', 'tree_sha256'))
        if self.pth_substituted({'interpreter': {'tree_sha256': pause.get('interpreter_tree_sha256')}}):
            pause = dict(pause, interpreter_tree_sha256=now['interpreter_tree_sha256'])   # #126 (A): that one line apart
        equal = all(pause.get(key) == value for key, value in now.items())
        self.journal['resume']['pause'] = {'request_sha256': (pause.get('request') or {}).get('sha256'),
                                           'before': pause.get('before'), **now, 'equal': equal}
        self.save()
        eligible = not self.key_differs and (
            equal
            or (self.package_change is not None
                and pause.get('interpreter_tree_sha256') == now['interpreter_tree_sha256']
                and pause.get('package_tree_sha256') == self.package_change['earlier_tree_sha256'])
            or (self.upgrading() and paused_as_started)     # nothing changed between its start and its pause
        )
        require(eligible,
                'B-2: the earlier pause failed positive eligibility checks (package, interpreter, environment, '
                'or post-check state): a person decides')
        self.pause_proved = equal and self.package_change is None and not self.key_differs

    def brand_resume(self):
        """B-1 (decisions 808, 811, 815; rulings 27, 27a): once, before the first launched step or at the end when
        every step was reused. What the resume took or left in place; branded unless nothing, a package change (today's
        brand) or a proved pause at a clean boundary."""
        if self.earlier is None or self.brand_checked:
            return
        self.brand_checked = True
        r = self.journal['resume']
        # #9642: a save kept in place is taken by any interval producer still to run, even one after the first rerun.
        first, steps = r.get('rerun_from') or '', chain_steps(self.journal['intervals'])
        reads = bool(first) and (first not in steps or any(step.endswith('-producer') and 'interval' in step
                                          for step in steps[steps.index(first):]))   # '': all reused, none runs
        left = ((['query leftovers'] if reads and 'kept_query_leftovers' in self.journal else []) +
                (['measurements'] if (r.get('measurements') or {}).get('taken') else []) +      # S-1: step 1 only
                (['completed-heat'] if reads and not self.heat_of_passed_step()                  # item 4
                 and os.path.lexists(self.attempt.parent/'completed-heat') else []))
        taken = list(r['reused']) + left
        clean = self.pause_proved and not left and 'leftovers' not in r
        clean_continuation = (self.source_intervals is not None and self.package_change is None
                              and not self.key_differs and not left and 'leftovers' not in r)
        stop = self.stop_kind()
        missing = [held[0] for held in self.arm_kinds() if not self.kind_proved(held)] if stop == 'outside' else []
        outside = stop == 'outside' and not missing and self.package_change is None and not self.key_differs
        r['brand_rule'] = {'change': 'package' if self.package_change is not None else 'none', 'taken': taken,
                           'pause_proved_clean': clean, 'stop': stop, 'kinds_not_proved': missing,
                           **({'continuation_clean': clean_continuation} if self.source_intervals is not None else {})}
        if self.package_change is None and taken and not clean and not clean_continuation and not outside:
            self.brand_recorded('resume-after-stop', change='none', taken=taken, stop=stop, kinds_not_proved=missing)
        elif outside and taken:                                   # 815, 818: as a pause
            pre = self.journal['pre_checks']
            r['outside_stop'] = {'status': self.earlier['status'],
                                 'kinds': {kind: OUTSIDE_STOP_PROVED[kind] for kind, _, _ in self.arm_kinds()},
                                 'package_tree_sha256': member(pre, 'package', 'tree_sha256'),
                                 'interpreter_tree_sha256': member(pre, 'interpreter', 'tree_sha256'),
                                 'digests_equal_to_earlier_start': True}
        first_k = step_interval(first) if first and _parse_step(first, allow_overlap=True) is not None else -1
        if first_k >= 2:
            self._archive_through(first_k - 2)
        self.save()

    def heat_of_passed_step(self):
        """Item 4 (2f05ebed; N-66): at a pause or clean continuation, completed-heat of a passed producer stays."""
        producers = [step for step in self.earlier['steps'] if step['step'].endswith('-producer')]
        return ((self.stop_kind() == 'pause' or self.source_intervals is not None)
                and bool(producers) and all(passed_in(step) for step in producers))

    def stop_kind(self):
        """B-1 (815, 818): how the earlier chain ended, by its journal. RUNNING or INTERRUPTED with no failed exit of a
        step: a stop from outside (a kill, a power cut, a caught interrupt). A failed exit: a failed step, also when
        the driver died after journaling it (F-4). A pause or stop_after: a pause."""
        status = self.earlier.get('status')
        failed = [s for s in self.earlier['steps'] if type(s.get('exit')) is int and s['exit'] != 0]
        if status in ('PAUSED', 'STEP_LIMIT_REACHED'):
            return 'pause'
        if failed:
            return 'failed-step'
        return 'outside' if status in ('RUNNING', 'INTERRUPTED') else 'other'

    def arm_kinds(self):
        """Proof for the two boundaries alone cannot qualify the arm's saving units."""
        return [['step-boundary', None, None], ['before-seal', None, None], ['saving-units unproved', None, None]]

    def kind_proved(self, held):
        """B-1 (818, 821): in the table, and for a unit at the revision its real kill passed on."""
        kind, unit, revision = held
        entry = OUTSIDE_STOP_PROVED.get(kind)
        return type(entry) is dict and (unit is None or (entry.get('revisions') or {}).get(unit) == revision)

    def home(self):
        return Path(os.path.commonpath([_long_abspath(p) for p in (self.attempt, self.store, self.queries, self.journal_dir)]))

    def data_only_import(self):
        """A save continued as data on this machine's Atlas (chain_restart's default): diagnostic only, branded in its
        own journal, with what was not checked named."""
        require(diagnostic_profile(self.profile), 'data_only needs a diagnostic profile')
        self.journal['data_only'] = True
        self.brand_recorded('data-only-import')
        self.journal['not_scientifically_permissible'].update(delivery='not_checked', layout_check='not_checked')
        self.save()

    def carry_brand(self, branded_home):
        """S-5: a resume or continuation from a journal holding recorded items or a brand, or from a home that held the
        brand file before this run, is branded before its first step, whatever its key says."""
        if 'recorded' in self.earlier or 'not_scientifically_permissible' in self.earlier or branded_home:
            self.brand_recorded('carried-from-earlier-run')
            self.save()

    def prior(self, ok, step, what):
        """Decision 285: a test of how a step ended. Recorded when the configuration says so; else refused, as before."""
        if ok:
            return
        require(self.config['record_failed_steps'], what)
        self.journal.setdefault('recorded', []).append({'step': step, 'what': what, 'status': 'RECORDED'})
        self.journal['diagnostic_only'] = True
        self.brand_recorded()
        self.save()
        self.log_event('WARNING', 'diagnostic_recorded', step=step, detail=what)

    def recorded_step(self, name):
        return any(item['step'] == name for item in self.journal.get('recorded', []))

    def package_recorded(self, entry, record):
        """Items a step's own record lists as `recorded` (the package's places 4 and 5): copied into the step's entry
        and recorded in the journal; with the switch off they are refused."""
        if 'recorded' not in record:
            return
        items = record['recorded']
        require(type(items) is list and items and all(type(item) is str for item in items),
                f'{entry["step"]}: its record\'s recorded list is malformed')
        entry['recorded'] = items
        for item in items:
            self.prior(False, entry['step'], item)

    def added_words(self, finalise=False):
        """Words appended only to a launched command and journaled as added_argv: never compared by reuse."""
        words = ['--record-failed-prior'] if self.config['record_failed_steps'] else []
        change = self.package_change
        if finalise and change is not None and change['reader_files_only']:
            words += ['--reuse-previous-run', change['earlier_profile']['path'],
                      '--reuse-previous-run-sha256', change['earlier_profile']['sha256']]
        return words

    def note_child(self, identity):
        """R-1: a probe's identity, journaled before it is waited on (once the journal folder exists)."""
        self.journal['child_identities'].append(identity)
        if self.journal_dir.is_dir():
            self.save()

    def package_release(self):
        """R-1a (decisions 750, 753, 757): after a kill, the package tree's time test; under a recorded package change
        whose checks passed in full for this resume (package_change is set only then: P-1's earlier tree, new hashes
        and put-back tree, P-2's profile) those checks stand in its place."""
        release = self.journal['resume']['release']
        if self.package_change is not None:
            release['package'] = {'package_change_checks': 'passed', 'record_sha256': self.package_change['record_sha256']}
        if self.copied:             # #126 (K9, Michael): a copied save's trees equal the recorded ones (resume_key)
            pre = self.journal['pre_checks']
            release['recorded_checksums'] = {name: member(pre, name, 'tree_sha256') for name in ('package', 'interpreter')
                                             if name == 'interpreter' or self.package_change is None}
        elif self.package_change is None:
            release['newest_file_utc']['package'] = newest_before(self.config['package']['root'],
                                                                  self.earlier['started_utc'], 'package')
        if release['newest_file_utc'].get('interpreter') == DEFERRED_TIME:
            # replaced under a checked upgrade: nothing of the earlier run can be writing it; else today's test
            replaced = 'interpreter' in member(self.package_change, 'upgrade', 'changed') if self.upgrading() else False
            release['newest_file_utc']['interpreter'] = (
                'replaced_under_cross_version_upgrade' if replaced else
                newest_before(self.config['interpreter']['root'], self.earlier['started_utc'], 'interpreter'))
        self.save()

    def upgrading(self):
        return self.package_change is not None and self.package_change.get('mode') == UPGRADE

    def partial_stop_reason(self, name, attempt_files):
        """A stale RUNNING chain can outlive a child that already wrote its failure receipt."""
        if self.key_differs:
            return 'changed resume key'
        stop = self.stop_kind()
        if not name.endswith('-producer'):
            return None if stop == 'pause' else 'first rerun is not the interrupted producer'
        mode = name.split('-')[1]
        directory = folder('run', mode)
        receipt = directory+'/run.json'
        if receipt not in attempt_files:
            # A second interruption before the copy was published still has the earlier issued source.
            if (mode == 'root' and stop == 'outside' and directory+'/'+MEASUREMENT_STORE not in attempt_files
                    and member(self.earlier, 'resume', 'measurements', 'taken')):
                return None
            return None if self.heat_of_passed_step() else 'no interrupted producer receipt'
        overlap = name.removesuffix('-producer')+'-overlap'
        if not any(step['step'] in (name, overlap) for step in self.earlier['steps']):
            return 'producer was not launched by the stopped chain'
        try:
            with (self.attempt/receipt).open(encoding='utf-8') as stream:
                result = json.load(stream)
            # The supervisor can record a child failure even when its final update to run.json failed.
            guard_file = directory+'/run.guard.json'
            if member(result, 'status') == 'STARTED' and guard_file in attempt_files:
                with (self.attempt/guard_file).open(encoding='utf-8') as stream:
                    guard = json.load(stream)
                if (member(guard, 'status') not in ('STARTING', 'RUNNING') or member(guard, 'reason') or
                        member(guard, 'workload_exit_code') is not None):
                    return 'guard recorded an abnormal or terminal outcome'
        except (OSError, ValueError):
            return 'unreadable producer or guard receipt'
        if not isinstance(result, dict) or result.get('mode') != stage_mode(mode) or (
                result.get('profile_sha256') != self.earlier.get('profile_sha256')):
            return 'producer receipt differs'
        if stop == 'outside' and result.get('status') == 'STARTED' and result.get('errors') == []:
            return None
        # A user cancellation may have a nonzero wrapper exit. A simultaneous solver or cleanup failure wins.
        supervisor = result.get('supervisor') or {}
        reason = member(supervisor, 'reason')
        if (reason == 'user_cancel' and
                supervisor.get('status') in ('PARENT_EXITED', 'HARD_STOPPED') and
                member(supervisor, 'cleanup', 'remaining') == [] and
                member(supervisor, 'cleanup', 'action_errors') == [] and
                result.get('status') == 'INTERRUPTED'):
            guard_error = {'source': 'continuation_guard', 'failure': 'Independent continuation guard: '+reason}
            errors = result.get('errors')
            if isinstance(errors, list) and errors and errors[-1] == guard_error and all(
                    e == guard_error or isinstance(e, dict) and e.get('type') == 'GuardAborted' and
                    member(e, 'first_raised', 'type') == 'GuardAborted' and
                    member(e, 'first_raised', 'message') == 'Independent guard: '+reason
                    for e in errors):
                return None
        return 'producer did not stop cleanly'

    def measurement_words(self, name):
        """S-1 (design 3942586a s7c): a resume whose first launch is step 1 names the stopped attempt's measurement
        folder, where settle moved it, to the producer. Not when the resume key differs, across a package change
        (F-6) unless its record says keeps_measurements, on a tree that is not diagnostic, or with capture."""
        if name != '1-root-producer' or self.earlier is None:
            return ()
        change = self.package_change
        # #91 (#9642): how the earlier producer stopped does not decide; each measurement is checked when read.
        why = (
            'the resume key differs' if self.key_differs else
            'package change' if change is not None and not change['keeps_measurements'] else
            'capture' if self.config['capture'] else 'open proofs' if self.config.get('open_proofs') else
            'not a diagnostic tree' if not diagnostic_profile(self.profile) else
            'the tree does not take resumed measurements' if not self.config.get('takes_resumed_measurements') else None)
        source = None
        if not why:
            moved = self.journal['resume'].get('leftovers')
            aside = self.mixed_restart.aside if self.mixed_restart is not None else (
                Path(moved['aside']) if moved and moved['moved'] else None)
            if aside is not None:
                candidate = aside/'attempt'/folder('run', 'root')
                if (candidate/MEASUREMENT_STORE).is_file():
                    source = candidate
            if source is None and self.mixed_restart is None:
                previous = member(self.earlier, 'resume', 'measurements') or {}
                if previous.get('taken') and (Path(previous['from'])/MEASUREMENT_STORE).is_file():
                    source = Path(previous['from'])
            if source is None:
                why = 'no stopped measurement store'
        self.journal['resume']['measurements'] = {'taken': why is None,
                                                  **({'from': str(source)} if why is None else {'reason': why})}
        if why:
            return ()
        return ('--resume-measurements', str(source))

    def earlier_save_words(self, mode):
        """Name kept legacy query and enclosure saves only on actual interval launches."""
        if stage_mode(mode) != 'interval' or self.earlier is None:
            return ()
        return self._interval_save_words

    @functools.cached_property
    def _interval_save_words(self):
        """The settled resume lineage is fixed for the remaining intervals of this chain."""
        change = self.package_change
        if change is not None:
            if not (change['keeps_queries'] and change['keeps_enclosure']):
                return ()
        elif self.key_differs or self.config.get('keep_query_leftovers', True) is not True:
            return ()
        builds = [change['runtime_identity']] if change is not None else []
        node = self._lineage_index()[self.journal['resume']['from']['sha256']]
        while (source := member(node['doc'], 'resume', 'from')) is not None:
            resume = node['doc']['resume']
            if resume.get('rerun_from') == '1-root-producer' and member(resume, 'brand_rule', 'taken') == []:
                break
            earlier = resume.get('package_change')
            if earlier is not None and not (earlier.get('keeps_queries') or earlier.get('keeps_enclosure')):
                break
            node = self._ancestor(source)
            if builds or earlier is not None:
                builds.append(node['execution_identity'])
        if not builds:
            return ()
        return (*(word for build in dict.fromkeys(builds) for word in ('--prior-execution-identity', build)),
                '--prior-legacy-family', 'query', '--prior-legacy-family', 'enclosure')

    def reuse(self, name, argv, outputs):
        """The earlier entry when every R1 condition holds for this step, else None (and nothing later is reused)."""
        mixed = self.mixed_restart
        deferred = mixed is not None and mixed.deferred(name)
        if not self.reusable and not deferred:
            return None
        if self.continuation and name not in self.reusable:      # K1: past the retained steps, launch from here
            self.reusable = {}
            return None
        doc = mixed.original_doc if deferred else self.earlier
        old, why = (mixed.original[name] if deferred else self.reusable.get(name)), None
        recorded = old.get('outputs') if type(old) is dict else None
        bare = type(old) is dict and passed_in(old) and 'checkpoint' not in old and not self.continuation
        paired = name.endswith('-producer') and (
            name[:-len('-producer')] + '-overlap' in self.reusable
            or member(self.earlier, 'resume', 'pair_producer_kept') == name)
        pair_half = (bare and paired and                                     # R-4: its reader did not pass
                     not passed_in(self.reusable.get(name[:-len('-producer')]+'-reader')))
        late = (self.released and bare and not paired and                    # R-2: killed before its checkpoint
                old is self.earlier['steps'][-1])
        passed = passed_in(old) and (type(old.get('checkpoint')) is dict or old.get('accepted') is True
                                     or self.continuation is True or late or pair_half)
        ended = (self.config['record_failed_steps'] and type(old) is dict and type(old.get('exit')) is int and   # place 3
                 (self.package_change is None or self.package_change['reader_files_only']) and   # r25 F-4: a fix reruns it
                 type(old.get('end_utc')) is str and not self.released and not name.endswith('-adopt')
                 and '--commit-interval' not in (old.get('argv') or ()))
        unit = name.endswith('-reader') and '--commit-interval' in ((old or {}).get('argv') or ())
        affected_admission, affected_step = self._affected(name, unit)
        affected = (affected_admission or affected_step) and (mixed is None or deferred)
        if deferred:
            reason = ('shared resource admission changed' if affected_admission else
                      f'affected by package_change earliest_affected_step ({self.earliest_affected_step})'
                      if affected_step else
                      'command or required receipt pin changed' if not self.same_command(name, old.get('argv'), argv, written_root(self.move, old)) else
                      'parent adoption pin changed' if not mixed.predecessor_matches(name) else None)
            if reason is not None:
                self.journal['resume']['mixed'].setdefault('reruns', {})[name] = reason
                return None
        if affected:
            why = ('a shared resource admission dependency changed' if affected_admission
                   else f'affected by package_change earliest_affected_step ({self.earliest_affected_step})')
        elif old is None:                                           # r21: e.g. steps 9-12 after an eight-step journal
            why = 'no entry in the earlier journal'
        elif not passed and not ended:
            why = 'not journaled as passed with a checkpoint'
        elif not deferred and not self.same_command(name, old.get('argv'), argv, written_root(self.move, old)):
            why = 'its command differs'
        elif type(recorded) is not dict or not {str(path) for path in outputs} <= set(recorded):
            why = 'not every expected output is journaled'
        if why is not None:
            if deferred:
                raise ChainStop(f'{name}: restored outputs failed acceptance: {why}')
            if self.source_intervals is None and affected and self.mixed_restart is None and self.home_admission is not None and self.home_admission.owner.assigned():
                self.mixed_restart = MixedRestart.plan(self, name)
                if self.mixed_restart is not None:
                    self.journal['resume']['reason'] = f'{name}: {why}'
                    self.reusable = {}
                    return None
            self.stop_reuse(f'{name}: {why}')
            return None
        if name.endswith('-producer') and self.package_change is not None and mixed is None:
            self._reuse_commit_producer(step_interval(name))
        imported = self.imported_save()
        pending = mixed and self.journal['resume'].get('pending_commit_restore')
        completing = pending and pending['reader'] == name
        if completing and pending['imported'] and imported is None:
            imported = self.home()
        if deferred and unit and imported is not None and not completing:
            resume = self.journal['resume']
            resume['pending_commit_restore'] = dict(resume['from'], reader=name, imported=True)
            completing = True
        if deferred:
            mixed.restore(name)
        if imported is not None:
            producer = name.endswith('-producer')
            if producer:
                self._admitted_commit.clear()
            self._admit_imported_outputs(name, recorded, imported)
            if producer or (unit and mixed is not None):
                # A producer alone can enter issued-verdict recovery on a retry back home.
                # Parked outputs become live together when their reader is restored.
                k = step_interval(name)
                _, reader, finalise, adopt = interval_steps(k)
                saved = self.reusable.get(reader) if producer else old
                if passed_in(saved) and 'commit_pins' in saved:
                    pins = saved['commit_pins']
                    for phase, stem, key in ((finalise, 'reader-verdict', 'verdict_sha256'),
                                             (adopt, 'adopted', 'adopted_sha256')):
                        if producer and mixed is not None and mixed.deferred(phase):
                            continue
                        outputs = {str(self.store/f'{stem}-interval-{k:04d}.json'): pins[key]}
                        self._admit_imported_outputs(phase, outputs, imported)
                        self._admitted_commit.update(outputs)
        from_sha = mixed.origin['sha256'] if deferred else self.journal['resume']['from']['sha256']
        entry = copy.deepcopy(old)
        entry.pop('accepted', None)                 # passed() sets it in this journal
        entry['reused_from'] = from_sha
        entry['producer_journal_sha256'] = (old.get('producer_journal_sha256')
                                            or self._producer_node(name, old, from_sha)['sha256'])
        self.finished = name if self.acceptance_ended(old, doc) else None
        self.late = name if late else None
        if not passed:
            self.reused_recorded.append(name)                     # R-3
        if deferred:
            entry['original_checkpoint'] = entry.pop('checkpoint')
        elif 'checkpoint' in old:                                 # place 3: the last checkpoint stays a passed step's
            self.checkpoint = old['checkpoint']
        pair = member(old, 'checkpoint', 'pair')                  # o4: a reused producer of a pair binds its reader
        self.whole = pair if type(pair) is list and pair[0] == name else None
        self.journal['resume']['reused'].append(name)
        if pair_half:                                             # R-4: K-2 sets its reader's files aside
            self.journal['resume']['pair_producer_kept'] = name
        self.prior(old['exit'] == 0, name, f'{name} exited {old["exit"]}')
        if completing:
            del self.journal['resume']['pending_commit_restore']
        return entry

    def _admit_imported_outputs(self, name, recorded, imported):
        for path, digest in recorded.items():
            if path in self._admitted_commit:
                actual = self._admitted_commit[path]
            else:
                require(os.path.lexists(path),
                        f'{name}: imported save output is missing: {path}')
                actual = sha_file(ordinary_file(path, imported))
            require(actual == digest,
                    f'{name}: imported save output differs from its journaled digest: {path}')

    def shared_pycache_dir(self):
        """#147: one user-owned shared bytecode cache via numba_cache.default_cache_root('pycache')."""
        cached = getattr(self, '_shared_pycache_dir', None)
        if cached is not None:
            return cached
        pkg_root = Path(os.path.abspath(self.config['package']['root']))
        nc = load_module('atlas_tectonics._private.numba_cache',
                         pkg_root / 'atlas_tectonics' / '_private' / 'numba_cache.py')
        self._shared_pycache_dir = Path(nc.default_cache_root('pycache'))
        return self._shared_pycache_dir

    def bytecode_words(self):
        return ['-X', f'pycache_prefix={self.shared_pycache_dir()}']

    def _strip_own_bytecode(self, argv, origin=None):
        """Strip this chain's own bytecode option (-B or authorised shared/legacy pycache_prefix), else return None."""
        if type(argv) is not list or len(argv) < 2:
            return None
        if argv[1] == '-B':
            return [argv[0], *argv[2:]]
        if len(argv) > 2 and argv[1] == '-X' and type(argv[2]) is str and argv[2].startswith('pycache_prefix='):
            prefix = moved(self.move, argv[2][len('pycache_prefix='):], origin)
            journal_dirs = [self.journal_dir, self.resume_dir]
            if self.mixed_restart is not None:
                journal_dirs.append(Path(self.mixed_restart.origin['path']).parent)
            if (same_path(prefix, self.shared_pycache_dir())
                    or (Path(prefix).name == 'pycache' and Path(prefix).parent.name == 'atlas')
                    or any(same_path(prefix, Path(jdir) / 'pycache') for jdir in journal_dirs if jdir is not None)
                    or (Path(prefix).name == 'pycache' and Path(prefix).parent.name == 'journal'
                        and inside(prefix, self.home()))):
                return [argv[0], *argv[3:]]
        return None

    def same_command(self, name, then, now, origin=None):
        """R1's command test; under RP (P-3) equal once the profile words are set aside, J1's being the earlier profile's.
        o4: an overlap reader's --overlap-spec value (this launcher's process and nonce) is set aside too."""
        then, now = spec_aside(then), spec_aside(now)
        if name == '5-interval-producer':
            then = seed_aside(then)
        own = self.bytecode_words()
        if type(now) is list and now[1:1 + len(own)] == own:
            stripped_then = self._strip_own_bytecode(then, origin)
            if stripped_then is not None:
                then = stripped_then
                now = [now[0], *now[1 + len(own):]]
        if self.package_change is None or (self.mixed_restart is not None and not self.mixed_restart.deferred(name)
                                           and self.mixed_restart.resuming):
            return _commands_match(then, now)
        profile = self.package_change['earlier_profile']
        earlier = profile_words(then, profile['path'], profile['sha256'])
        require(earlier is not None, f'package change P-3: {name}\'s journaled command does not hold the earlier profile')
        return _commands_match(earlier, profile_words(now, self.profile_path, self.profile_sha))

    def passed(self, entry, pair=None):
        """R2, after a step's acceptance: the three trees' file sizes (r16 D1); the checkpoint marks the step passed. o4: pair is
        an overlap producer's entry; the one checkpoint, taken after both ended, marks both."""
        name, reused = entry['step'], 'reused_from' in entry
        restored = reused and self.mixed_restart is not None and self.mixed_restart.deferred(name)
        retained = reused and self.continuation is True                       # K1: one checkpoint, after step 5
        if self.recorded_step(name) or retained and name != RETAINED[-1]:
            return
        if reused and not (restored or retained or name == self.late):
            entry['accepted'] = True                                          # the next save records it
            return
        if restored:
            entry['checkpoint'] = self.checkpoint
        else:
            self.write_checkpoint(entry)
        entry['accepted'] = True
        if name == self.late:                                                 # R-2
            self.journal['resume']['checkpoint_taken'] = name
        if pair is not None:
            self.checkpoint['pair'] = [pair['step'], name]
            pair.update(checkpoint=self.checkpoint, accepted=True)
        if retained:                                                          # K5
            self.checkpoint['covers'] = list(RETAINED)
            for step in self.journal['steps']:
                step.update(checkpoint=self.checkpoint, accepted=True)
        self.journal.pop('unfinished_step', None)
        if entry['step'].endswith('-adopt'):
            k = step_interval(entry['step'])
            if k >= 2:
                self._archive_through(k - 2)
        self.save()

    def save_points_module(self):
        if self.source_selection is None:
            self.source_selection = profile_source_selection(self.config, self.profile)
        return selected_diagnostic(self.source_selection, 'save_points')

    def write_checkpoint(self, entry):
        """R2: the three trees' file sizes (r16 D1) as found, in the step's checkpoint file (r30: also R-2's)."""
        sp = self.save_points_module()
        step_cost = sp.WriteCost()
        path = self.journal_dir/f'{entry["step"]}.checkpoint.json'
        if entry['step'] == interval_steps(self.config.get('intervals', 1))[-1]:
            self.written.clear()                    # the run's last list is a full one, so continuing it needs no earlier file
        entry['checkpoint'] = self.checkpoint = live_checkpoint(self.trees, path, write_cost=step_cost, since=self.written)
        if self.checkpoint_cost is None:
            self.checkpoint_cost = sp.WriteCost()
        self.checkpoint_cost.bytes += step_cost.bytes
        self.checkpoint_cost.seconds += step_cost.seconds
        self.journal['checkpoint_write_cost'] = self.checkpoint_cost.record()

    def imported_save(self):
        """The folder of a save taken as data or moved here, or None for a save its owner continues in place."""
        if self.move is not None or not self.config.get('data_only'):
            return self.move and self.move[2]
        SP, = shared_modules(self.config['package']['root'], ('atlas_shared.execution.save_points',))
        return SP.save_root(self.profile)

    def settle(self):
        """Use the last reused checkpoint to identify leftovers before the first launch."""
        if self.continuation is True:                                   # K1: checked once at the start instead
            return
        save = self.imported_save() if self.checkpoint is not None else None
        before = (dict.fromkeys(self.trees) if self.checkpoint is None else
                  read_checkpoint(self.checkpoint, save=save))
        # A child can report success before driver acceptance stops. R4 journals predate checkpoints.
        stopped_journal = self.earlier.get('status') == 'STOPPED' and self.earlier.get('schema') != CONTINUE_FROM
        produced = [Path(path) for step in self.earlier['steps']
                    if passed_in(step) and (not stopped_journal or type(step.get('checkpoint')) is dict)
                    for path in (step.get('outputs') or {})]
        reused = {_norm_path(path) for step in self.journal['steps'] if 'reused_from' in step
                  for path in (step.get('outputs') or {})}
        rerun_from = self.journal['resume'].get('rerun_from')
        # reopened by the build that stopped: package_change is then the first restart's, against the original run
        same_build = self.package_change is None or (self.mixed_restart is not None and self.mixed_restart.resuming)
        s3_verdict = None
        s4_hold = None
        if type(rerun_from) is str:
            parsed = _parse_step(rerun_from)
            if parsed is not None:
                _, k, _, phase = parsed
                recovering = phase == 'reader' and same_build and rerun_from == self._issued_commit
                if recovering or (phase == 'finalise'
                        and (same_build or self.package_change['reader_files_only'])):
                    s3_verdict = f'reader-verdict-interval-{k:04d}.json'
                if recovering or (phase == 'adopt' and same_build):
                    s4_hold = {'interval-catalog.json', 'interval-catalog.json.lock',
                               f'adopted-interval-{k:04d}.json'}
        rollback_outputs = set()
        if self.package_change is not None and type(rerun_from) is str:
            old_steps = self.earlier['steps']
            complete_intervals = complete_adopted_intervals(old_steps)
            rerun_num = step_number(rerun_from)
            rollback_outputs = {
                _norm_path(path)
                for step in old_steps
                if passed_in(step)
                and step_number(step['step']) >= rerun_num
                and step_interval(step['step']) >= complete_intervals
                for path in (step.get('outputs') or {})
                if not Path(path).name.startswith('adopted-')
            }
        if (s3_verdict is not None
                and _norm_path(self.store / s3_verdict) in rollback_outputs):
            s3_verdict = None
        units, keep, cut = {}, {}, {}
        last = next((step for step in reversed(self.journal['steps']) if 'reused_from' in step), None)
        bare = None                                 # r19 K-2: a reused producer with no checkpoint keeps its files
        if last is not None and 'checkpoint' not in last and last['step'].endswith('-producer'):
            reader = folder('reader', last['step'].split('-')[1])                         # r21: -0002 at interval 2
            bare = {reader, f'launch-{reader}', f'{reader}.tracking.json'}   # its reader's: aside
        for label, root in self.trees.items():
            kept = before.get(label)
            now = tree_inventory(root, hashed=False)[2] if os.path.lexists(root) else None
            if label == 'attempt':
                first = rerun_from
                keeping = (self.package_change['keeps_queries'] or self.package_change['keeps_heat_faces']
                           if self.package_change is not None else self.config.get('keep_query_leftovers', True))
                if keeping or (first == '1-root-producer' and
                        self.config.get('takes_resumed_measurements')):
                    # #91 (#9642): recorded for the journal only; no saved unit is dropped on it.
                    why = self.partial_stop_reason(first, now or {})
                    if why:
                        self.journal['resume']['partial_unit_ineligible'] = why
            if now is None:
                continue
            keep_queries_eligible = (
                label == 'queries'
                # #91 (#9642): kept however the producer stopped; each saved query is checked when read. Not across a
                # changed resume key: the query keys bind no package, profile or environment.
                and not self.key_differs
                # #91 Slice 2c: across a package change its record decides; without one the config (kept unless false)
                and (self.package_change['keeps_queries'] if self.package_change is not None
                     else self.config.get('keep_query_leftovers', True) is True)
            )
            if kept is None:
                found = {'': now}
            else:
                if label == 'queries' and self.source_intervals is None:
                    after_num = step_number(last['step']) if last is not None else 0
                    retired_q = (_retired_queries_after(self.earlier, after_num)
                                 | (_retired_queries_after(self.mixed_restart.original_doc, after_num)
                                    if self.mixed_restart is not None else set()))
                    if retired_q:
                        kept = {name: was for name, was in kept.items()
                                if name not in retired_q or (type(was) is int and now.get(name) == was)}
                        if type(self.journal.get('resume')) is dict:
                            self.journal['resume']['retired_queries'] = sorted(retired_q)
                if label == 'store' and s4_hold is None:
                    adoption_settled(kept, now)
                grown = grown_logs(kept, now) if label == 'queries' else {}
                if grown and not keep_queries_eligible:
                    cut = grown
                elif grown:
                    self.journal['grown_query_logs'] = grown
                    self.save()
                found = {unit: {name: size for name, size in now.items() if name == unit or name.startswith(unit+'/')}
                         for unit in leftover_units(root, kept)}
            # Reject disallowed leftovers before keep_queries_eligible can omit them.
            s3_s4_hold = set()
            if label == 'store':
                if s3_verdict is not None and s3_verdict in found:
                    s3_s4_hold.add(s3_verdict)
                if s4_hold is not None:
                    s3_s4_hold.update(s4_hold & found.keys())
            for unit, files in found.items():
                if unit in s3_s4_hold:
                    continue
                for name in files:
                    path = Path(root)/name
                    norm_path = _norm_path(path)
                    if norm_path in rollback_outputs:
                        continue
                    require(not path.name.startswith(OWNED), f'leftover {path} is an adoption or verdict file: a person decides')
                    require(norm_path in reused             # r18: held below
                            or not any(same_path(path, out) for out in produced),
                            f'leftover {path} is an output of a step journaled as passed: a person decides')
            # On clean PASS extensions, refuse any uncheckpointed leftover in attempt/store/queries before moving.
            if self.source_intervals is not None:
                require(not found and not cut,
                        f'continuation refuses uncheckpointed leftovers in {label}: {sorted([*found, *cut])[:5]}')
            # Each saved result is verified against its own request and digests when read, so the saves of a
            # producer that stopped in any way are kept (#9642). A differing resume key still moves
            # them aside.
            if found and keep_queries_eligible:
                self.journal['kept_query_leftovers'] = sum(len(files) for files in found.values())  # decision 267
                continue
            hold = {unit: files for unit, files in found.items()          # a reused (recorded) step's output: kept
                    if unit in s3_s4_hold
                    or any(_norm_path(Path(root)/name) in reused for name in files)
                    or bare is not None and not (label == 'attempt' and unit in bare)}           # r19 K-2
            found = {unit: files for unit, files in found.items() if unit not in hold}
            if label == 'store' and s4_hold is not None and '' in found:
                kept_catalog_files = {name: size for name, size in found[''].items() if name in s4_hold}
                other_files = {name: size for name, size in found[''].items() if name not in s4_hold}
                if kept_catalog_files:
                    hold = {**hold, '': kept_catalog_files}
                found = {**{u: f for u, f in found.items() if u != ''},
                         **({'': other_files} if other_files else {})}
            if hold:
                keep[label] = hold
            if found:
                units[label] = found
        heat = self.attempt.parent/'completed-heat'   # r24 (098861a9 s3): the step's home, RFI:1537; no tree
        # As the queries: each saved face is checked against its own inputs when read, so the faces of a producer
        # that failed are kept, and across a package change only when its record says keeps_heat_faces (F-5).
        if os.path.lexists(heat) and (self.package_change is None      # Slice 2c: as the queries
                and self.config.get('keep_query_leftovers', True) is not True
                and not self.heat_of_passed_step()                    # item 4: a passed step's, at a pause
                or self.package_change is not None and not self.package_change['keeps_heat_faces']
                or self.key_differs):                    # as the queries (#9642)
            require(heat.is_dir() and not any(inside(heat, root) for root in self.trees.values()),
                    f'{heat} is not a folder outside the trees')
            units['completed-heat'] = {'': tree_inventory(heat, hashed=False)[2]}
        if keep:
            self.journal['resume']['kept'] = keep
            self.save()
        if not units and not cut:
            return
        aside = free_aside(self.attempt.parent)
        require(not any(inside(aside, root) for root in self.trees.values()), 'the aside folder lies inside a tree')
        manifest = self.journal_dir/'leftovers.json'
        with manifest.open('x', encoding='utf-8') as stream:
            json.dump({'aside': str(aside), 'units': units, **({'cut': cut} if cut else {})}, stream, indent=1, sort_keys=True)
        self.journal['resume']['leftovers'] = {'manifest': str(manifest), 'sha256': sha_file(manifest),
                                               'aside': str(aside), 'moved': False}
        self.save()                                                      # journaled before anything moves
        for label, found in units.items():
            for unit in found:
                target = aside/label/unit if unit else aside/label
                target.parent.mkdir(parents=True, exist_ok=True)
                os.rename(Path(self.trees[label])/unit if unit else self.trees.get(label, heat), target)
        imported_sp = self.save_points_module() if cut and save is not None else None
        for name, size in cut.items():
            cut_log(Path(self.trees['queries'])/name, size['was'], aside/'queries'/(name+'.tail'),
                    imported_sp=imported_sp)
        self.journal['resume']['leftovers']['moved'] = True
        self.save()

    def settle_continuation(self):
        """Record K1 tree totals before any acceptance writes."""
        self.journal['resume']['continuation_trees'] = {
            label: dict(zip(('files', 'bytes'), tree_inventory(root, hashed=False)[:2], strict=True)) if os.path.lexists(root) else None
            for label, root in self.trees.items()}
        self.save()

    def _lineage_index(self):
        if self._lineage is None:
            self._lineage = {}
            if self.earlier is not None:
                from_ref = self.journal['resume']['from']
                self._lineage[from_ref['sha256']] = _journal_node(from_ref['sha256'], self.earlier)
            if self.mixed_restart is not None:
                orig_ref = self.mixed_restart.origin
                if orig_ref['sha256'] not in self._lineage:
                    self._lineage[orig_ref['sha256']] = _journal_node(
                        orig_ref['sha256'], self.mixed_restart.original_doc)
        return self._lineage

    def _launch_facts(self, path, raw_doc, rebased_resume=_MISSING):
        """Build O(1) projected launch facts, projecting ``resume`` before calling ``moved``."""
        if rebased_resume is _MISSING:
            raw_launch = _project_launch_resume(raw_doc.get('resume'))
            rebased_resume = (moved(self.move, raw_launch, written_root(self.move, raw_doc))
                              if raw_launch is not None else None)
        else:
            rebased_resume = _project_launch_resume(rebased_resume)
        return {
            'path': str(path),
            'resume': rebased_resume,
            'profile_sha256': raw_doc.get('profile_sha256'),
            'execution_identity': member(raw_doc, 'pre_checks', 'execution_identity', 'execution_identity'),
            'package_tree_sha256': member(raw_doc, 'pre_checks', 'package', 'tree_sha256'),
        }

    def _record_admitted_history(self, path, sha, confine, written_at, verified, raw_doc,
                                 *, sp=None, need_history=True, launch_facts=None, rebased_resume=_MISSING):
        """Cache projected launch facts (and history view only while retirement selectors remain unsettled)."""
        save = self._save
        if need_history and '_asides' not in self.__dict__ and 'resume' in self.journal:
            raw_hist = _project_history_resume(raw_doc.get('resume'))
            if raw_hist is not None:
                if sp is None:
                    if self._history_sp is None:
                        self._history_sp = self.move[0] if self.move else self.save_points_module()
                    sp = self._history_sp
                history_resume = sp.relocate(raw_hist, written_root((sp, written_at or save), raw_doc), save)
            else:
                history_resume = None
        else:
            history_resume = _MISSING
        if launch_facts is None:
            launch_facts = self._launch_facts(path, raw_doc, rebased_resume=rebased_resume)
        key = (_norm_path(path), sha, _norm_path(confine), _norm_path(written_at or save))
        self._admitted_history[key] = (verified, history_resume, launch_facts)

    def _drop_history_views(self):
        """Release history-only resume views once retirement selectors are settled."""
        for key, (verified, _, launch_facts) in self._admitted_history.items():
            self._admitted_history[key] = (verified, _MISSING, launch_facts)

    def _ancestor(self, ref, *, need_steps=False):
        lineage = self._lineage_index()
        sha = ref['sha256']
        node = lineage.get(sha)
        if node is not None and (not need_steps or node['steps'] is not None):
            return node
        path, imported = Path(ref['path']), self.imported_save()
        save = self._save
        confine = imported if imported is not None else (save if inside(path, save) else None)
        written_at = self.move[1] if self.move is not None else save
        if not need_steps and confine is not None:
            key = (_norm_path(ref['path']), sha, _norm_path(confine), _norm_path(written_at or save))
            hit = self._admitted_history.get(key)
            if hit is not None and (hit[0] or imported is None):
                lineage[sha] = _projected_launch_node(sha, hit[2])
                return lineage[sha]
        if imported is not None:                         # copied/moved/data_only save: confine and authenticate
            doc, _ = read_journal(path, sha, save=imported, verify=True)
        else:
            if confine is not None:
                path = ordinary_file(path, confine)
            doc = replay_events(path, load_json(path), save=confine, verify=False)
        if need_steps:                                   # legacy reused_from target upgrade: actual full consumer
            rebased = moved(self.move, doc, written_root(self.move, doc))
            lineage[sha] = _journal_node(sha, rebased)
            if confine is not None:
                self._record_admitted_history(
                    ref['path'], sha, confine, written_at, imported is not None, doc,
                    rebased_resume=rebased.get('resume'))
        else:                                            # launch-only miss: never relocate/retain full doc
            facts = self._launch_facts(ref['path'], doc)
            lineage[sha] = _projected_launch_node(sha, facts)
            if confine is not None:
                self._record_admitted_history(
                    ref['path'], sha, confine, written_at, imported is not None, doc,
                    launch_facts=facts)
        return lineage[sha]

    def _admitted_history_doc(self, ref, save, sp, written_at, verify):
        """Return a minimal ``{'resume': ...}`` view if this exact in-save ancestor was already admitted."""
        key = (_norm_path(ref['path']), ref['sha256'], _norm_path(save), _norm_path(written_at or save))
        hit = self._admitted_history.get(key)
        if hit is not None and hit[1] is not _MISSING and (hit[0] or not verify):
            return {'resume': hit[1]}
        return None

    def _remember_history_doc(self, ref, save, sp, written_at, verify, raw_doc):
        """Record projected launch facts for an in-save ancestor admitted during ``journal_history``."""
        self._record_admitted_history(
            ref['path'], ref['sha256'], save, written_at, verify, raw_doc,
            sp=sp, need_history=False)

    def _reachable_node(self, start_sha, target_sha, *, need_steps=False):
        lineage = self._lineage_index()
        pending, seen, index = [start_sha], {start_sha}, 0
        while index < len(pending):
            sha = pending[index]
            index += 1
            node = lineage[sha]
            if sha == target_sha:
                if need_steps and node['steps'] is None:
                    return self._ancestor({'path': node['path'], 'sha256': sha}, need_steps=True)
                return node
            for ref in (member(node['doc'], 'resume', 'from'), member(node['doc'], 'resume', 'mixed', 'origin')):
                if ref is not None and ref['sha256'] not in seen:
                    seen.add(ref['sha256'])
                    pending.append(self._ancestor(ref)['sha256'])
        require(False, f'broken lineage: journal {target_sha} is not an ancestor of {start_sha}')

    def _producer_node(self, name, entry, sha):
        """The journal whose run launched ``entry``, which journal ``sha`` holds (iterative)."""
        lineage = self._lineage_index()
        while True:
            if 'producer_journal_sha256' in entry:
                return self._reachable_node(sha, entry['producer_journal_sha256'])
            source = entry.get('reused_from')
            if source is None:
                return lineage[sha]
            node = self._reachable_node(sha, source, need_steps=True)
            sha, entry = source, node['steps'][name]

    def _current_identity(self):
        pre = self.journal['pre_checks']
        return (pre['package']['tree_sha256'], self.profile_sha, pre['execution_identity']['execution_identity'])

    def _step_uses_prior_package(self, entry):
        if self.package_change is not None:
            return True
        node = self._producer_node(entry['step'], entry, entry['reused_from'])
        return _node_identity(node) != self._current_identity()

    def preflight(self, name):
        """Before the first launch: free disk, and the issue record and grid the user named."""
        record = {'first_launch': name}
        if step_number(name) <= self.config.get('intervals', 1) * 4 + 1:      # a producer is still to run
            limits = store_limits(self.config, self.env)
            quota = self.profile.get('completed_query_limits', {}).get('max_store_bytes')
            require(type(quota) is int and quota > 0, 'profile completed_query_limits lacks max_store_bytes')
            need = limits['max_store_bytes'] + limits['max_staging_bytes'] + quota
            free = shutil.disk_usage(self.store.parent).free
            require(free >= need, f'disk headroom {free} B < {need} B set aside for each producer')
            record['disk'] = {'free_bytes': free, 'needed_bytes': need}
            record['issue'] = self.check_provider_issue(limits['grid_sha'])
        self.journal['preflight'] = record
        self.save()

    def check_provider_issue(self, expected_grid_sha):
        require_reviewed = not (diagnostic_profile(self.profile) and self.package_change is not None and
                                not self.config['capture'])
        return issue_checks(self.config, expected_grid_sha=expected_grid_sha, require_reviewed=require_reviewed)

    def producer_argv(self, mode, parent=None):
        args, _ = self.booking(mode)
        extra = []
        if parent is not None:                                    # r21: interval N >= 2, adopted(N-1) pin
            extra = extra+['--parent-adopted-sha256', parent]
        if self.config.get('open_proofs', False):                 # r21: proof-mode arm, producers only (D-9)
            extra = extra+['--open-proofs']
        if self.config.get('diagnostic_captures', False):
            extra = extra+['--diagnostic-captures']
        return self.command('producer', mode)+['--launch']+args+extra

    def save(self, *, durable=False):
        replace = self.home_admission.module.durable_replace if durable else os.replace
        save_journal(self.journal_dir/'CHAIN-JOURNAL.json', self.journal, replace)

    def _close_events(self):
        stream, self._events_stream = self._events_stream, None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass

    def _archive_through(self, through_k):
        """Move finished intervals through ``through_k`` into the companion NDJSON log before the next head save."""
        if self._archive_disabled or through_k <= self._archived_through:
            return
        buckets = {}
        kept_steps = []
        for step in self.journal['steps']:
            k = step_interval(step['step'])
            if self._archived_through < k <= through_k:
                buckets.setdefault(k, []).append(step)
            else:
                kept_steps.append(step)
        if not buckets:
            self._archived_through = through_k
            return
        resume = self.journal.get('resume')
        reused = resume.get('reused') if type(resume) is dict and type(resume.get('reused')) is list else None
        reused_by_k = {}
        kept_reused = None
        if reused is not None:
            kept_reused = []
            for name in reused:
                k = step_interval(name)
                if k in buckets:
                    reused_by_k.setdefault(k, []).append(name)
                else:
                    kept_reused.append(name)
        lines = []
        popped_check3 = []
        for k in sorted(buckets):
            rec = {'k': k, 'steps': buckets[k]}
            if k >= 1:
                ck = check3_key(k)
                if ck in self.journal:
                    rec['check3'] = self.journal[ck]
                    popped_check3.append(ck)
            if k in reused_by_k:
                rec['reused'] = reused_by_k[k]
            lines.append(json.dumps(rec, separators=(',', ':'), sort_keys=True, ensure_ascii=True) + '\n')
        payload = ''.join(lines).encode('utf-8')
        try:
            if self._events_stream is None:
                self._events_stream = (self.journal_dir / JOURNAL_EVENTS_NAME).open('xb')
                self._events_hasher = hashlib.sha256()
                self._events_bytes = 0
            self._events_stream.write(payload)
            self._events_stream.flush()
            os.fsync(self._events_stream.fileno())
        except OSError as error:
            self._close_events()
            self._archive_disabled = True
            self.log_event('WARNING', 'journal_archive_disabled',
                           detail={'through_k': through_k, 'error': f'{type(error).__name__}: {error}'})
            return
        self._events_hasher.update(payload)
        self._events_bytes += len(payload)
        self.journal['events'] = {
            'name': JOURNAL_EVENTS_NAME,
            'bytes': self._events_bytes,
            'sha256': self._events_hasher.hexdigest(),
        }
        self.journal['steps'] = kept_steps
        for ck in popped_check3:
            self.journal.pop(ck)
        if kept_reused is not None:
            resume['reused'] = kept_reused
        self._archived_through = through_k

    def command(self, route, mode):
        spec = self.config['routes'][route]
        k = stage_index(mode)
        return [self.config['python'], *self.bytecode_words(),
                self.config['entries'][spec['entry']]['path'], *spec['words'],
                '--profile', self.profile_path, '--profile-sha256', self.profile_sha,
                *([] if self.move is None else ['--save-root', self.move[2]]), '--mode', stage_mode(mode)] + (
                [] if k <= 1 else ['--interval', str(k)])

    def reader_command(self, mode):
        # Part of the compared command, so a records-only checkpoint cannot satisfy a proof request.
        return self.command('reader', mode) + (['--full-core'] if self.config.get('full_core') else [])

    def booking(self, stage):
        value = self.config['bookings'][stage]
        return ['--booking-bytes', str(value['bytes']), '--booking-basis', value['basis']], value['bytes']

    def first_launch(self, name):
        """Once, before the first launch, whether a step or a pair (o4): settle leftovers."""
        if self.launched:
            return
        if self.package_change is not None and self.package_change['reader_files_only'] and name not in FIRST_LAUNCH:
            require(not self.reused_recorded,                     # R-3 (N-13): before anything moves or launches
                    f'R-3: {self.reused_recorded} reused as recorded under reader files only: a person decides')
            self.package_change['reader_files_only'] = False      # an ordinary package change from here (D-1b, D-3)
            self.journal['resume']['package_change']['reader_files_only'] = False
            self.journal['resume']['reader_files_only_dropped'] = name
            self.save()
        if self.earlier is not None:
            self.journal['resume']['rerun_from'] = name
            if self.mixed_restart is None or self.mixed_restart.resuming:   # reopened: what its stopped step had left
                self.settle()
            else:
                self.mixed_restart.park()
            if not self.attempt.exists():
                self.attempt.mkdir()                             # step 1 reruns: empty, as on a fresh run
        self.preflight(name)
        self.launched = True

    def log_event(self, level, event, *, stamp=None, step=None, detail=None):
        if self.run_log:
            if event in ('run_finished', 'run_stopped'):
                detail = {**(detail or {}), **CHAIN_VALIDITY}
            self.run_log.event(level, event, utc=stamp if stamp is not None else utc(), step=step, detail=detail)

    def log_reused(self, entry):
        self.log_event('INFO', 'step_reused', step=entry['step'],
                       detail={'original_start_utc': entry.get('start_utc'),
                               'original_end_utc': entry.get('end_utc'), 'step_exit': entry.get('exit')})

    def log_finished(self, entry, *, can_record, **streams):
        code = entry['exit']
        level = 'INFO' if code == 0 else 'WARNING' if can_record else 'ERROR'
        self.log_event(level, 'step_finished', stamp=entry['end_utc'], step=entry['step'],
                       detail={'step_exit': code, **streams})

    def _begin_non_reused_step(self, name, added=()):
        self.pause_point(name)
        self.first_launch(name)
        words = tuple(added() if callable(added) else added) + self.measurement_words(name)
        self.brand_resume()
        return words

    def run(self, name, argv, outputs, launch_peak=None, added=()):
        entry = self.reuse(name, argv, outputs)                  # K43: no profile hash or probe before each launch
        if entry is not None:                                    # R1: only the launch is skipped
            self.journal['steps'].append(entry)
            self.log_reused(entry)
            return entry
        require(self.whole is None, f'{name}: a pair is reused whole or launched whole: {self.whole} share one checkpoint')
        if '--commit-interval' in argv and self._issued_commit != name and self.earlier is not None:
            if self._saved_commit == name:
                self._recover_commit(name, step_interval(name), stage_mode(name.split('-')[1]))
            if self._issued_commit != name and not self._uses_commit_interval(name.split('-')[1]):
                return None
        added = self._begin_non_reused_step(name, added)
        if self.config['capture'] and name == '5-interval-producer':        # C-1: the record judged is this launch's
            require(not os.path.lexists(self.attempt/'run-interval'/CAPTURE_FAILURE),
                    'capture: a failure record exists before step 5')
        MM, RG = machine_modules(self.config)
        entry = {'step': name, 'argv': argv, 'free_ram_at_launch': MM.free_memory()}
        if self.move is not None:
            entry['written_at'] = self.move[2]               # #126: its records name this root, for a later move
        if added:
            entry['added_argv'] = list(added)                    # beside the command, never part of it
        if launch_peak is not None:
            entry['ram_wait_seconds'], entry['free_ram_at_launch'] = wait_for_ram(
                MM, RG.start_need(launch_peak), self.config['ram_wait_seconds'], self.config['ram_poll_seconds'])
            entry['start_gate_bytes'] = RG.start_need(launch_peak)
        entry['start_utc'] = utc()
        self.journal['unfinished_step'] = name
        self.journal['steps'].append(entry)
        self.save()
        self.log_event('INFO', 'step_started', stamp=entry['start_utc'], step=name)
        with open(self.journal_dir/f'{name}.stdout.log', 'wb') as out, open(self.journal_dir/f'{name}.stderr.log', 'wb') as err:
            with subprocess.Popen(argv+list(added), env=self.env, cwd=self.journal_dir, stdout=out, stderr=err) as child:
                try:
                    entry['identity'] = process_identity(child.pid)            # R-1: before it is waited on
                    self.save()
                    entry['exit'] = child.wait()
                except BaseException:
                    child.kill()
                    child.wait()
                    raise
        entry['end_utc'] = utc()
        entry['outputs'] = {str(path): sha_file(path) for path in outputs if Path(path).is_file()}
        self.save()
        self.log_finished(entry, can_record=self.config['record_failed_steps'],
                          stdout=f'{name}.stdout.log', stderr=f'{name}.stderr.log')
        if '--commit-interval' in argv:
            require(entry['exit'] == 0, f'{name} exited {entry["exit"]}')
        else:
            self.prior(entry['exit'] == 0, name, f'{name} exited {entry["exit"]}')                   # place 1
        require(len(entry['outputs']) == len(outputs), f'{name} did not write every expected output')
        return entry

    def adopted_pin(self, k):
        """The digest of interval ``k``'s adoption, as its step recorded it."""
        adopt_step = interval_steps(k)[3]
        adopt = next(s for s in reversed(self.journal['steps']) if s['step'] == adopt_step)
        parent_path = str(self.store/f'adopted-interval-{k:04d}.json')
        parent_pin = adopt['outputs'].get(parent_path)
        if parent_pin is None:
            parent_pin = next((sha for p, sha in adopt['outputs'].items() if same_path(p, parent_path)), None)
        require(is_sha(parent_pin), f'{adopt_step} did not record {parent_path}')
        return parent_pin

    def stage(self, mode, parent=None):
        n = stage_index(mode)
        pkg_mode = stage_mode(mode)
        if self.config.get('commit_interval') and mode in self.overlap_stages:
            self._uses_commit_interval(mode)
        receipt_path = self.attempt/folder('run', mode)/'run.json'
        store_names = [self.store/f'{kind}-interval-{n:04d}.json' for kind in ('runner-record', 'sealed-awaiting-reader')]
        _, peak = self.booking(mode)
        expected_outputs = [receipt_path, *store_names]
        if pkg_mode == 'interval':
            expected_outputs.extend(check3_artifacts(receipt_path).values())
        name, argv = f'{n*4+1}-{mode}-producer', self.producer_argv(mode, parent)
        if mode in self.overlap_stages:                                   # o4
            entry = self.reuse(name, argv, expected_outputs)              # a pair is reused whole or launched whole
            if entry is None:
                return self.overlap_stage(mode, expected_outputs)
            self.journal['steps'].append(entry)
            self.log_reused(entry)
        else:
            entry = self.run(name, argv, expected_outputs, peak,
                             lambda: (*self.earlier_save_words(mode), *self.producer_profile_words))
        receipt, producer_sha = self.producer_checks(mode, entry)
        self.passed(entry)
        if self.config.get('stop_after') == name:                          # r20: the step limit
            raise StepLimit(name)
        if self._interval_uses_commit_helper(n, mode):
            return self.commit_interval_steps(mode, receipt, producer_sha)
        return self.reader_steps(mode, receipt, producer_sha)

    def record_check3(self, n, checked):
        measured = checked['result']['measured']
        self.journal[check3_key(n)] = {'status': 'RECORDED', **measured}
        if measured['heat_peak_below_reread_peak'] is not True:
            self.journal['diagnostic_only'] = True

    def producer_checks(self, mode, entry):
        n = stage_index(mode)
        pkg_mode = stage_mode(mode)
        run_dir = self.attempt/folder('run', mode)
        receipt_path = run_dir/'run.json'
        require(not (self.config['capture'] and pkg_mode == 'interval'),    # CAP: before any acceptance (C-3: not reusable)
                'capture: step 5 passed under pins issued for another identity')
        step = entry['step']
        if step == self.finished:
            if pkg_mode == 'interval':
                self.record_check3(n, entry['check3'])
            return None, entry['outputs'][str(receipt_path)]
        receipt, producer_sha = check_receipt(
            receipt_path, SEALED[pkg_mode], pin=entry['outputs'][str(receipt_path)],
            prior=lambda ok, what: self.prior(ok, step, what))
        entry['status'] = receipt['status']
        check_heat_record(receipt, pkg_mode)
        if pkg_mode == 'interval':
            entry['heat_pool'] = check_pool(receipt, parent_bound(self.config))
            r2_path = run_dir/'check3-received-r2.json'      # K1; K5: also a resume of a continuation journal
            r2_pin = next((sha for p, sha in entry['outputs'].items() if same_path(p, r2_path)), None)
            if self.continuation is True or r2_pin is not None:
                checked_path, pin = r2_path, r2_pin
            else:
                checked_path = run_dir/'check3-received.json'
                pin = next((sha for p, sha in entry['outputs'].items() if same_path(p, checked_path)), None)
            if pin is not None:                      # received before the stop
                checked = entry['check3']
            else:
                require('reused_from' not in entry or not self._step_uses_prior_package(entry),
                        f'package change P-6: the reused {step} stopped before its CHECK3 was received')
                try:
                    checked = receive_check3(self.config, self.journal['pre_checks']['check3_selection'],
                                             self.profile_sha, receipt_path,
                                             receipt, entry['outputs'],
                                             execution_identity=self.journal['pre_checks']['execution_identity']['execution_identity'],
                                             move=self.move if 'reused_from' in entry else None,  # #126: written before
                                             origin=written_root(self.move, entry) if self.move is not None else None)
                except Exception as error:
                    entry['check3'] = {'status': 'INVALID_EVIDENCE', 'error': type(error).__name__+': '+str(error)}
                    self.save()
                    self.prior(False, step, 'interval CHECK3 INVALID_EVIDENCE: '+str(error))    # r15: rule 4; switch off: r14's stop
                    return receipt, producer_sha
                restored_agrees(checked, entry['heat_pool'])
                raw = json.dumps(checked, indent=1, sort_keys=True, allow_nan=False).replace('\n', os.linesep).encode('utf-8')
                stream = tempfile.NamedTemporaryFile(
                    mode='wb', dir=checked_path.parent, prefix=f'.{checked_path.name[:64]}.',
                    suffix='.tmp', delete=False)
                temporary = Path(stream.name)
                try:
                    with stream:
                        stream.write(raw)
                        stream.flush()
                        os.fsync(stream.fileno())
                    self.save_points_module().durable_replace(temporary, checked_path)
                except BaseException:
                    temporary.unlink(missing_ok=True)
                    raise
                if self.move is not None:
                    entry['check3_written_at'] = self.move[2]
                pin = hashlib.sha256(raw).hexdigest()
            entry['outputs'][str(checked_path)] = pin
            entry['check3'] = checked
            self.record_check3(n, checked)
            self.save()
        return receipt, producer_sha

    def _uses_commit_interval(self, mode):
        config = self.config
        if not config.get('commit_interval'):
            return False
        for reason, excluded in (
                ('overlap', mode in self.overlap_stages),
                ('record_failed_steps', config['record_failed_steps']),
                ('reader_files_only', self.package_change is not None and self.package_change['reader_files_only']),
                ('tree', 'tree' in self.reader_profile_selected)):
            if excluded:
                self.journal['commit_interval'] = {'enabled': False, 'reason': reason}
                return False
        return True

    def _affected(self, name, unit):
        admission = (not self.admission_changes.isdisjoint(PHASES[1:]) if unit else
                     name.rsplit('-', 1)[-1] in self.admission_changes)
        step = (self.earliest_affected_step is not None and
                step_number(name) + (2 if unit else 0) >= step_number(self.earliest_affected_step))
        return admission, step

    def _reuse_commit_producer(self, k):
        # Refuse before even a producer-only checkpoint can turn an old verdict into
        # same-build recovery on the next restart. Mixed rollback owns its parked files.
        reader = interval_steps(k)[1]
        old = self.reusable.get(reader)
        if old is not None and '--commit-interval' not in (old.get('argv') or ()):
            return
        if any(self._affected(reader, True)):
            require(not passed_in(old) and not os.path.lexists(self.store/f'reader-verdict-interval-{k:04d}.json'),
                    'Settle the promotion on the original build first, then roll back from the interval producer')

    def _interval_uses_commit_helper(self, k, mode):
        eligible = self._uses_commit_interval(mode)
        if self.earlier is None:
            return eligible
        reader = interval_steps(k)[1]
        mixed = self.mixed_restart
        deferred = mixed is not None and mixed.deferred(reader)
        saved = mixed.original if deferred else self.reusable
        old = saved.get(reader)
        saved_argv = (old or {}).get('argv') or ()
        unit = '--commit-interval' in saved_argv
        same = self.package_change is None or (mixed is not None and mixed.resuming)
        affected = (mixed is None or deferred) and any(self._affected(reader, unit))
        if passed_in(old):
            checked = type(old.get('checkpoint')) is dict or old.get('accepted') is True
            if not affected and (checked or self.continuation is True or
                                 (self.released and old is self.earlier['steps'][-1])):
                if unit and self.config.get('full_core'):
                    require('--full-core' in saved_argv, 'full-core requires a full reader command')
                if unit and same and not deferred:
                    self._saved_commit = reader
                return unit
        if same and (mixed is not None or not (affected or (not unit and any(self._affected(reader, True))))):
            if self._recover_commit(reader, k, stage_mode(mode)):
                return True
        return eligible

    def _recover_commit(self, reader, k, mode):
        path = self.store/f'reader-verdict-interval-{k:04d}.json'
        if os.path.lexists(path) and (verdict := load_json(path)).get('status') == COMMIT_READER_PASS[mode]:
            if self.config.get('full_core'):
                require(verdict.get('reader_core') == 'full', 'full-core requires a full reader verdict')
            self._issued_commit = reader
            return True
        return False

    def commit_interval_steps(self, mode, receipt, producer_sha):
        n = stage_index(mode)
        _, reader, finalise, adopt = interval_steps(n)
        args, peak = self.booking('reader-'+mode)
        argv = self.reader_command(mode)+['--producer-receipt-sha256', producer_sha, '--commit-interval']+args
        verdict_path = self.store/f'reader-verdict-interval-{n:04d}.json'
        adopted_path = self.store/f'adopted-interval-{n:04d}.json'
        status = COMMIT_READER_PASS[stage_mode(mode)]
        added = ['--run-profile', 'stacks'] if 'stacks' in self.reader_profile_selected else []
        entry = self.run(reader, argv, [], peak, added=added)
        if entry is None:  # a reuse miss cannot authorise a fresh helper under an exclusion
            return self.reader_steps(mode, receipt, producer_sha)
        if 'reused_from' not in entry:
            directory = self.attempt/folder('reader', mode)
            files = (directory/name for name in ('reopen.json', 'reopen.guard.json', 'reopen.guard-control.json'))
            entry['outputs'] = {str(p): sha_file(p) for p in files if p.is_file()}
            verdict, verdict_pin = read_json(verdict_path)
            adopted, adopted_pin = read_json(adopted_path)
            require(verdict['status'] == status and adopted['status'] == COMMIT_ADOPTED,
                    f'{mode} interval publication did not pass')
            entry['commit_pins'] = {'verdict_sha256': verdict_pin, 'adopted_sha256': adopted_pin}
            entry['width_gate_passed'] = member(verdict, 'width_gate', 'passed')
            entry['status'] = status
            self.save()
        self.passed(entry)
        pins = entry['commit_pins']
        width = entry['width_gate_passed']
        for name, path, pin in ((finalise, verdict_path, pins['verdict_sha256']),
                                (adopt, adopted_path, pins['adopted_sha256'])):
            entry = self.reuse(name, argv, [path])
            if entry is not None:
                self.journal['steps'].append(entry)
                self.log_reused(entry)
            else:
                self._begin_non_reused_step(name)
                entry = {'step': name, 'argv': argv, 'execution': 'commit-interval', 'exit': 0,
                         'outputs': {str(path): pin}}
                if self.move is not None:
                    entry['written_at'] = self.move[2]
                self.journal['steps'].append(entry)
                if name == finalise:
                    entry.update(status=status, width_gate_passed=width)
                else:
                    receipt = receipt or load_json(self.attempt/folder('run', mode)/'run.json')
                    self.retire_adopted_interval_scratch(mode, receipt, entry)
                    entry['status'] = COMMIT_ADOPTED
                    self.save()
            self.passed(entry)
        return receipt, producer_sha

    def reader_steps(self, mode, receipt, producer_sha, entry=None, pair=None):
        """o4: stage()'s reader, finalise and adopt steps, moved; an overlap reader (entry) has already run, and its
        producer's entry (pair) shares the reader's checkpoint."""
        n = stage_index(mode)
        pkg_mode = stage_mode(mode)
        reader_dir = self.attempt/folder('reader', mode)            # r16 D2; r21: -0002 at interval 2
        if entry is None:
            args, peak = self.booking('reader-'+mode)
            words = ['--producer-receipt-sha256', producer_sha, '--launch']
            if self.whole is not None:                  # o4: a reused pair's reader, in its form (the spec set aside)
                words = ['--overlap-spec', '', '--launch']
            entry = self.run(f'{n*4+2}-{mode}-reader', self.reader_command(mode)+words+args,
                             [reader_dir/'reopen.json', reader_dir/'reopen.guard.json',
                              reader_dir/'reopen.guard-control.json'], peak, [*self.added_words(), *self.reader_profile_words])
        reopen_path = reader_dir/'reopen.json'
        step = entry['step']
        if step == self.finished:
            reopen_sha = entry['outputs'][str(reopen_path)]
            gate_sha = (load_json(reopen_path)['overlap_gate']['gate_sha256']
                        if '--overlap-spec' in entry['argv'] else None)
        else:
            reopen, reopen_sha = check_receipt(reopen_path, REOPENED[pkg_mode], pin=entry['outputs'][str(reopen_path)],
                                               prior=lambda ok, what: self.prior(ok, step, what))
            gate_sha = member(reopen, 'overlap_gate', 'gate_sha256')
            self.package_recorded(entry, reopen)
            entry['status'] = reopen['status']
        guard_sha = entry['outputs'][str(reader_dir/'reopen.guard.json')]
        control_sha = entry['outputs'][str(reader_dir/'reopen.guard-control.json')]
        self.passed(entry, pair)
        if pair is not None and 'checkpoint' not in pair:       # r15: the reader was recorded, so the pair got no checkpoint
            self.passed(pair)                                   # the producer passed: it gets one
            pair['checkpoint']['pair'] = [pair['step'], step]   # a resume still reuses the two together
            self.save()
        verdict_path = self.store/f'reader-verdict-interval-{n:04d}.json'
        entry = self.run(f'{n*4+3}-{mode}-finalise', self.reader_command(mode)+
                         ['--producer-receipt-sha256', producer_sha,
                          '--reopen-receipt-sha256', reopen_sha,
                           '--guard-receipt-sha256', guard_sha,
                           '--guard-control-sha256', control_sha,
                          '--finalise']+([] if gate_sha is None else ['--overlap-gate-sha256', gate_sha]),   # o4
                         [reader_dir/'reopen-final.json', verdict_path], None, self.added_words(finalise=True))
        if entry['step'] != self.finished:
            final = load_json(reader_dir/'reopen-final.json')
            require(final.get('status') == READER_PASS[pkg_mode] and final.get('errors') == [], f'{mode} finalise did not pass')
            self.package_recorded(entry, final)                                 # the final record's recorded list
            entry['status'] = final['status']
            entry['width_gate_passed'] = final.get('width_gate_passed')         # decides IV2 (reopen_fresh_restart.py:35-36)
        verdict_sha = entry['outputs'][str(verdict_path)]
        self.passed(entry)
        adopted_path = self.store/f'adopted-interval-{n:04d}.json'
        entry = self.run(f'{n*4+4}-{mode}-adopt', self.command('reader', mode)+
                         ['--verdict-sha256', verdict_sha, '--adopt'], [adopted_path])
        if entry['step'] != self.finished:
            entry['status'] = ADOPTED
            if 'reused_from' not in entry and not self.recorded_step(entry['step']):
                receipt = receipt or load_json(self.attempt/folder('run', mode)/'run.json')
                self.retire_adopted_interval_scratch(mode, receipt, entry)
            self.save()
        self.passed(entry)
        return receipt, producer_sha

    def retire_adopted_interval_scratch(self, mode, receipt, entry):
        """Retire within-interval producer resume caches once the interval is durably adopted.
        Root's start mesh stays until interval 1 adopts, because interval 1 restores it.
        Each interval's end-carry cache stays until the next interval adopts, because interval n+1 reads it."""
        n = stage_index(mode)
        to_retire, carries = [], []
        own = self.imported_save()                       # None for a save its owner continues in place
        clear = n >= 1 and self._clearable(self.queries, own if own and inside(self.queries, own) else self.queries)
        if clear and self.queries.is_dir():
            adopted, before = self._carries
            if n >= 2 and adopted != n - 1:              # this process did not adopt n-1: its checkpoint lists what it left
                last = interval_steps(n - 1)[3]
                steps = itertools.chain(reversed(self.journal['steps']),
                                        reversed((self.earlier or {}).get('steps', ())))
                prev = next((s for s in steps if s['step'] == last and 'checkpoint' in s), None)
                before = () if prev is None else (
                    read_checkpoint(prev['checkpoint'], save=own).get('queries') or ())
            files = sorted(self.queries.iterdir())
            carries = [path for path in files if _RETIRED_END_CARRY_RE.fullmatch(path.name)]
            to_retire = [path for path in files if _RETIRED_QUERY_CACHE_RE.fullmatch(path.name)]
            to_retire += [path for path in carries if path.name in before]
        earlier_steps = (self.earlier or {}).get('steps') or ()
        prior = (next((s.get('retired_queries', ()) for s in reversed(earlier_steps)
                       if s['step'] == entry['step']), ())
                 if earlier_steps and step_number(earlier_steps[-1]['step']) >= step_number(entry['step']) else ())
        retired = {name for name in prior if not os.path.lexists(self.queries/name)}
        if to_retire or retired:
            entry['retired_queries'] = sorted(retired | {path.name for path in to_retire})
            self.save(durable=self.home_admission is not None)  # durable before unlinking for crash safety
            retired.update(path.name for path in to_retire if _try_unlink(path))
            if retired:
                entry['retired_queries'] = sorted(retired)
            else:
                del entry['retired_queries']
        if clear:
            self._carries = n, {path.name for path in carries} - retired
        heat = self.attempt.parent/'completed-heat'
        if n >= 1 and self._clearable(heat, own or heat) and heat.is_dir():
            keys = {row['key'] for row in receipt.get('mesh_saves', ())}
            for step in self.journal['steps']:
                keys.update(step.get('pending_heat_retire', ()))
            if own is not None:                          # confine received/imported keys to leaf SHA digests
                keys = {key for key in keys if is_sha(key)}
            locked = [key for key in sorted(keys)
                      if not all([_try_unlink(heat/f'{key}{suffix}') for suffix in ('.mesh-r1.z', '.mesh-r1.json')])]
            if locked:
                entry['pending_heat_retire'] = locked
            _rmdir_if_empty(heat)
        self._retire_adopted_aside_scratch(n)

    def _retire_adopted_aside_scratch(self, n):
        """#147: once interval ``n`` is durably adopted, retire bulky disposable scratch from in-save set-aside
        folders named by this run's journal history, keeping guard records (#145), rollback archives (``protected-*``
        and ``mixed.archive/attempt``/``finalise``), small JSON receipts, and unique failure dumps. Anything that
        cannot be read or removed is tried again at the next adoption."""
        if 'resume' not in self.journal:
            return
        try:
            asides = self._asides
        except (OSError, ChainStop):
            return
        clean, live_due = True, not self._live_read

        def drop(path):
            nonlocal clean
            clean = _try_unlink(path) and clean

        def keep_one(dump):
            """Keep the first copy of each failure dump; a live copy comes before a set-aside one."""
            nonlocal clean, live_due
            if live_due:                            # at most once per pass, until every live dump has been read
                live_due, self._live_read = False, self._note_live_dumps()
                clean = clean and self._live_read
            if dump in self._kept_dumps:            # already kept by an earlier pass
                return
            try:
                info = dump.lstat()
            except FileNotFoundError:
                return
            except OSError:                         # held by another program
                clean = False
                return
            if (stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & REPARSE)
                    or not stat.S_ISREG(info.st_mode)):
                return
            try:
                key = info.st_size, sha_file(dump)
            except FileNotFoundError:
                return
            except OSError:                         # held by another program
                clean = False
                return
            if self._dumps.setdefault(key, dump) == dump:
                self._kept_dumps.add(dump)
            else:
                drop(dump)

        todo = range(self._aside_from, n + 1)
        for base, holder in asides:
            try:
                admitted = self._clearable(base, self._save)
                if not admitted:
                    clean = clean and admitted is not None
                    continue
                if self._aside_from == 0:
                    for name in ('completed-heat', 'queries'):
                        clean = _retire_tree(base/name) and clean
                if holder == base or (not _is_reparse(holder) and holder.is_dir()):
                    store, attempt = holder/'store', holder/'attempt'
                    if not _is_reparse(store) and store.is_dir():
                        for m in todo:
                            for suffix in ('', '-wal', '-shm', '-journal'):
                                drop(store/f'interval-{m:04d}.sqlite{suffix}')
                        clean = _rmdir_if_empty(store) and clean
                    if not _is_reparse(attempt) and attempt.is_dir():
                        for m in todo:
                            mode = stage_name(m)
                            for kind in ('run', 'reader'):
                                stage = attempt/folder(kind, mode)
                                if _is_reparse(stage) or not stage.is_dir():
                                    continue
                                for path in sorted(stage.iterdir()):
                                    name = path.name
                                    if name in ('run.guard.json', 'reopen.guard.json'):
                                        continue
                                    if (name == MEASUREMENT_STORE or name.startswith(MEASUREMENT_STORE + '-')
                                            or name == 'dev-stage-timing.jsonl'
                                            or ('.check3-' in name and name.endswith('.jsonl'))):
                                        drop(path)
                                    elif '-failure-' in name:
                                        keep_one(path)
                                clean = _rmdir_if_empty(stage) and clean
                        clean = _rmdir_if_empty(attempt) and clean
                    if holder != base:
                        clean = _rmdir_if_empty(holder) and clean
                clean = _rmdir_if_empty(base) and clean
            except OSError:                         # this folder waits for the next adoption; others continue
                clean = False
        if clean:
            self._aside_from = n + 1

    def _note_live_dumps(self):
        """Note each failure dump in self.attempt as the copy to keep. False when any dump or folder could not be read."""
        errors = []
        for here, _, names in os.walk(self.attempt, onerror=errors.append):
            for name in names:
                if '-failure-' in name:
                    dump = Path(here)/name
                    try:
                        key = dump.lstat().st_size, sha_file(dump)
                    except OSError as error:
                        errors.append(error)
                        continue
                    prev = self._dumps.get(key)
                    if prev != dump:
                        self._kept_dumps.discard(prev)
                        self._dumps[key] = dump
                        self._kept_dumps.add(dump)
        return not errors

    def overlap_stage(self, mode, expected_outputs):
        """o4 (chain_overlap_r4.py:953-1072): the producer and an admitted-ahead reader, each through its entry's own
        --launch wrapper (launch route r1 option B). Overlap launcher r1 s2 steps 1-7; the post-producer and reader
        checks are stage()'s own. r13: the first-launch work first; no profile hash or probe before the launch or the
        gate (K43; review W-2); each step journaled with its command; one checkpoint for the pair."""
        n = stage_index(mode)
        producer_argv = self.producer_argv(mode)
        producer_name = f'{n*4+1}-{mode}-producer'
        self.pause_point(producer_name)
        self.first_launch(producer_name)
        measurements = self.measurement_words(producer_name)
        self.brand_resume()                                                  # B-1
        OG, OR, OC, LP, shas = overlap_modules(self.config)
        settings = self.config['overlap']
        run, reader = tree_paths(self.attempt, 'run', mode), tree_paths(self.attempt, 'reader', mode)
        store_names = [self.store/f'{kind}-interval-{n:04d}.json' for kind in ('runner-record', 'sealed-awaiting-reader')]
        attempt = str(self.attempt.resolve())
        spec = {'schema': OR.SPEC_SCHEMA, 'gate_path': str(OR.gate_path(attempt, mode, n)), 'attempt': attempt,
                'stage': mode, 'interval': n, 'profile_sha256': self.profile_sha,
                'launcher': OG.process_identity(os.getpid()), 'launcher_nonce': secrets.token_hex(32),
                'timeout_seconds': settings['wait_seconds'][mode], 'wait_basis': settings['wait_basis']}
        record = {'step': f'{n*4+1}-{mode}-overlap', 'wait_spec': spec, 'gate_sources': shas,
                  'helpers': {name: value['sha256'] for name, value in settings['helpers'].items()}}
        self.journal['steps'].append(record)
        self.save()
        Path(spec['gate_path']).parent.mkdir(exist_ok=False)
        proved = exit_proved(OG, LP)
        tasks = []

        def start(name, argv, paths, step, added=()):             # D-3: added words beside the command
            task = OC.start(argv+list(added), self.env, paths, await_running=LP._await_running, track=LP._track,
                            confirm_exit=proved, emit=lambda line: None)
            tasks.append(task)
            record[name] = {'argv': argv, **({'added_argv': list(added)} if added else {}), 'tracking': task.tracking, 'running_seconds': round(time.monotonic()-task.started, 3)}
            self.save()
            self.log_event('INFO', 'step_started', stamp=record['start_utc'], step=step,
                           detail={'log': str(paths['log'])})
            return task

        def finished(name, task, paths, outputs, role):
            code, seconds = OC.wait(task, check_sources=lambda: None)
            entry = {'step': name, 'argv': record[role]['argv'], 'start_utc': record['start_utc'], 'exit': code,
                     **{key: record[role][key] for key in ('added_argv',) if key in record[role]},
                     'wall_seconds': round(seconds, 3), 'end_utc': utc(), 'log': str(paths['log']),
                     'outputs': {str(path): sha_file(path) for path in outputs if Path(path).is_file()}}
            self.journal['steps'].append(entry)
            self.save()
            self.log_finished(entry, can_record=role == 'reader' and self.config['record_failed_steps'],
                              log=entry['log'])
            if role == 'reader':                    # r15 (decision 322): place 1, as run() has it
                self.prior(code == 0, name, f'{name} exited {code}')
            else:                                   # a producer of a pair: the pair stops; a resume records it (place 3)
                require(code == 0, f'{name} exited {code}')
            require(len(entry['outputs']) == len(outputs), f'{name} did not write every expected output')
            require(proved(paths, task.tracking), f'{name}: guard exit and cleanup proof absent or failed')
            return entry

        try:
            require(not LP._matching_processes([attempt+os.sep]), 'a process already names this attempt')
            pair = settings['bookings'][mode]['bytes']
            MM, RG = machine_modules(self.config)
            record['ram_wait_seconds'], record['free_ram_at_launch'] = wait_for_ram(
                MM, RG.start_need(pair), self.config['ram_wait_seconds'], self.config['ram_poll_seconds'])
            record['start_gate_bytes'] = RG.start_need(pair)
            record['start_utc'] = utc()
            producer = start('producer', producer_argv, run, producer_name,
                             [*self.earlier_save_words(mode), *measurements,
                              *self.producer_profile_words])
            args, _ = self.booking('reader-'+mode)
            began = time.monotonic()
            try:
                reader_task = start('reader', self.reader_command(mode)+
                                    ['--overlap-spec', OR.encode_spec(spec), '--launch']+args, reader,
                                    f'{n*4+2}-{mode}-reader', self.reader_profile_words)
            except OC.CohortRefused as refused:                              # launch-route r2 s3: no out, no guard
                notes = list(getattr(refused, '__notes__', ()))
                if not any('nothing was started' in note for note in notes):
                    raise
                require(not LP._matching_processes([str(reader['out'])+os.sep]), 'a process names the unstarted reader output')
                booked = self.config['bookings']['reader-'+mode]['bytes']
                with open(reader['log'], 'rb') as stream:                    # the entry's start-gate refusal text
                    stream.seek(max(0, stream.seek(0, 2)-4096))
                    reason = stream.read().decode('utf-8', 'replace')
                record['reader'] = {'status': 'NOT_STARTED', 'error': str(refused), 'notes': notes,
                                    'log': str(reader['log']), 'refusal_reason': reason,   # dec 78: reported, never silent
                                    'seconds': round(time.monotonic()-began, 3),
                                    'start_gate': {'booking_bytes': booked, 'gate_bytes': RG.start_need(booked),
                                                   'free_ram_after_refusal': MM.free_memory()}}
                record['counts_as_overlap'] = False                          # dec 78: never an overlap measurement
                self.journal['overlap_measurement'] = False
                self.save()
                self.log_event('WARNING', 'reader_not_started', step=f'{n*4+2}-{mode}-reader',
                               detail=record['reader'])
                reader_task = None
            produced = finished(f'{n*4+1}-{mode}-producer', producer, run, expected_outputs, 'producer')
            guard = LP._read(run['guard']) or {}
            require(guard.get('status') == 'STOPPED' and guard.get('workload_exit_confirmed') is True,
                    'producer guard receipt is not STOPPED with workload_exit_confirmed')
            receipt, producer_sha = self.producer_checks(mode, produced)
            require(reader_task is None or not self.recorded_step(produced['step']),         # r15 (review W-3)
                    f'{produced["step"]} was recorded while its reader waits: no gate; a resume runs the reader after it')
            pins = dict(zip(('producer_receipt_sha256', 'guard_receipt_sha256', 'runner_sha256', 'sealed_sha256'),
                            (sha_file(path) for path in (run['receipt'], run['guard'], *store_names)), strict=True))
            require(pins['producer_receipt_sha256'] == producer_sha, 'producer receipt changed after its checks')
            if reader_task is None:                                          # launch-route r2 s3.3: sequential reader
                record['reader_route'] = 'SEQUENTIAL_AFTER_NOT_STARTED'
            else:
                require(reader_task.process.poll() is None, 'overlap reader exited before gate publication')
                expected = OR.expected_gate(spec, reader_task.tracking['parent'])
                gate = dict(expected, schema=OG.SCHEMA, **pins)
                OG.atomic_publish(spec['gate_path'], gate)
                record['gate_sha256'] = OG.gate_sha256(gate)
                record['gate_utc'] = utc()
                self.save()
                entry = finished(f'{n*4+2}-{mode}-reader', reader_task, reader,
                                 [reader['receipt'], reader['guard'], reader['control']], 'reader')
                reopen, _ = read_json(reader['receipt'], entry['outputs'][str(reader['receipt'])])
                record.update({name: reopen.get(name) for name in ('admitted_ahead', 'gate_wait_seconds')})
            require(not LP._matching_processes([attempt+os.sep]), 'a process still names this attempt after the pair')
            self.save()
        except BaseException:
            cleanup = []
            for task in reversed(tasks):                                     # reader first, then producer
                try:
                    cleanup.append(OC.cancel_and_confirm(task, timeout_seconds=CANCEL_SECONDS))
                except BaseException as failure:  # noqa: BLE001 - recorded; no process is killed by guess
                    cleanup.append({'output': str(task.paths['out']), 'unconfirmed': repr(failure)})
            record['cleanup'] = cleanup
            self.save()
            raise
        if reader_task is None:                                              # its own start gate, same output path
            self.passed(produced)                                            # an ordinary reader: its producer's own checkpoint
            self.log_event('WARNING', 'reader_sequential_fallback', step=f'{n*4+2}-{mode}-reader')
            return self.reader_steps(mode, receipt, producer_sha)
        return self.reader_steps(mode, receipt, producer_sha, entry=entry, pair=produced)

    def execute(self, run_profile='off', profile_tool=None):
        require(not self.journal_dir.exists(), f'journal directory exists: {self.journal_dir}')
        self.journal_dir.mkdir(parents=True)
        try:
            try:
                if self.source_selection is None:
                    self.source_selection = profile_source_selection(self.config, self.profile)
                logging = selected_diagnostic(self.source_selection, 'run_logging')
                self.run_log = logging.open_run_log(self.journal_dir)
            except Exception:
                pass
            self.log_event('INFO', 'run_started', stamp=self.journal['started_utc'])
            return self.execute_admitted(run_profile, profile_tool)
        except BaseException as error:
            self.log_event('ERROR', 'run_stopped', detail={'reason': f'{type(error).__name__}: {error}'})
            raise
        finally:
            if self.run_log is not None:
                self.run_log.close()

    def execute_admitted(self, run_profile, profile_tool=None):
        release = (self.journal.get('resume') or {}).get('release')
        if release is not None and 'driver_record' in release:              # R-1 (V-3): the driver's own record
            path = self.journal_dir/'release-by-driver.json'
            with path.open('x', encoding='utf-8') as stream:
                json.dump(release.pop('driver_record'), stream, indent=1, sort_keys=True)
            release['record'] = {'path': str(path), 'sha256': sha_file(path)}
        try:
            self.journal['pre_checks'] = install_checks(self.config, 'pre', self.earlier)
            if run_profile != 'off':
                selection = self.source_selection
                if selection is None:
                    selection = profile_source_selection(self.config, self.profile)
                profiler = selected_diagnostic(selection, 'profiling')
                requested = profiler.profile_selection(run_profile)
                tool = ['--profile-tool', str(profiler.profile_tool(requested, profile_tool))] if 'tree' in requested else []
                self.producer_profile_words = [*profiler.profile_words(requested), *tool]
                self.reader_profile_selected = requested.intersection(('stacks', 'tree'))
                self.reader_profile_words = [*profiler.profile_words(self.reader_profile_selected), *tool]
            else:
                require(profile_tool is None, '--profile-tool needs --run-profile tree')
            self.env = child_environment(self.config['environment'])
            for name in THREADS:            # a continued save keeps its own thread counts where this launch sets none
                if type(then := member(self.earlier, 'environment', name)) is str:
                    self.env.setdefault(name, then)
            self.journal['environment'] = {k: v for k, v in sorted(self.env.items())
                                           if k.upper().startswith(AUDITED) or k.upper() in AUDITED_EXACT}
            adopted_parent = self.config.get('adopted_interval_one_sha256')
            if adopted_parent is not None:
                require(diagnostic_profile(self.profile), 'an adopted Interval 1 start needs a diagnostic profile')
                self.journal['adopted_interval_one_sha256'] = adopted_parent
                self.journal['diagnostic_only'] = True
            elif self.earlier is None:
                for path in (self.attempt, self.store, self.queries):
                    require(not path.exists(), f'output exists before the run: {path}')
                self.attempt.mkdir()                                          # empty, just before step 1
            else:
                branded = os.path.lexists(self.home()/BRAND_FILE)             # S-5: the home as the resume found it
                self.resume_key()                                             # leftovers wait for the first launch
                self.reopen_mixed_restart()
                if self.released:
                    self.package_release()                                    # R-1a: after the package change checks
                self.carry_brand(branded)                                     # S-5: before the first step
                if self.config.get('data_only'):
                    self.data_only_import()
                if self.earlier.get('status') in ('PAUSED', 'STEP_LIMIT_REACHED'):
                    self.pause_resume()                                       # B-2: before anything is reused
                if self.continuation is True:
                    self.settle_continuation()
                if self.mixed_restart is not None:
                    self.mixed_restart.park()
            intervals = self.config.get('intervals', 1)
            require(intervals == 1 or self.package_change is None or not self.package_change['reader_files_only'],   # r27 (D-10; D-3 lifts D-7)
                    'intervals >= 2: no change of reader files only (decision 617, D-10): after a change of reader files only, step 11 '
                    'would get --reuse-previous-run, which the package takes at interval 1 only')
            self.save()
            if adopted_parent is not None:
                self.stage('interval2', parent=adopted_parent)
                start_k = 3
            else:
                self.stage('root')
                self.stage('interval')
                start_k = 2
            for k in range(start_k, intervals + 1):
                self.stage(stage_name(k), parent=self.adopted_pin(k - 1))
            if not self.launched and self.mixed_restart is None:
                self.brand_resume()
            self.journal['status'] = 'COMPLETED_RECORDED' if 'recorded' in self.journal else 'PASS'   # K7; decision 285
            self.journal.pop('unfinished_step', None)
        except Paused as pause:                                             # B-2: ended by itself, no release needed
            self.journal.update(status='PAUSED', stop=str(pause))
        except StepLimit as limit:                                          # r20
            step_name = str(limit)
            intervals = self.config.get('intervals', 1)
            parsed = _parse_step(step_name)
            if parsed is not None and parsed[1] <= intervals:
                next_num = parsed[0] + 1
                if next_num <= (intervals + 1) * 4:
                    self.journal['unfinished_step'] = interval_steps((next_num - 1) // 4)[(next_num - 1) % 4]
            self.journal.update(status='STEP_LIMIT_REACHED', step_limit=step_name)
        except ChainStop as stop:
            self.journal.update(status='STOPPED', stop=str(stop))
        except Exception as error:  # noqa: BLE001 - every failure is recorded and stops
            self.journal.update(status='STOPPED', stop=f'{type(error).__name__}: {error}',
                                stop_traceback=traceback.format_exc())
        except BaseException as error:  # noqa: BLE001 - interrupted: journaled; step processes may outlive the chain
            self.journal.update(status='INTERRUPTED',
                                stop=f'{type(error).__name__}: step processes may still run; kill them only by exact PID')
        if os.path.lexists(self.journal_dir/PAUSE_REQUEST):                   # B-2 (N-15): not taken by the end
            try:
                os.replace(self.journal_dir/PAUSE_REQUEST, self.journal_dir/'PAUSE-REQUEST.void.json')
                self.journal['pause_void'] = True
            except OSError as error:
                self.journal['pause_void'] = f'{type(error).__name__}: {error}'
        last = self.journal['steps'][-1] if self.journal['steps'] else {}
        admitted = self.home_admission is None or self.home_admission.shared is not None
        if (admitted and self.config['capture'] and self.journal['status'] == 'STOPPED' and last.get('step') == '5-interval-producer'
                and last.get('exit') not in (None, 0)):                     # CAP: final when judged (K43: C-2 withdrawn)
            captured, self.journal['capture'] = judge_capture(self.attempt/'run-interval'/CAPTURE_FAILURE,
                                                              self.config['issue_record'])
            if captured:
                self.journal['status'] = 'CAPTURED'
        try:                                                    # K43: no closing re-checks (decisions 273, 275)
            storage = {}
            if admitted:
                for root in (self.store, self.attempt):
                    if root.is_dir():
                        files = sorted((p.relative_to(root).as_posix(), p.stat().st_size)
                                       for p in root.rglob('*') if p.is_file())
                        storage[str(root)] = {'files': files, 'bytes': sum(size for _, size in files)}
                self.journal['storage'] = storage
        except OSError as error:
            self.journal['storage_error'] = f'{type(error).__name__}: {error}'
        self.journal['ended_utc'] = utc()
        self._close_events()
        if 'events' in self.journal:
            try:
                materialised = replay_events(self.journal_dir/'CHAIN-JOURNAL.json', self.journal, save=None)
            except (OSError, ValueError, ChainStop) as error:
                self.log_event('WARNING', 'journal_materialise_failed',
                               detail={'error': f'{type(error).__name__}: {error}'})
            else:
                self.journal = materialised
        self.save(durable=not admitted)
        status = self.journal['status']
        code = PAUSED_EXIT if status == 'PAUSED' else 0 if status in ('PASS', 'STEP_LIMIT_REACHED') else 1
        stopped = status in ('STOPPED', 'INTERRUPTED', 'CAPTURED')
        detail = {'status': status, 'chain_exit': code}
        for key in ('stop', 'step_limit'):
            if key in self.journal:
                detail[key] = self.journal[key]
        if last and 'exit' in last:
            detail['last_step_exit'] = last['exit']
        self.log_event('ERROR' if stopped else 'WARNING' if status == 'COMPLETED_RECORDED' else 'INFO',
                       'run_stopped' if stopped else 'run_finished', stamp=self.journal['ended_utc'],
                       step=last.get('step'), detail=detail)
        return code


OVERLAP_FIELDS = {'stages', 'wait_seconds', 'wait_basis', 'bookings', 'helpers'}   # o4 (overlap launcher r1 s2)
OVERLAP_HELPERS = ('overlap_cohort', 'launch_pieces')
CANCEL_SECONDS = 30                                       # overlap launcher r1 s2.7
GUARD_ENDED = ('STOPPED', 'PARENT_EXITED', 'HARD_STOPPED', 'GUARDIAN_FAILED')


def overlap_config(config):
    """o4: closed `overlap` key; the sequential route is untouched when it is absent. r13: not with a capture of the
    interval stage (its step 5 is expected to fail). r15: with record_failed_steps it is allowed (decision 322)."""
    overlap = shape(config['overlap'], OVERLAP_FIELDS, 'overlap')
    stages = overlap['stages']
    require(type(stages) is list and stages and len(set(stages)) == len(stages) and set(stages) <= {'root', 'interval'},
            'overlap stages must be distinct names from root, interval')
    require(not (config['capture'] and 'interval' in stages), 'capture refuses an interval overlap')
    shape(overlap['wait_seconds'], set(stages), 'overlap wait_seconds')
    shape(overlap['bookings'], set(stages), 'overlap bookings')
    for stage in stages:
        seconds = overlap['wait_seconds'][stage]
        require(type(seconds) in (int, float) and math.isfinite(seconds) and seconds > 0,
                f'overlap wait for {stage} must be a positive finite number')
        value = shape(overlap['bookings'][stage], {'bytes', 'basis'}, f'overlap booking {stage}')
        require(type(value['bytes']) is int and value['bytes'] > 0 and type(value['basis']) is str and value['basis'],
                f'overlap booking for {stage} is not a positive integer with a basis')
    require(type(overlap['wait_basis']) is str and overlap['wait_basis'].strip(), 'overlap wait_basis required')
    shape(overlap['helpers'], set(OVERLAP_HELPERS), 'overlap helpers')
    for name in OVERLAP_HELPERS:
        pinned(overlap['helpers'][name], f'overlap helper {name}')


def load_pinned(name, path, pin):
    """Execute exactly the hashed bytes as module `name` (the helpers import the gate by this plain name)."""
    raw = Path(path).read_bytes()
    require(hashlib.sha256(raw).hexdigest() == pin, f'{name} differs from its pin')
    module = types.ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module
    exec(compile(raw, str(path), 'exec'), module.__dict__)
    return module


def load_module(name, path):
    """Execute the file's bytes as module `name` without importing its package."""
    path = Path(path)
    module = types.ModuleType(name)
    module.__file__ = str(path)
    sys.modules[name] = module
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    return module


def shared_modules(native, names):
    """Import the shared package from the installed native root (a checkout: its shared/src), without tectonics."""
    native = Path(native)
    shared = native.parent.parent/'shared'/'src' if (native.name, native.parent.name) == ('src', 'tectonics') else native
    before = list(sys.path)
    sys.path.insert(0, str(shared))
    try:
        return tuple(importlib.import_module(name) for name in names)
    finally:
        sys.path[:] = before


ADMISSION_MODULES = ('atlas_shared/machine/resources_monitor.py', 'atlas_shared/machine/resources_gate.py')


def extension_admission(root, top_level, members, package_changed):
    """'matched' where the resource admission modules (monitor and gate) are known to be the earlier run's: the hashed
    package holds them and is the tree that run hashed. A checkout takes them from its sibling shared/src, which no
    journal records: 'not_compared'. An upgrade records which; neither stops it."""
    return ('matched' if not package_changed and 'atlas_shared' in top_level
            and all(name in members for name in ADMISSION_MODULES)
            and (Path(root).name, Path(root).parent.name) != ('src', 'tectonics') else 'not_compared')
WRITTEN = ('save_roots', 'written_with', 'written_before', 'written_at', 'check3_written_at')      # #126: where a record was written; never rebased


def save_move(config, profile, earlier=None):
    """#126: (save_points, the root the profile was written at, the root the save is at now) when the save was shared
    or moved (config save_root), or when the earlier journal was written elsewhere and the save is back where its
    profile was written; else None."""
    SP = None
    if 'save_root' not in config:
        if type(earlier) is not dict or not earlier.get('save_roots'):
            return None
        SP, = shared_modules(config['package']['root'], ('atlas_shared.execution.save_points',))
        if same_path(earlier['save_roots'][-1], SP.save_root(profile)):
            return None
    SP = SP or shared_modules(config['package']['root'], ('atlas_shared.execution.save_points',))[0]
    written = SP.save_root(profile)
    return (SP, written, os.path.abspath(config['save_root']) if 'save_root' in config else written,
            config['package']['root'],          # a workspace outside the save is this package's checkout
            {})                                 # Chain.note_workspaces: root written at -> what was named there


def written_root(move, record):
    """#126: the root a journal (its last save_roots entry) or a step (written_at) was written at; one written before
    any move was written where the profile was."""
    if move is None:
        return None
    roots = record.get('save_roots') if type(record) is dict else None
    if type(record) is dict and type(record.get('written_at')) is str:
        return record['written_at']
    return roots[-1] if type(roots) is list and roots and type(roots[-1]) is str else move[1]


def moved(move, value, origin=None, *, profile=False):
    """#126: ``value``, written at ``origin`` (default: where the profile was written), with its paths taken where the
    save, and a workspace or interpreter outside it, now are (lexical, in memory)."""
    if move is None:
        return value
    origin = move[1] if origin is None else origin
    if profile:
        return move[0].relocate_profile(value, origin, move[2], move[3])
    mapping = move[0].relocation(origin, move[2])
    then = [named for root, named in move[4].items() if root is not None and type(named) is dict and same_path(root, origin)]
    then += move[4].get(None) or []               # and the names this root held before (note_workspaces)
    for name, here in (move[4].get(move[2]) or {}).items():     # a workspace or interpreter outside the save
        for there in (named.get(name) for named in then):
            if type(there) is str and type(here) is str:       # the longest written prefix wins (relocate)
                mapping[os.path.normpath(there)] = here
    return move[0].relocate(value, mapping, None, WRITTEN)


def selected_diagnostic(source_selection, name):
    _, native = source_selection
    module, = shared_modules(native, ('atlas_shared.execution.' + name,))
    return module


def overlap_modules(config):
    """Load gate and wait-spec code from the arm's selected members, with its pinned helpers."""
    package = config['package']
    native = Path(package['root'])
    checked = _package_tree.get(package['root'])
    if checked is None:
        binding = config['profile']
        profile, _ = read_json(binding['path'], binding['sha256'])
        _, native = profile_source_selection(config, profile)
        digest, _, _, members = tree_digest(native)
        _package_tree[package['root']] = (digest, members)        # hashed once per run, as package_checks does
    else:
        members = checked[1]
    private = native/'atlas_tectonics'/'_private'/'integration'/'geometry'
    shas = {name: members.get(relative(private/(name+'.py'), native))   # tree_digest keys are native-relative
            for name in ('reader_overlap_gate', 'overlap_reader')}
    require(all(is_sha(pin) for pin in shas.values()), 'overlap gate and reader must be selected sources')
    shared_modules(native, ('atlas_shared.errors',))
    OG = load_pinned('reader_overlap_gate', private/'reader_overlap_gate.py', shas['reader_overlap_gate'])
    geometry = 'atlas_tectonics._private.integration.geometry'
    stubs = {name: types.ModuleType(name) for name in
             ('atlas_tectonics', 'atlas_tectonics._private', 'atlas_tectonics._private.integration', geometry)}
    require(not set(stubs) & set(sys.modules), 'the chain driver must not have imported atlas_tectonics')
    stubs[geometry].reader_overlap_gate = OG   # overlap_reader's only Atlas import
    sys.modules.update(stubs)
    try:
        OR = load_pinned('overlap_reader', private/'overlap_reader.py', shas['overlap_reader'])
    finally:
        for name in stubs:
            del sys.modules[name]
    helpers = config['overlap']['helpers']
    OC = load_pinned('overlap_cohort', helpers['overlap_cohort']['path'], helpers['overlap_cohort']['sha256'])
    LP = load_pinned('launch_pieces', helpers['launch_pieces']['path'], helpers['launch_pieces']['sha256'])
    return OG, OR, OC, LP, shas


def tree_paths(attempt, kind, mode):
    """Launch route r1 s2.2: the entry's --launch wrapper creates `out`; it runs from the sibling `launch` folder."""
    out, stem = attempt/f'{kind}-{mode}', ('run' if kind == 'run' else 'reopen')
    launch = attempt/f'launch-{kind}-{mode}'
    return {'launch': launch, 'log': launch/'wrapper.log', 'out': out, 'receipt': out/f'{stem}.json',
            'guard': out/f'{stem}.guard.json', 'control': out/f'{stem}.guard-control.json',
            'abort': out/f'{stem}.guard-abort.json', 'cancel': out/f'{stem}.cancel',
            'tracking': attempt/f'{kind}-{mode}.tracking.json'}


def exit_proved(OG, LP):
    """Plan11 cancellation_proved (launch_fresh_interval.py:644-655): exact exits plus the guardian's cleanup proof."""
    def proved(p, tracking):
        guard = OG._retry_sharing(lambda: LP._read(p['guard']), 'guard read') or {}
        control = OG._retry_sharing(lambda: LP._read(p['control']), 'control read') or {}
        return (guard.get('schema') == LP.GUARD_SCHEMA and guard.get('status') in GUARD_ENDED and
                guard.get('workload_exit_confirmed') is True and guard.get('cleanup') == LP.CLEAN and
                'cleanup_error' not in guard and guard.get('parent') == tracking.get('parent') and
                guard.get('guardian', {}).get('pid') == tracking.get('guardian', {}).get('pid') and
                guard.get('nonce') == control.get('nonce') and control.get('parent') == guard.get('parent') and
                not any(OG.process_alive(identity) for identity in guard.get('launch_cohort', [])) and
                not LP._matching_processes([str(p['out'])+os.sep]))
    return proved


def shape(value, fields, name):
    require(type(value) is dict and set(value) == fields, f'{name} must hold exactly {sorted(fields)}')
    return value


def pinned(value, name):
    shape(value, {'path', 'sha256'}, name)
    require(type(value['path']) is str and is_sha(value['sha256']), f'{name} needs a path and a sha256')


def load_config(path, pin):
    """Closed configuration: every member and nested member named, typed and pinned before any step runs."""
    config, digest = read_json(path, pin)
    shape(config, FIELDS | ({'overlap', 'keep_query_leftovers', 'stop_after', 'intervals', 'open_proofs',
                             'takes_resumed_measurements', 'adopted_interval_one_sha256', 'save_root', 'cores_sample_seconds', 'commit_interval',
                            'pth_substitution', 'diagnostic_captures', 'full_core', 'data_only'} & set(config)),
          'the configuration')                                       # o4, MSS, r20, r21: optional
    require(type(config.get('commit_interval', False)) is bool, 'commit_interval must be boolean')
    require(config['schema'] == CONFIG_SCHEMA, f'configuration schema is not {CONFIG_SCHEMA}')
    require(type(config.get('save_root', '')) is str and ('save_root' not in config or Path(config['save_root']).is_absolute()),
            'save_root must be an absolute path')
    if 'pth_substitution' in config:        # #126 (A): only on a moved save's resume, and of the configured .pth
        change, pth = shape(config['pth_substitution'], {'path', 'from_sha256', 'to_sha256'}, 'pth_substitution'), config['pth']
        require('save_root' in config and config['resume_from'] is not None and type(pth) is dict and
                change['path'] == pth.get('path') and change['to_sha256'] == pth.get('sha256') and
                is_sha(change['from_sha256']) and change['from_sha256'] != change['to_sha256'],
                'pth_substitution must name the configured .pth of a moved save being resumed')
    require(type(config['python']) is str and type(config['journal_directory']) is str,
            'python and journal_directory must be paths')
    for name in ('interpreter', 'package'):
        allowed = {'root', 'tree_sha256'} | ({'listing_sha256'} if name == 'interpreter' else {'top_level'})
        required = {'root'} | ({'top_level'} if name == 'package' else set())
        part = config[name]
        require(type(part) is dict and required <= set(part) <= allowed,
                f'{name} must hold {sorted(required)} (and optionally {sorted(allowed - required)})')
        require(type(part['root']) is str and
                ('tree_sha256' not in part or is_sha(part['tree_sha256'])) and
                ('listing_sha256' not in part or is_sha(part['listing_sha256'])),
                f'{name} needs a root (and valid tree/listing sha256 if named)')
    top = config['package']['top_level']
    require(type(top) is list and top and len(set(top)) == len(top) and
            all(type(n) is str and n and '/' not in n and '\\' not in n and not folded(n, ('.dist-info',)) for n in top),
            'package top_level must list distinct plain payload names (.dist-info metadata is checked separately)')
    if config['pth'] is not None:
        pinned(config['pth'], 'pth')
    # data_only (chain_restart: a save named by its journal alone, continued on the recipient's Atlas and Python):
    # nothing the save carries or names is run, so it has no delivery materialiser and no layout tool
    data_only = config.get('data_only', False)
    require(data_only is False and 'data_only' not in config or data_only is True and config['resume_from'] is not None
            and not config['capture'] and config['continuation'] is not True
            and config['delivery'] is None and config['layout_check'] is None and 'pth_substitution' not in config,
            'data_only is true, on a resume without capture, delivery, layout_check or pth_substitution')
    if not data_only:
        delivery = shape(config['delivery'], {'materialiser', 'inventory_root', 'sha256'}, 'delivery')
        pinned(delivery['materialiser'], 'delivery materialiser')
        require(type(delivery['inventory_root']) is str and is_sha(delivery['sha256']),
                'delivery needs an inventory root and a sha256')
    entries, routes = config['entries'], shape(config['routes'], {'producer', 'reader'}, 'routes')
    require(type(entries) is dict and entries, 'entries must be a non-empty map')
    for name, entry in entries.items():
        pinned(entry, f'entry {name}')
    for name, route in routes.items():
        shape(route, {'entry', 'words'}, f'route {name}')
        words = route['words']
        require(route['entry'] in entries and type(words) is list and
                all(type(word) is str and word and not word.startswith('-') for word in words),
                f'route {name} needs a known entry and plain subcommand words')
    require(set(entries) == {route['entry'] for route in routes.values()}, 'every entry must serve a route')
    check = config['layout_check']
    if check is not None:
        shape(check, {'python', 'script', 'args'}, 'layout_check')
        pinned(check['script'], 'layout_check script')
        require(type(check['python']) is str and type(check['args']) is list and
                all(type(a) is str for a in check['args']) and '--out' not in check['args'],
                'layout_check needs a python and string args (the chain adds --out)')
    environment = config['environment']
    require(type(environment) is dict and all(type(v) is str for v in environment.values()),
            'environment must map switch names to strings')
    require(environment.get(STRICT) == '1', f'environment must declare {STRICT}=1: IV1 needs strict heat workers')
    pool = shape(config['heat_pool'], {'member', 'sha256'}, 'heat_pool')
    member = pool['member']
    require(type(member) is str and member and '\\' not in member and not member.startswith('/') and ':' not in member
            and '..' not in member.split('/') and is_sha(pool['sha256']),
            'heat_pool needs a package-relative member path and a sha256')
    pinned(config['profile'], 'profile')
    intervals = validate_intervals(config.get('intervals', 1))
    multi = intervals >= 2
    require(not multi or not (config['capture'] or config['continuation'] is True or 'stop_after' in config or
                              'overlap' in config), 'intervals >= 2 refuses capture, legacy continuation=true, stop_after and overlap')
    if 'adopted_interval_one_sha256' in config:
        require(multi and is_sha(config['adopted_interval_one_sha256']) and config['resume_from'] is None
                and not config.get('open_proofs', False) and not config['record_failed_steps'],
                'an adopted Interval 1 start needs its pin and a diagnostic Interval 2+ run')
    require(type(config.get('open_proofs', False)) is bool, 'open_proofs must be true or false')   # r21
    require(type(config.get('full_core', False)) is bool, 'full_core must be true or false')
    require(not config.get('open_proofs', False) or not (config['capture'] or config['resume_from'] is not None),
            'open_proofs refuses resume_from and capture: a proof run reuses nothing')
    stages = booking_stages(intervals)
    bookings = shape(config['bookings'], set(stages), 'bookings')
    for stage in stages:
        value = shape(bookings[stage], {'bytes', 'basis'}, f'booking {stage}')
        require(type(value['bytes']) is int and value['bytes'] > 0 and type(value['basis']) is str and
                value['basis'] and not value['basis'].startswith('-'),
                f'booking for {stage} is not a positive integer with a basis')
    # r38: decision 1044's standard count, compared with nothing; the launch's
    # own width is in the pool record (check_pool).
    require(type(config['heat_workers']) is int and config['heat_workers'] >= 2, 'heat_workers must be an integer >= 2')
    for name in ('ram_wait_seconds', 'ram_poll_seconds'):
        require(type(config[name]) in (int, float) and 0 < config[name] <= sys.float_info.max,
                f'{name} must be a positive finite number')
    if config['resume_from'] is not None:
        pinned(config['resume_from'], 'resume_from')
        require(Path(config['resume_from']['path']).is_absolute(), 'resume_from needs an absolute journal path')
    validate_continuation(config['continuation'], intervals)
    require(not config['continuation'] or config['resume_from'] is not None, 'continuation needs resume_from')
    require(type(config['capture']) is bool, 'capture must be true or false')
    require(not (config['capture'] and config['continuation']), 'capture refuses a continuation')
    require(type(config['record_failed_steps']) is bool, 'record_failed_steps must be true or false')   # decision 285
    require(not (config['capture'] and config['record_failed_steps']), 'capture refuses record_failed_steps')   # R-5
    require(type(config.get('keep_query_leftovers', True)) is bool, 'keep_query_leftovers must be true or false')  # MSS
    require(type(config.get('takes_resumed_measurements', False)) is bool,                                       # F-9
            'takes_resumed_measurements must be true or false')
    require(type(config.get('diagnostic_captures', False)) is bool,
            'diagnostic_captures must be true or false')
    if 'stop_after' in config:                                       # r20
        require(config['stop_after'] == '1-root-producer', "stop_after must be '1-root-producer'")
        require(config['resume_from'] is None and not config['capture'] and 'overlap' not in config,
                'stop_after needs a fresh sequential run: no resume_from, capture or overlap')
    if config['resume_release'] is not None:                              # K9
        pinned(config['resume_release'], 'resume_release')
        require(config['resume_from'] is not None and not config['continuation'],
                'resume_release needs resume_from and no continuation')
    issue = shape(config['issue_record'], {'path', 'sha256', 'grid_path'}, 'issue_record')
    require(type(issue['path']) is str and is_sha(issue['sha256']) and type(issue['grid_path']) is str and
            Path(issue['path']).is_absolute() and Path(issue['grid_path']).is_absolute(),
            'issue_record needs an absolute record path, its sha256 and the absolute grid path run B reads')
    check3_config(config)
    if 'overlap' in config:                                          # o4
        overlap_config(config)
    return config, digest


def load_home_owner(config):
    profile, _ = read_json(config['profile']['path'], config['profile']['sha256'])
    selection = profile_source_selection(config, moved(save_move(config, profile), profile, profile=True))   # profile stays as written
    _, native = selection
    shared_modules(native, ('atlas_shared.errors',))
    path = check3_ordinary_file(native/'atlas_tectonics/_private/integration/interval_admission.py')
    module = load_module('_r39_interval_admission', path)
    return module, profile, selection


def _ordinary_temp(path):
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return path
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and not getattr(info, 'st_file_attributes', 0) & REPARSE,
            f'temporary output is not an ordinary file: {path}')
    return path


def save_journal(path, journal, replace):
    temporary = path.with_suffix('.tmp')
    dirty = True
    raw = None
    for attempt in range(SAVE_TRIES):
        try:
            if dirty:
                raw = json.dumps(journal, indent=1, sort_keys=True).replace('\n', os.linesep).encode('utf-8')
                with _ordinary_temp(temporary).open('wb') as stream:
                    stream.write(raw)
                    stream.flush()
                    os.fsync(stream.fileno())
                dirty = False
            replace(temporary, path)
            return raw
        except PermissionError:
            if attempt == SAVE_TRIES-1:
                raise
            if attempt == 0:
                journal['save_retries'] = journal.get('save_retries', 0)+1
                dirty = True
            time.sleep(SAVE_WAIT_SECONDS)


def intent_digest(intent):
    return hashlib.sha256(json.dumps(intent, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


_RETIRED_QUERY_CACHE_RE = re.compile(
    r'^[0-9a-f]{64}\.(?:(?:\d{4,}\.(?:queries|psup|trace|walls)|interfaces)\.(?:log|cache)|[a-z0-9_-]+\.b2frame)$'
)
_RETIRED_END_CARRY_RE = re.compile(r'^[0-9a-f]{64}\.\d{4,}\.end-carry\.(?:log|cache)$')


def journal_history(doc, save, sp, written_at=None, *, verify=False, admitted=None, on_admit=None):
    """#145, #147: ``doc`` and each in-save ancestor journal along ``resume.from``, rebased to ``save``."""
    while type(doc) is dict:
        yield doc
        ref = member(doc, 'resume', 'from')
        if (type(ref) is not dict or type(ref.get('path')) is not str or not is_sha(ref.get('sha256'))
                or not inside(ref['path'], save)):
            return
        hit = admitted(ref, save, sp, written_at, verify) if admitted is not None else None
        if hit is not None:
            doc = hit
            continue
        try:
            if verify:
                head, _ = read_journal_head(ref['path'], ref['sha256'], save=save, exists=True)
                path = ref['path']
            else:
                path = ordinary_file(ref['path'], save)
                head = load_json(path)
        except FileNotFoundError:
            return
        raw_doc = replay_events(path, head, save=save, verify=verify)
        del head
        if admitted is not None or on_admit is not None:
            raw_hist = _project_history_resume(raw_doc.get('resume'))
            history_resume = (sp.relocate(raw_hist, written_root((sp, written_at or save), raw_doc), save)
                              if raw_hist is not None else None)
            if on_admit is not None:
                on_admit(ref, save, sp, written_at, verify, raw_doc)
            doc = {'resume': history_resume}
            del raw_hist, history_resume
        else:
            doc = sp.relocate(raw_doc, written_root((sp, written_at or save), raw_doc), save)
        del raw_doc


def _is_reparse(path):
    """True for a symlink, junction or mount point; False for anything else, or nothing. Unreadable paths raise OSError."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return False
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, 'st_file_attributes', 0) & REPARSE)


def _safe_in_save(path, save):
    """True when ``path`` lies lexically inside ``save`` with no symlink, junction, or reparse component."""
    if not inside(path, save):
        return False
    cur, root = Path(os.path.abspath(path)), Path(os.path.abspath(save))
    while True:
        if _is_reparse(cur):
            return False
        if same_path(cur, root) or cur.parent == cur:
            return same_path(cur, root)
        cur = cur.parent


def _rmdir_if_empty(path):
    """Remove a folder when empty. False when another error prevents removal."""
    try:
        os.rmdir(path)
    except FileNotFoundError:
        return True
    except OSError as error:
        return error.errno in (errno.ENOTEMPTY, errno.EEXIST)
    return True


def _retire_tree(root):
    """Delete an admitted set-aside folder's files, then its empty folders, never entering a link. False when retry is needed."""
    if _is_reparse(root):
        return True
    clean, folders = True, []

    def unread(error):
        nonlocal clean
        clean = clean and isinstance(error, FileNotFoundError)          # absent folder: nothing to delete

    for here, inner, names in os.walk(root, onerror=unread):
        inner[:] = [name for name in inner if not _is_reparse(os.path.join(here, name))]
        folders.append(here)
        for name in names:
            clean = _try_unlink(Path(here)/name) and clean
    for here in reversed(folders):
        clean = _rmdir_if_empty(here) and clean
    return clean


def _try_unlink(path, *, tries=3, delay=0.02):
    for attempt in range(tries):
        try:
            path.unlink(missing_ok=True)
            return True
        except PermissionError:
            if attempt == tries - 1:
                return False
            time.sleep(delay)
        except OSError:
            return False
    return False


def _retired_queries_after(doc, after_step_num=0):
    """Query cache names retired by an adoption strictly after ``after_step_num``."""
    out = set()
    for step in doc['steps']:
        if (step['step'].endswith('-adopt') and step_number(step['step']) > after_step_num
                and (step.get('status') in ADOPTED_STATUSES or step.get('execution') == 'commit-interval')):
            out.update(step.get('retired_queries', ()))
    resume = doc.get('resume') or {}
    rerun = resume.get('rerun_from')
    if rerun is None or after_step_num < step_number(rerun):
        out.update(resume.get('retired_queries', ()))
    return out


def read_checkpoint(ref, seen=None, save=None):
    """The full list a checkpoint stands for. ``seen`` carries the last list read to the next call, which changes it in place.
    ``save``: the folder of a save that came from elsewhere (Chain.imported_save). The first file read must be one of its own, each other beside it."""
    seen = {} if seen is None else seen
    path, digest, later, folder = Path(ref['path']), ref['sha256'], [], save
    while digest not in seen:
        if save is not None:
            path = ordinary_file(path, folder)
        record = load_json(path)
        if 'since' not in record:
            seen[digest] = record
        else:
            later.append((digest, record))
            path, digest = path.parent/Path(record['since']['name']).name, record['since']['sha256']     # only ever beside this one
            folder = path.parent
    trees = seen[digest]
    for digest, record in reversed(later):
        for label, files in record['changed'].items():
            if files is None or trees[label] is None:
                trees[label] = files
            else:
                trees[label].update(files)
        for label, names in record['gone'].items():
            for name in names:
                del trees[label][name]
    seen.clear()
    seen[digest] = trees
    return trees


def checkpoint_change(before, now):
    """What a checkpoint lists when an earlier one lists the rest. A tree that appears is given whole, one that disappears as null."""
    changed, gone = {}, {}
    for label, files in now.items():
        old = before[label]
        if files is None or old is None:
            if files != old:
                changed[label] = files
            continue
        if new := {name: size for name, size in files.items() if old.get(name) != size}:
            changed[label] = new
        if left := sorted(old.keys()-files.keys()):
            gone[label] = left
    return {'changed': changed, 'gone': gone}


def live_checkpoint(roots, path, *, replace=None, write_cost=None, since=None):
    """``since``: the last checkpoint written to the same folder, empty before the first. Only changes from it are listed."""
    if replace is not None and os.path.lexists(path):
        raw = check3_ordinary_file(path).read_bytes()
        members = json.loads(raw)
        trees = {label: None if files is None else {'files': len(files), 'bytes': sum(files.values())}
                 for label, files in members.items()}
        return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest(), 'trees': trees}
    trees, members = {}, {}
    for label, root in roots.items():
        trees[label] = members[label] = None
        if os.path.lexists(root):
            count, size, members[label] = tree_inventory(root, hashed=False)
            trees[label] = {'files': count, 'bytes': size}
    record = (dict(checkpoint_change(since['trees'], members), since={'name': since['name'], 'sha256': since['sha256']})
              if since else members)
    raw = json.dumps(record, sort_keys=True, separators=(',', ':')).encode('utf-8')
    digest = hashlib.sha256(raw).hexdigest()
    step_cost = None
    began = time.perf_counter()
    target = path if replace is None else _ordinary_temp(path.with_suffix('.tmp'))
    with target.open('xb' if replace is None else 'wb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())           # every later checkpoint in the journal needs this one
    if replace is not None:
        replace(target, path)
    if write_cost is not None:
        write_cost.add(len(raw), began)
        step_cost = write_cost.record()
    if since is not None:
        since.update(name=path.name, sha256=digest, trees=members)
    result = {'path': str(path), 'sha256': digest, 'trees': trees}
    if step_cost is not None:
        result['write_cost'] = step_cost
    return result


def protected_trees(profile):
    return {key: str(Path(path).resolve()) for key, path in {
        'attempt': profile['output_directory'], 'store': profile['store_directory'],
        'queries': Path(profile['workspace'])/profile['completed_query_directory'],
    }.items()}


def changed_admission_steps(change, *, require_reviewed=True):
    dependencies = dict(zip(ADMISSION_MODULES, ({'producer', 'reader', 'adopt'}, {'producer', 'reader'}), strict=True))
    paths = {row['path'] for row in change['files']}
    affected = set().union(*(dependencies[path] for path in paths & dependencies.keys()))
    if not affected:
        return affected
    require((not require_reviewed or change['reviewed']) and not change['reader_files_only'],
            'a shared resource admission edit requires a reviewed change covering its actual callers')
    unclassified = sorted(path for path in paths - dependencies.keys()
                          if re.fullmatch(r'[^/]+\.dist-info/RECORD', path) is None)
    require(not unclassified, f'no retained-step dependency proof for combined admission edit: {unclassified}')
    return affected


class MixedRestart:
    """Keep original outputs aside until a step's new predecessor pins are known."""
    def __init__(self, chain, aside, groups, intervals, origin, original, *, resuming=False, trailing=None, identities=None):
        # F-5, as settle(): a mixed restart, planned now or recovered from its journal, keeps the completed-heat
        # folder only under the package change's reviewed binding.
        # (reopened under an upgrade record, a step of the new build may have left one: park() sets it aside)
        require(not resuming or not os.path.lexists(chain.attempt.parent/'completed-heat')
                or chain.package_change['keeps_heat_faces'] or chain.upgrading(),
                'existing completed-heat folder lacks the reviewed retention binding')
        self.chain, self.aside, self.groups, self.intervals = chain, aside, groups, intervals
        self.origin, self.original_doc = origin, original
        self.original = {step['step']: step for step in original['steps']}
        self.resuming = resuming
        self._dispositions = {row['interval']: row for row in intervals}
        self._recovered_commits = None
        self.trailing = trailing
        if chain.home_admission is not None and chain.home_admission.owner is not None:
            identities_pair = recorded_identities(original) if identities is None else identities
            chain.home_admission.owner.seed_producing_identities(origin, identities_pair)

    @staticmethod
    def trailing_names(complete_intervals, total_intervals):
        attempt_prefixes = set()
        for m in range(complete_intervals, total_intervals):
            trailing_mode = stage_name(m)
            for kind in ('run', 'reader'):
                fld = folder(kind, trailing_mode)
                attempt_prefixes.update((fld, f'launch-{fld}', f'{fld}.tracking.json'))
        store_names = {
            f'{stem}-interval-{m:04d}.json'
            for m in range(complete_intervals, total_intervals)
            for stem in ('runner-record', 'sealed-awaiting-reader', 'reader-verdict')
        } | {f'interval-{m:04d}.sqlite' for m in range(complete_intervals, total_intervals)}
        return attempt_prefixes, store_names

    @classmethod
    def plan(cls, chain, first):
        old = chain.earlier['steps']
        number = step_number(first)
        complete_intervals = complete_adopted_intervals(old)
        target_interval = step_interval(first)
        if complete_intervals == 0 or target_interval >= complete_intervals:
            return None
        accepted = old[:complete_intervals*4]
        require(diagnostic_profile(chain.profile) and not chain.config['capture'] and not chain.continuation
                and not chain.config.get('open_proofs', False) and not chain.overlap_stages and
                all(not ({'covers', 'pair'} & step['checkpoint'].keys()) for step in accepted),
                'mixed restart requires original sequential diagnostic checkpoint groups and a quiescent home')
        identities, unknown = recorded_identities(chain.earlier)
        require(not unknown and not any(process_alive(identity) for identity in identities),
                'earlier driver or child still owns the passed output groups')
        save = chain.imported_save()
        read = functools.partial(read_checkpoint, seen={}, save=save)
        last_cp = read(accepted[-1]['checkpoint'])
        actual = tree_inventory(chain.store, hashed=False)[2]
        adoption_settled(last_cp['store'], actual)
        aside = free_aside(chain.attempt.parent)
        groups, intervals = {}, []
        active_attempt = tree_inventory(chain.attempt, hashed=False)[2]
        previous_attempt = last_cp['attempt']
        total_intervals = max(chain.config.get('intervals', 1) + 1, len(old) // 4 + 1)
        trailing_attempt_prefixes, allowed_trailing_store = cls.trailing_names(complete_intervals, total_intervals)
        trailing_attempt_units = sorted({
            top for rel in active_attempt.keys() - previous_attempt.keys()
            if (top := rel.split('/', 1)[0]) in trailing_attempt_prefixes
        })
        preceding = None
        for interval in range(complete_intervals):
            mode = stage_name(interval)
            steps = accepted[interval*4:interval*4+4]
            pins = cls.record_pins(chain.store, interval, steps)
            adopted = chain.store/f'adopted-interval-{interval:04d}.json'
            adopted_path = ordinary_file(adopted, save) if save is not None else check3_ordinary_file(adopted)
            adoption = load_json(adopted_path)
            expected_segment = f'interval-{interval:04d}.sqlite'
            segment = adoption['entry']['filename']
            require(segment == expected_segment,
                    'protected interval has an invalid sealed file reference')
            if interval >= target_interval:
                archive = aside/f'protected-{interval:04d}'
                disposition = {'interval': interval, 'archive': str(archive), 'records': pins,
                               'before': adoption['catalog_digest'],
                               'after': None if preceding is None else preceding[0],
                               'parent_adopted_sha256': None if preceding is None else preceding[1],
                               'filename': expected_segment, 'interval_sha256': adoption['entry']['file_sha256']}
                intervals.append(disposition)
                for step in steps:
                    name = step['step']
                    if step_number(name) >= number:
                        groups[name] = cls.attempt_moves(chain.attempt, aside/'attempt', mode, step, read)
            preceding = adoption['catalog_digest'], pins[adopted.name]
        extra_store = sorted(name for name in actual if name in allowed_trailing_store)
        require(number % 4 == 1, 'the first affected protected group must start at its interval producer')
        trailing = {'attempt': trailing_attempt_units, 'store': extra_store}
        return cls(chain, aside, groups, intervals, chain.journal['resume']['from'], chain.earlier,
                   trailing=trailing, identities=(identities, unknown))

    @staticmethod
    def record_pins(store, interval, steps):
        suffix = f'-interval-{interval:04d}.json'
        names = (('runner-record', 'sealed-awaiting-reader'), (), ('reader-verdict',), ('adopted',))
        return {stem+suffix: step['outputs'][str(store/(stem+suffix))]
                for step, owned in zip(steps, names, strict=True) for stem in owned}

    @staticmethod
    def attempt_moves(attempt, archive, mode, step, read):
        phase = step['step'].rsplit('-', 1)[-1]
        reader = folder('reader', mode)
        if phase in ('producer', 'reader'):
            key = folder('run', mode) if phase == 'producer' else reader
            names = (key, f'launch-{key}', f'{key}.tracking.json')
        elif phase == 'finalise':
            names = (reader+'/reopen-final.json',)
        else:
            names = ()
        checkpoint = read(step['checkpoint'])['attempt']
        result = []
        for relative_name in names:
            if any(name == relative_name or name.startswith(relative_name+'/') for name in checkpoint):
                saved = (archive.parent/'finalise' if phase == 'finalise' else archive)/relative_name
                result.append({'live': str(attempt/relative_name), 'saved': str(saved)})
        return result

    def deferred(self, name):
        return name in self.groups and (not self.resuming or not passed_in(self.chain.reusable.get(name)))

    def predecessor_matches(self, name):
        interval = step_interval(name)
        return interval == 0 or self.chain.adopted_pin(interval - 1) == self._dispositions[interval]['parent_adopted_sha256']

    def transition(self, action, *, disposition=None, moves=(), step=None):
        c = self.chain
        journal = (c.journal_dir/'CHAIN-JOURNAL.json').resolve(strict=True)
        c.save()
        intent = {'action': action, 'store': str(c.home_admission.store), 'journal': str(journal),
                  'earlier': self.origin,
                  'config': {'path': str(Path(c.config_path).resolve()), 'sha256': c.config_sha},
                  'disposition': disposition, 'moves': list(moves), 'archive': str(self.aside), 'step': step}
        c.checkpoint = c.home_admission.transition(c, intent)

    def park(self):
        c = self.chain
        record = c.journal['resume'].setdefault('mixed', {'archive': str(self.aside), 'origin': self.origin,
                    'groups': self.groups, 'intervals': self.intervals, 'committed': []})
        if self.trailing is not None and 'trailing' not in record:
            record['trailing'] = self.trailing
        if c.package_change['keeps_heat_faces'] and os.path.lexists(c.attempt.parent/'completed-heat'):
            record['completed_heat'] = ('retained under the reviewed keeps_heat_faces binding; each saved face is '
                                        'checked against its own inputs when read')
        parked = {row['interval'] for row in record['committed'] if row['action'] == 'park'}
        for disposition in reversed(self.intervals):
            n = disposition['interval']
            if n in parked:
                continue
            stages = [name for name in interval_steps(n) if name in self.groups]
            moves = [move for name in reversed(stages) for move in self.groups[name]]
            self.transition('park', disposition=disposition, moves=moves)
        archived = {}
        again = []

        def place(*parts):
            """Where a leftover goes: this restart's archive, or, when a reopened restart finds that place taken by
            what an earlier parking set aside, one fresh folder beside it (the first stays as it is)."""
            dst = self.aside.joinpath(*parts)
            if not os.path.lexists(dst):
                return dst
            if not again:
                again.append(free_aside(c.attempt.parent))
                record.setdefault('reopen_asides', []).append(str(again[0]))
            return again[0].joinpath(*parts)

        save_points = None
        def ensure_ordinary_parent(dst):
            nonlocal save_points
            if save_points is None:
                save_points = c.save_points_module()
            save_points.ordinary_path(dst.parent)
            return save_points

        def move_aside(src, dst):
            sp = ensure_ordinary_parent(dst)
            dst.parent.mkdir(parents=True, exist_ok=True)
            sp.durable_move(src, dst)

        if self.trailing is not None:
            for unit in sorted(self.trailing.get('attempt', ())):
                src = c.attempt / unit
                if os.path.lexists(src):
                    move_aside(src, place('trailing', 'attempt', unit))
                    archived.setdefault('attempt', []).append(unit)
            for name in self.trailing.get('store', ()):
                src = c.store / name
                if os.path.lexists(src):
                    move_aside(src, place('trailing', 'store', name))
                    archived.setdefault('store', []).append(name)
        heat = c.attempt.parent / 'completed-heat'
        if not c.package_change['keeps_heat_faces'] and os.path.lexists(heat):
            require(heat.is_dir() and not any(inside(heat, root) for root in c.trees.values()),
                    f'{heat} is not a folder outside the trees')
            move_aside(heat, place('completed-heat'))
            archived['completed-heat'] = ['']
        if not (c.package_change['keeps_queries'] or c.package_change['keeps_enclosure']) and os.path.lexists(c.queries):
            # The files the last step kept had left. A reopened restart also keeps those of steps it had already rerun.
            last = None
            for step in c.earlier['steps'] or self.original_doc['steps']:
                if self.deferred(step['step']) or type(step.get('checkpoint')) is not dict:
                    break
                last = step
            save = c.imported_save() if last else None
            kept_q = last and read_checkpoint(last['checkpoint'], seen={}, save=save).get('queries') or {}
            after_num = step_number(last['step']) if last is not None else 0
            retired_q = (_retired_queries_after(c.earlier, after_num)
                         | _retired_queries_after(self.original_doc, after_num))
            now_q = tree_inventory(c.queries, hashed=False)[2] if kept_q else {}
            if retired_q and kept_q:
                kept_q = {name: sz for name, sz in kept_q.items()
                          if name not in retired_q or (type(sz) is int and now_q.get(name) == sz)}
            if kept_q:
                grown = grown_logs(kept_q, now_q)
                for name, size in grown.items():
                    dst = place('queries', name+'.tail')
                    sp = ensure_ordinary_parent(dst)
                    cut_log(c.queries / name, size['was'], dst, imported_sp=sp if save is not None else None)
                    archived.setdefault('queries', []).append(dst.name)
            for unit in leftover_units(c.queries, kept_q):
                move_aside(c.queries / unit, place('queries', unit))
                archived.setdefault('queries', []).append(unit)
        cleared_trailing = self.trailing is not None
        if cleared_trailing:
            record.pop('trailing', None)
            self.trailing = None
        if archived:
            # (a reopening's own leftovers are listed apart: what the first parking set aside stays on record)
            record['reopen_archived' if self.resuming and 'trailing_archived' in record else 'trailing_archived'] = archived
            c.checkpoint = live_checkpoint(c.trees, c.journal_dir / 'parked-trailing.checkpoint.json',
                                           write_cost=c.save_points_module().WriteCost())
            c.save()
        elif cleared_trailing:
            c.save()

    def restore(self, name):
        c = self.chain
        n = step_interval(name)
        disposition = self._dispositions[n]
        _, reader, finalise, adopt = interval_steps(n)
        if self._recovered_commits is None:
            self._recovered_commits = {}
            if self.resuming:
                for row in c.journal['resume']['mixed']['committed']:
                    step = row.get('step')
                    if step is None:
                        continue
                    if row['action'] == 'restore' and step.endswith('-reader'):
                        for phase in interval_steps(row['interval'])[1:]:
                            self._recovered_commits[phase] = row['checkpoint']
                    else:
                        self._recovered_commits[step] = row['checkpoint']
        if name in self._recovered_commits:
            c.checkpoint = self._recovered_commits[name]
            return
        if name == reader and 'commit_pins' in self.original[reader]:
            # Restore the whole publication before the reader becomes reusable.
            moves = [*self.groups[reader], *self.groups[finalise]]
            self.transition('restore', disposition=disposition, moves=moves, step=reader)
            self._recovered_commits.update(dict.fromkeys((reader, finalise, adopt), c.checkpoint))
            return
        moves = list(self.groups[name])
        phase = name.rsplit('-', 1)[-1]
        if phase == 'adopt':
            self.transition('restore', disposition=disposition, step=name)
            return
        if phase in ('producer', 'finalise'):
            names = [Path(path).name for path in self.original[name]['outputs']
                     if same_path(Path(path).parent, c.store)]
            if phase == 'producer':
                names.append(f'interval-{n:04d}.sqlite')
            moves += [{'live': str(c.store/filename), 'saved': str(Path(disposition['archive'])/filename)}
                      for filename in names]
        self.transition('files', disposition=disposition, moves=moves, step=name)


class ProtectedTransitionOwner:
    """Run the interval owner's checked operation inside r39's exclusive admission."""
    def __init__(self, config, profile):
        self.move = save_move(config, profile)                                  # #126
        self.config, self.profile = config, moved(self.move, profile, profile=True)
        self.trees = protected_trees(self.profile)
        self.engine = None
        self._assigned = None
        self._transition_config = None
        self._producing_identities = None

    imported_save = Chain.imported_save

    def seed_producing_identities(self, origin, identities_pair):
        self._producing_identities = ((origin['path'], origin['sha256']), identities_pair)

    def check_config(self, journal_path, journal, intent):
        config_ref = intent['config']
        if self._transition_config is None or self._transition_config[0] != config_ref:
            save = self.imported_save()
            config_path = ordinary_file(config_ref['path'], save) if save is not None else config_ref['path']
            original, _ = load_config(config_path, config_ref['sha256'])
            self._transition_config = (dict(config_ref), original)
        original = self._transition_config[1]
        require(original['profile'] == self.config['profile'] and original['issue_record'] == self.config['issue_record']
                and original['package'] == self.config['package'] and
                same_path(journal_path.parent, original['journal_directory']) and
                journal.get('config_sha256') == config_ref['sha256'],
                'protected transition differs from its original checked configuration')

    def _check_move_paths(self, rows, action, aside, archive, catalog, disposition):
        interval = disposition['interval']
        require(type(interval) is int and interval >= 0, 'protected interval number must be a non-negative integer')
        segment = f'interval-{interval:04d}.sqlite'
        require(disposition.get('filename') == segment,
                'protected interval has an invalid sealed file reference')
        suffix = f'-interval-{interval:04d}.json'
        protected_names = {
            f'{stem}{suffix}' for stem in ('runner-record', 'sealed-awaiting-reader', 'reader-verdict', 'adopted')
        } | {segment}
        for row in rows:
            live, saved = (catalog.safe_path(row[key]) for key in ('live', 'saved'))
            require((relative(live, self.trees['attempt']) is not None and relative(saved, aside) is not None) or
                    (action == 'files' and same_path(live.parent, self.trees['store'])
                     and same_path(saved, archive/live.name) and live.name in protected_names),
                    'protected output move is outside its owner paths')

    def assigned(self):
        if self._assigned is not None:
            return self._assigned
        issue, _ = issue_record(self.config['issue_record']['path'], self.config['issue_record']['sha256'])
        assignment = issue.get('protected_home_assignment')
        if assignment is None:
            self._assigned = False
            return False
        require((issue.get('status') == REVIEWED or
                 (diagnostic_profile(self.profile) and not self.config['capture'])) and
                type(assignment) is dict and
                set(assignment) == {'trees', 'exclusive_handback'} and
                assignment['trees'] == self.trees and
                type(assignment['exclusive_handback']) is str and assignment['exclusive_handback'].strip(),
                'protected home has no reviewed assignment and exclusive handback for the selected clients')
        roots = tuple(self.trees.values())
        require(not any(inside(first, second) or inside(second, first)
                        for i, first in enumerate(roots) for second in roots[i+1:]),
                'protected home trees overlap')
        self._assigned = True
        return True

    def load_engine(self):
        if self.engine is None:
            workspace = Path(self.profile['workspace']).resolve(strict=True)
            path = check3_ordinary_file(workspace/self.profile['native_root']/'atlas_runtime.py')
            runtime = load_module('_r39_transition_runtime', path)
            profile = self.config['profile']
            self.engine = runtime._load_engine('reopen_fresh_restart', profile['path'], profile['sha256'],
                                               *(() if self.move is None else (self.move[2],)))
        return self.engine

    def __call__(self, access, journal_path, journal, intent, begin, *, intent_sha256):
        require(self.assigned(), 'protected output has no established admitting owner')
        require(not any(inside(root, access.control) or inside(access.control, root) for root in self.trees.values()),
                'protected home trees overlap their admission control directory')
        self.check_config(journal_path, journal, intent)
        previous = intent['earlier']
        key = (previous['path'], previous['sha256'])
        if self._producing_identities is None or self._producing_identities[0] != key:
            save = self.imported_save()
            if save is not None:
                producing_journal, _ = read_journal(previous['path'], previous['sha256'], save=save, verify=True)
            else:
                prev_path = check3_ordinary_file(previous['path'])
                producing_journal = replay_events(prev_path, load_json(prev_path))
            self._producing_identities = (key, recorded_identities(producing_journal))
        identities, unknown = self._producing_identities[1]
        require(not unknown and not any(process_alive(identity) for identity in identities),
                'protected transition still has an earlier driver or step process owner')
        save_points = selected_diagnostic(profile_source_selection(self.config, self.profile), 'save_points')
        engine = self.load_engine()
        from atlas_tectonics._private.integration import interval_admission
        from atlas_tectonics._private.codecs import interval_catalog
        from atlas_tectonics._private.codecs.content_cache import create_retained_scope
        from atlas_shared.execution.budgets import WorkBudget

        planned = intent['disposition']
        archive = interval_catalog.safe_path(planned['archive'])
        aside = interval_catalog.safe_path(intent['archive'])
        home = Path(self.trees['attempt']).parent
        require(same_path(aside.parent, home) and same_path(archive.parent, aside) and archive.name != '..' and
                not any(inside(aside, root) or inside(root, aside) for root in (*self.trees.values(), access.control)) and
                re.fullmatch(r'(?:a|resume-aside-)[1-9][0-9]*', aside.name),
                'protected archive is outside its assigned aside')
        action = intent['action']
        self._check_move_paths(intent['moves'], action, aside, archive, interval_catalog, planned)
        if action == 'park':
            archive.mkdir(parents=True, exist_ok=True)
        moves = self.pending_moves(intent['moves'], action)
        scope = create_retained_scope(WorkBudget(engine.MONITOR.machine_memory()),
                                      process_epoch='r39-protected-'+str(os.getpid()))
        with interval_admission.inherit_exclusive(access):
            try:
                if action == 'park':
                    engine.park_retained_interval(access.store, archive, planned['interval'],
                        pins=planned['records'], parent_adopted_pin=planned['parent_adopted_sha256'],
                        scope=scope, assert_exclusive=access.require_exclusive, save_disposition=lambda actual: begin())
                elif action == 'restore':
                    engine.restore_retained_interval(access.store, planned, scope=scope,
                        assert_exclusive=access.require_exclusive, save_disposition=lambda actual: begin())
                else:
                    require(action == 'files', 'unknown protected transition action')
                    begin()
                for source, target in moves:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    save_points.durable_move(source, target)
            finally:
                scope.close()
            access.require_exclusive()
            paths = {label: Path(root) for label, root in self.trees.items()}
            checkpoint = journal_path.parent/f'protected-{intent_sha256[:16]}.json'     # short: homes sit deep in Windows paths
            return live_checkpoint(paths, checkpoint, replace=save_points.durable_replace,
                                   write_cost=save_points.WriteCost())

    @staticmethod
    def pending_moves(rows, action):
        """The moves still to make: an interrupted transition has made some already."""
        pairs = ((Path(row['live']), Path(row['saved'])) for row in rows)
        pairs = (pair if action == 'park' else pair[::-1] for pair in pairs)
        return [(source, target) for source, target in pairs if os.path.lexists(source)]


class DriverHomeAdmission:
    """Own the driver's access mode while the caller retains the separate driver claim."""
    def __init__(self, module, store, owner=None):
        self.module = module
        self.store = module.canonical_store(store)
        self.shared = None
        self.owner = owner

    def enter_shared(self):
        scope = self.module.admitted((self.store,))
        scope.__enter__()
        self.shared = scope

    def leave_shared(self):
        if self.shared is not None:
            scope, self.shared = self.shared, None
            scope.__exit__(None, None, None)

    def transition(self, chain, intent):
        journal_path = (chain.journal_dir/'CHAIN-JOURNAL.json').resolve(strict=True)
        reference = {'journal': str(journal_path), 'intent_sha256': intent_digest(intent)}
        self.leave_shared()
        with self.module.admitted((self.store,), exclusive=True) as held:
            self.complete(held[self.store], journal_path, chain.journal, intent,
                          reference=reference, intent_sha256=reference['intent_sha256'])
        self.enter_shared()
        return chain.journal['protected_transition']['result']

    def recover(self, config):
        try:
            self.enter_shared()
            return None
        except self.module.RecoveryRequired:
            pass
        with self.module.admitted((self.store,), exclusive=True, recovery=True) as held:
            access = held[self.store]
            reference = access.pending()
            require(type(reference) is dict and is_sha(reference.get('intent_sha256')),
                    'invalid pending driver transition reference')
            require(self.owner is not None, 'protected output has no established admitting owner')
            save = self.owner.imported_save()
            path = ordinary_file(reference['journal'], save) if save is not None else check3_ordinary_file(reference['journal'])
            require(path.name == 'CHAIN-JOURNAL.json', 'pending transition names a foreign journal')
            journal, before = read_json(path)
            pinned_resume = config['resume_from']
            if pinned_resume is not None and same_path(path, pinned_resume['path']):
                require(before == pinned_resume['sha256'], 'pending resume journal differs from its configured pin')
            saved = journal.get('protected_transition')
            require(type(saved) is dict and 'intent' in saved, 'pending transition has no journal intent')
            digest = None if saved.get('phase') == 'complete' else intent_digest(saved['intent'])
            raw = self.complete(access, path, journal, saved['intent'], intent_sha256=digest)
            after = before if raw is None else hashlib.sha256(raw).hexdigest()
        self.enter_shared()
        return (path, before, after)

    def complete(self, access, journal_path, journal, intent, *, intent_sha256, reference=None):
        access.require_exclusive()
        require(intent.get('store') == str(self.store) and intent.get('journal') == str(journal_path),
                'protected transition has a different store or journal')
        require(self.owner is not None, 'protected output has no established admitting owner')
        if reference is None and member(journal, 'protected_transition', 'phase') == 'complete':
            self.owner.check_config(journal_path, journal, intent)
            access.clear_pending()
            return None
        def save():
            return save_journal(journal_path, journal, self.module.durable_replace)
        def begin():
            if reference is not None:
                journal['protected_transition'] = {'intent': intent, 'phase': 'pending'}
                save()
                access.publish_pending(reference)
        result = self.owner(access, journal_path, journal, intent, begin, intent_sha256=intent_sha256)
        journal['protected_transition'] = {'intent': intent, 'phase': 'complete', 'result': result}
        mixed = member(journal, 'resume', 'mixed')
        if mixed is not None:
            mixed['committed'].append({
                'intent_sha256': intent_sha256, 'action': intent['action'],
                'interval': intent['disposition']['interval'], 'step': intent['step'], 'checkpoint': result,
            })
        raw = save()
        access.clear_pending()
        return raw


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--config', required=True)
    parser.add_argument('--config-sha256', required=True)
    parser.add_argument('--run-profile', default='off')
    parser.add_argument('--profile-tool', type=Path, help='with --run-profile tree: the sampling profiler executable')
    args = parser.parse_args(argv)
    try:
        issue_record.cache_clear()
        config, digest = load_config(args.config, args.config_sha256)
        admission, profile, source_selection = load_home_owner(config)
        owner = ProtectedTransitionOwner(config, profile)
        store = owner.profile['store_directory']                # #126: where a shared or moved save now is
        with admission.driver_claim(store):
            home = DriverHomeAdmission(admission, store, owner)
            recovery = home.recover(config)
            try:
                if recovery is not None and config['resume_from'] is not None and same_path(recovery[0], config['resume_from']['path']):
                    config = dict(config, resume_from=dict(config['resume_from'], sha256=recovery[2]))
                chain = Chain(config, digest, args.config, home_admission=home,
                              checked_profile=(profile, source_selection))
                if recovery is not None:
                    chain.journal['recovered_transition'] = dict(zip(('path', 'prior_sha256', 'sha256'),
                                                                      (str(recovery[0]), *recovery[1:]), strict=True))
                code = chain.execute(args.run_profile, args.profile_tool)
            finally:
                home.leave_shared()
    except Exception as error:  # noqa: BLE001
        print(json.dumps({'status': 'REFUSED', 'error': f'{type(error).__name__}: {error}'}), flush=True)
        return 1
    print(('[NOT SCIENTIFICALLY PERMISSIBLE] ' if 'not_scientifically_permissible' in chain.journal else '') +   # BR1
          json.dumps({'status': chain.journal['status'], **CHAIN_VALIDITY, 'stop': chain.journal.get('stop'),
                      'journal': str(chain.journal_dir/'CHAIN-JOURNAL.json')}), flush=True)
    return code


if __name__ == '__main__':
    sys.exit(main())
