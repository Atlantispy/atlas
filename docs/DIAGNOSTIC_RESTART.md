# Resume or extend an interval chain

Start with the journal for the attempt you want to use. A journal records which steps completed. A saved calculation inside an unfinished step can still be useful. The chain decides which results it can take when it opens the save.

A save named by its journal alone is taken as data. It continues on the Atlas and the Python that run the command, and nothing the save carries or names is run. The run is branded not scientifically permissible. To restart your own unmoved, unchanged save with the package and Python it names, add `--trust-owner-runtime`.

| Situation | Route |
| --- | --- |
| Unfinished diagnostic, same package | Stage a restart from the first unfinished step. The journal and its associated configuration supply the defaults. |
| Unfinished diagnostic made by an earlier version | Check the [publication boundary](#retrying-an-interrupted-interval-promotion) before using the same command on the updated Atlas. |
| Unfinished diagnostic copied to a new folder | Use the journal in the copy. Check the [external inputs and supported layout](DEVELOPMENT_TOOLS.md#moving-a-diagnostic-chain-save-what-the-recipient-must-supply) first. |
| Changed package | Identify the first affected step and the earlier package. The issue record must name the readers. A rollback into adopted work starts at a producer. |
| Clean completed chain with more intervals wanted | Use `--extend-to` with the new total. Bookings for the new stages come from the save. |
| Only the results are needed | [Export a summary or inspect the retained balance](INTERVAL_RESULTS.md). |

## Stage an unfinished diagnostic

Run from the checkout with Python 3.12. Replace `JOURNAL` with the path to the source attempt’s `CHAIN-JOURNAL.json`. These commands write a new attempt packet. They leave execution for a separate launch.

```text
python -B tools/runs/chain_restart.py --source-journal JOURNAL --no-launch
```

The [command](../tools/runs/chain_restart.py) can infer the configuration from a prepared save. The package is the Atlas this Python imports, else this checkout's, or the one `--package-root` names; a package or Python inside the save is refused. `--issue-record` and `--successor-grid` name the issue record and its pinned grid where they are on this machine. To specify both explicitly, add `--config-template CONFIG --package-root PACKAGE`. Keep the journal, configuration, package and profile together when moving a supported single-folder save. The original records retain their path spellings. The importer maps paths to the new home. A saved CHECK3 result remains tied to the reader selected by the attempt that wrote it. A copied or restarted run may change `ATLAS_RESOURCES` (its new resource setting is still validated and recorded); the new value applies from the restart onwards, finished steps are not redone, and other `ATLAS_*` environment settings still require a match.

[Restart staging](../tools/runs/chain_restart.py#L1054) requires a diagnostic profile and stays within the recorded interval count. It checks the journal or pinned sibling configuration for that count. With neither available, a legacy journal can establish at most its highest recorded interval. A successful stage returns `STAGED`, the new configuration and its digest, the journal destination and `predicted_first_step`. Compare the prediction with `actual_rerun_from` after launch. A refusal returns a reason and exit code 1.

For a package change, supply `--earliest-affected-step` using the configured step name. Use `--reader` repeatedly or `--readers` with comma-separated names when supplying the reader list. Affected adopted intervals are parked newest first. After another update you can restart from that run in the same way, whether it finished or was interrupted, once every affected interval is parked and trailing files have been set aside. The driver records which trailing files still need moving so a later restart leaves new work with the same names alone. Parking and restoration trust saved stores and attempt files. Later damage can go undetected. An unchanged package normally takes the [saved frontier](../tools/runs/chain_restart.py#L434). If the producer exited successfully just before the driver could checkpoint it, the driver can set its outputs aside and repeat the step using eligible saves.

### Data-only continuation and its limits

- The delivery materialiser, layout tool and carried scripts of the save are not used. The CHECK3 reader is this checkout's own; staging refuses when it is absent or differs from its pin.
- A different package tree, version or interpreter from the earlier run is recorded as `cross_version_upgrade`. Completed-work leftovers are then discarded unless `--keeps-json` names a family with a reason. Kept leftovers are read by the new build's driver; name them only when that is intended. Intervals share one interface log, so discarding cuts it back to its size before the first interval that reruns. The part removed is kept in the restart's set-aside folder as `queries/<log name>.tail`.
- `--trust-owner-runtime` applies without `--config-template`, to a save still where it was written, run by the Python it names. It refuses when the package, version or interpreter has changed since the save was written; rerun without it. An interpreter gains compiled cache files in use, so a save that carries its own Python often counts as changed.
- The recipient's `atlas_tectonics` is a checkout's `tectonics/src` or a folder of its own named by one `.pth` file. One in the interpreter's shared `site-packages` is refused. The recipient's Python must import `atlas_shared` from inside its own tree or the package folder; the `atlas-shared` version number alone does not show whether that copy can rebase a carried profile.
- A profile whose query folder lies in the save is run with the save's layout: the output's parent folder must hold the `store` and `queries` folders of the same run.
- An old profile names its modules by file path and a fixed set of keys. A later move of those source files, or a new required key, refuses an old save at its first step.
- The pinned grid is checked against its pin before an interval producer runs, not by every restart.
- The configuration beside the journal must be the one the journal was written with (`config_sha256`); a journal that lacks that field (written before it existed) is taken with the configuration beside it, unbound. A journal records the checkout, package and Python each of its folders held (`written_with`, and `written_before` for the ones a folder held earlier), so completed steps stay reusable after several updates in one folder.

## Extend a completed chain

For example, to continue through IV3 from a clean IV2 journal:

```text
python -B tools/runs/chain_restart.py --source-journal JOURNAL --extend-to 3 --no-launch
```

The bookings for `interval3` and `reader-interval3` are the highest main-process memory recorded for the save's last interval, over the attempts its journals name. A start waits for that much free memory plus 1 GiB, and the run uses as many workers as fit. If the new interval's main process needs more than the memory limit, the run stops and can be restarted. To set the bookings yourself, add `--bookings-json BOOKINGS.json`. The template's bookings are used only when the save has no memory record.

[Continuation](../tools/runs/chain_restart.py#L1260) requires a sequential `PASS` with checkpoints and adoption records for Root and every completed interval. Unfinished steps, recorded items, post-check failures and stop-after templates block this route. Earlier bookings are preserved. The first new producer takes the previous adoption digest. Across several continuations the driver follows the journal that produced each earlier step.

A finished save taken as data can be extended on a newer Atlas, from a checkout or a packaged install. The finished intervals stay as they are and the new ones run on the new build. The journal records the change as `cross_version_upgrade` and marks the run as not scientifically permissible. The source profile must be diagnostic. On an upgrade, the journal also records whether the code that decides memory and worker counts could be compared with the earlier run's. The issue record must be `REVIEWED`. Changes to a checkout's `shared/src` are not detected. With `--earlier-package-root` the change is recorded file by file instead; that also needs the names of the people who read it and a first affected step after the finished intervals. To revisit an adopted interval, use the restart route. The driver accepts positive interval counts. Execution budgets and scientific limits still apply.

## What a preview can establish

Use the preview to locate the first unfinished step. The chain [no longer rehearses every remaining command](../CHANGELOG.md#010dev861---2027-01-02). An incompatible option or booking can first fail when the affected step launches. Earlier completed intervals remain available. After correcting the problem and resuming, check the scientific permission recorded for that attempt before using its results.

## Checkpoint files

After each step the driver writes `<step>.checkpoint.json` beside the journal, so that a restart can tell which files changed since. The first in a journal folder lists every file in the attempt, store and queries folders with its size. Each later one lists only what changed since the one before, and names that one with its SHA-256. The last one of a finished run is a full list again, so adding intervals to that run needs only that file. A run finished on `0.1.0.dev745` to `0.1.0.dev769` has a short last file, so adding intervals to it still needs them all. A restart of a stopped run, or one that repeats earlier steps, needs all of them back to the first, so keep the whole journal folder. If one it needs is missing, the restart stops and names it. Each is looked for only in the folder of the one that names it. In a save that was moved or copied, or is taken as data, every checkpoint file must also be an ordinary file inside the save, with no link on the way. Earlier saves, where every file is a full list, open as before. An Atlas from before `0.1.0.dev745` can't continue a save that has the shorter files.

During a run the driver keeps the two most recent intervals in `CHAIN-JOURNAL.json` and moves each older finished interval to `CHAIN-JOURNAL.events.jsonl` beside it, pinning the log's byte count and SHA-256 (`atlas.iv1-chain-journal.r7`). At completion, pause or stop it writes the full `CHAIN-JOURNAL.json` once without the log pointer; if the log cannot be read back at exit, it saves the final status with the log pointer left in place and warns. Keep `CHAIN-JOURNAL.events.jsonl` beside a running or hard-killed journal; a restart reads only the recorded prefix and ignores any incomplete trailing write. Earlier `r4`–`r6` single-file journals open as before, and recovery of an interrupted rollback still accepts `r6` without rewriting its schema. An Atlas from before `0.1.0.dev757` cannot read or continue an `r7` journal.

An unmoved restart with `--trust-owner-runtime` or a named configuration trusts completed steps unless the configuration sets `data_only`. It can miss later damage to their files. The driver records `accepted` when checks finish and uses status and checkpoint history for earlier journals. It rechecks unfinished acceptance. After an interrupted catalogue promotion, finish adoption on the original build and settings before changing them.

New runs use a sequential producer and reader. A completed, passed overlap pair in an older save can be reused as a pair. Restart an unfinished pair at its producer. If a paired checkpoint prevents a mixed restart, settle it on the original build. Reader files alone cannot be borrowed from an earlier run.

Moved or copied saves and all `data_only` restarts (including default journal-only imports and named templates retaining that setting) check the event prefix against its size and SHA-256 and authenticate in-save history as needed. Execution verifies every recorded output on reuse, including restored steps. A missing, linked or damaged output stops the restart and names the file. Restore a good copy before retrying. Optional scratch cleanup skips unreadable history.

Final receipts and guard records request durable renames. The fresh reader publishes `store/reader-verdict-interval-NNNN.json` and `store/adopted-interval-NNNN.json` exclusively. Only older split saves have `reopen-final.json`. Compressed frame contents are flushed before publication. Recovery after power loss depends on filesystem and device support for flushes. Frame publication and ordinary journal replacement do not separately sync the parent directory.

## What survives a stop

| Saved work | How the producer uses it |
| --- | --- |
| Root measurements | Only an interrupted diagnostic root can resume its initial measurements. Interval 1 restores the saved starting state. |
| Completed queries and moving interfaces | Eligible work can survive a failed producer. The next producer checks its own interface log when it opens it, and trims a last write that was cut off; interface logs from other runtimes or contracts are only counted and left untouched (`endpoint_checkpoints.py`). If the restart discards leftovers, the log is cut back to its size at the last reused step and the rest is set aside as `queries/<log name>.tail`. The same trimming applies to older shared query logs and caches. Imported saves need an independent copy of each log or cache to be trimmed. The restart stops before trimming a hard-linked file. |
| Pressure, trace, partition support and transport | Committed units allow the producer to resume within the calculation. Trace and partition support can commit in groups. An unfinished group can require further work. |
| Enclosure and solution | A saved final trace and exact closure can supply the solution and closed graph. Their reuse follows the enclosure choice. |
| Thermal mesh | Builds without an endpoint provider can restore the complete mesh. A compact restore counts when the mesh is usable. The qualification END provider has its own route. |
| Heat | The [heat worker](../tectonics/src/atlas_tectonics/_private/integration/heat/forward_kernel.py#L440) tries a finished issue, then the LOW and HIGH predictor pair, then LOW alone. With none available, insulated and fixed-temperature cases use the [degree-two solver](SYSTEMS_REFERENCE.md#composed-spatial-solve). Nonzero prescribed outward power and restored predictors use the earlier calculation. On that route FINISH can reuse correction and, for a closed domain, the guard. |

With a save folder, an issued degree-two solve can commit its LOW inputs and final transfers before FINISH.
A restart takes that file after the older save choices. It repeats FINISH and projection. Without a committed file it repeats the solve.
The direct route uses one worker. A fully restored predictor route can also report
a width of one when every advance had a pair or issue and no pool call ran.
Use the recorded route and restore counts to distinguish the two.

### Why an upgrade can repeat part of a step

An endpoint volume describes how much space a component occupies at one instant. A moving-interface result describes transfer over a span of time. A change in the transfer calculation can invalidate the latter while leaving the former usable.

- From [dev871](../CHANGELOG.md#010dev871---2027-01-02), individual interface results use contract v4 and enclosure and solution saves use v2. The new producer repeats those stages for earlier contracts, even on a single ridge. Eligible endpoint volume queries still use v1.
- For a thermal mesh interrupted across [dev839](../CHANGELOG.md#010dev839---2027-01-01), Atlas remeasures component volumes lacking the new marker. Only a diagnostic run can reuse a completed mesh with the earlier ranges and identity.

These rules apply to intermediate work that the restart policy retained. They do not require recalculating an already adopted interval.

### Retrying an interrupted interval promotion

The [chain driver](../tools/runs/iv1_chain.py) uses `--commit-interval` for every new reader. Leave `commit_interval` out of new configurations. A single supervisor waits for the guarded reader to succeed, writes a verdict, promotes the sealed file and records adoption. The journal still has separate reader, finalise and adopt entries. Keep the saved command and both pins with the journal.

Keep the original proof request when settling an interrupted promotion. `PASS_INTERVAL_COMMIT_RECORDS` identifies the publication route. Read `reader_core` to distinguish records, recovered widths and full proof. With `full_core` enabled, reusing a passed combined reader requires a saved command with `--full-core`. Recovering an issued verdict requires `reader_core` equal to `full`. The older `commit-records` label cannot satisfy that request.

If a copied save is missing a verdict or adoption record, restore the intact copy and restart from the journal that came with it. The refusal journal can end before the interval producer. Retrying that shorter journal can leave the catalogue ahead of its last checkpoint.

For an older split save, keep a completed publication group together. A package change affecting any part of an adopted group starts at its producer. An unfinished sequential reader with no issued verdict can restart at the reader. A package rollback may set aside journalled passed reader and finalise outputs while the catalogue is unchanged and no adoption exists. If a verdict was issued outside the journal or catalogue promotion was interrupted, settle it on the original build before switching.

An interval held for review after a pre-seal refusal can no longer be read or adopted. Existing adopted saves retain their approval evidence.

If a mixed restore was interrupted, finish it on the stopping build before another update. A refused retry can name the required journal in `pending_commit_restore`. Use that source and the original checked configuration for any outstanding protected transition.

### How to tell what was reused

1. **Read the staging decision.** `kept_saves` lists the families selected for retention. The [staging code](../tools/runs/chain_restart.py#L100) distinguishes `measurements`, `queries`, `enclosure` and `heat_faces`. Extending a completed chain excludes initial measurements from this list.
2. **Check the type of change.** Without a package change, `keep_query_leftovers` covers queries and completed heat together and defaults to true. A changed resume key can still prevent reuse. For a package change, omitted families normally default to keep. **A data-only `cross_version_upgrade` reverses that default.** It discards unnamed families. Use `--keeps-json` to retain a family deliberately, with a reason.
3. **Read the producer receipt.** The [interval driver](../tools/runs/iv1_chain.py#L3048) can follow earlier restart journals to find eligible legacy query and enclosure saves. Retention alone earns no timing credit. Use the available-save and successful-restore counts in `run.json` to identify work actually reused.

Interval 1 loads its start from the saved root. Its producer records `start_owner` as `restored-from-root`. Only an interrupted root reuses initial measurements. The [receipt check](../tools/runs/iv1_chain.py#L1935) still reports status, errors and retained reservations.
