# Resume or extend an interval chain

Start with the journal for the attempt you want to use. A journal records which steps completed. A saved calculation inside an unfinished step can still be useful. The chain decides which results it can take when it opens the save.

| Situation | Route |
| --- | --- |
| Unfinished diagnostic, same package | Stage a restart from the first unfinished step. The journal and its associated configuration supply the defaults. |
| Unfinished diagnostic copied to a new folder | Use the journal in the copy. Check the [external inputs and supported layout](DEVELOPMENT_TOOLS.md#moving-a-diagnostic-chain-save-what-the-recipient-must-supply) first. |
| Changed package | Identify the first affected step and the earlier package. The issue record must name the readers. A rollback into adopted work starts at a producer. |
| Clean completed chain with more intervals wanted | Use `--extend-to` with the new total and bookings for the additional stages. |
| Only the results are needed | [Export a summary or inspect the retained balance](INTERVAL_RESULTS.md). |

## Stage an unfinished diagnostic

Run from the checkout with Python 3.12. Replace `JOURNAL` with the path to the source attempt’s `CHAIN-JOURNAL.json`. These commands write a new attempt packet. They leave execution for a separate launch.

```text
python -B tools/runs/chain_restart.py --source-journal JOURNAL --no-launch
```

The [command](../tools/runs/chain_restart.py#L1099) can infer the configuration and package from a prepared save. To specify both explicitly, add `--config-template CONFIG --package-root PACKAGE`. Keep the journal, configuration, package and profile together when moving a supported single-folder save. The original records retain their path spellings. The importer maps paths to the new home. A saved CHECK3 result remains tied to the reader selected by the attempt that wrote it.

[Restart staging](../tools/runs/chain_restart.py#L716) requires a diagnostic profile and stays within the recorded interval count. It checks the journal or pinned sibling configuration for that count. With neither available, a legacy journal can establish at most its highest recorded interval. A successful stage returns `STAGED`, the new configuration and its digest, the journal destination and `predicted_first_step`. Compare the prediction with `actual_rerun_from` after launch. A refusal returns a reason and exit code 1.

For a package change, supply `--earliest-affected-step` using the configured step name. Use `--reader` repeatedly or `--readers` with comma-separated names when supplying the reader list. Affected adopted intervals are parked newest first. An unchanged package normally takes the [saved frontier](../tools/runs/chain_restart.py#L371). If the producer exited successfully just before the driver could checkpoint it, the driver can set its outputs aside and repeat the step using eligible saves.

## Extend a completed chain

For example, to continue through IV3 from a clean IV2 journal, provide bookings for `interval3` and `reader-interval3` in the template or a bookings file.

```text
python -B tools/runs/chain_restart.py --source-journal JOURNAL --extend-to 3 --bookings-json BOOKINGS.json --no-launch
```

[Continuation](../tools/runs/chain_restart.py#L902) requires a sequential `PASS` with checkpoints and adoption records for Root and every completed interval. Unfinished steps, recorded items, post-check failures, overlap and stop-after templates block this route. Earlier bookings are preserved. The first new producer takes the previous adoption digest. Across several continuations the driver follows the journal that produced each earlier step, including its CHECK3 selection.

A changed package on this route requires a diagnostic source profile, a reviewed issue record and a named affected step beyond the adopted prefix. To revisit an adopted interval, use the restart route. The driver accepts positive interval counts. Execution budgets and scientific limits still apply.

## What survives a stop

| Saved work | How the producer uses it |
| --- | --- |
| Root measurements | The diagnostic measurement option controls reuse separately. |
| Completed queries and moving interfaces | Eligible work can survive a failed producer. The [settlement scan](../tools/runs/iv1_chain.py#L815) checks the old boundary and current end of a grown interface log in one pass. A non-empty saved prefix and the new end must each close a batch. Ordinary query logs have no growth exception. |
| Pressure, trace, partition support and transport | Committed units allow the producer to resume within the calculation. Trace and partition support can commit in groups. An unfinished group can require further work. |
| Enclosure and solution | A saved final trace and exact closure can supply the solution and closed graph. Their reuse follows the enclosure choice. |
| Thermal mesh | Builds without an endpoint provider can restore the complete mesh. A compact restore counts when the mesh is usable. The qualification END provider has its own route. |
| Heat | The [heat worker](../tectonics/src/atlas_tectonics/_private/integration/heat/forward_kernel.py#L341) tries a finished issue, then the LOW and HIGH predictor pair, then LOW alone. With none available, insulated and fixed-temperature cases use the [degree-two solver](SYSTEMS_REFERENCE.md#composed-spatial-solve). Nonzero prescribed outward power and restored predictors use the earlier calculation. On that route FINISH can reuse correction and, for a closed domain, the guard. |

On a fresh degree-two solve the heat checkpoint is the first durable heat result.
Stopping before it can mean repeating the solve even when preceding geometry is reusable.
The direct route uses one worker. A fully restored predictor route can also report
a width of one when every advance had a pair or issue and no pool call ran.
Use the recorded route and restore counts to distinguish the two.

Without a package change, `keep_query_leftovers` covers both queries and completed heat and defaults to true. A changed resume key or torn output can prevent reuse. Across a package change, [family choices](../tools/runs/chain_restart.py#L82) govern retention. Omitted completed-work families default to keep. Receipt fields in `run.json` distinguish write costs, available saves and successful restores. Check the [recorded recovery trials and open comparisons](CURRENT_STATE.md#current-delivery-and-acceptance) before attributing a timing or scientific result to a restart.
