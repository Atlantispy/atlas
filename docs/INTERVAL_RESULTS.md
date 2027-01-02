# Inspect a finished interval

Choose the output by the question you need to answer.

| Question | Input and output |
| --- | --- |
| What was the latest adopted state? | Export a small JSON summary from the completed store. The recipient can read the file with the checkout’s reporting tool. |
| Did the stored mass and energy balance? | Read the fresh reader verdict for the interval or recalculate from the adopted catalogue. |
| Where did a saved regional calculation change? | Load the original `.atlas` project in a compatible [Windows desktop build](../desktop/README.md#inspect-a-saved-region). |
| Can the calculation run further? | Use the original chain save and its [restart or continuation procedure](DIAGNOSTIC_RESTART.md). |

## Export and read a summary

Run from the checkout. Replace `STORE` with the directory containing `interval-catalog.json`, normally `Save/WORLD/tectonics/store`. Choose a new output filename in an existing directory.

```text
python -B tools/atlas.py report interval export --store-directory STORE --out interval.json
python -B tools/atlas.py report interval read --file interval.json
```

The [exporter](../tectonics/tools/report/interval_result.py#L91) uses the checkout’s engine and the memory `ATLAS_RESOURCES` allows: by default, the machine’s free memory less 1 GiB (or 256 MiB where `psutil` is not installed). It selects the highest interval in the catalogue, checks that interval’s adoption and pinned runner record, then reads the endpoint. A Root-only store has no completed advance to export. If the newest entry is pending, export refuses instead of silently selecting an older interval.

The file contains the interval number, time and duration in seconds, angular velocity vectors in radians per second in plate order, and the thermal cell count, minimum, mean and maximum in kelvin. The mean averages cells equally. Counts also cover plates, network vertices, arrays and their byte total. The provenance identifies the exporter, workflow, state, producer, runtime and catalogue.

The recipient needs only the JSON file and the reporting tool. The [reader](../tectonics/tools/report/interval_result.py#L58) accepts the `atlas.interval-result-summary.v1` schema, checks the fields, shapes, finite numbers and content digest, and limits input to 64 KiB. Exporter version is provenance. A successful read establishes internal consistency. The file contains neither the original arrays nor the evidence needed to authenticate the producer or resume the job. A reported command failure returns exit code 2.

## Interpret a verdict

For an applicable finite-stock chain, Root supplies the baseline. Each later fresh reader saves exact component mass and enthalpy totals and the interval balance. The [reader](../tectonics/src/atlas_tectonics/_private/integration/reopen_fresh_restart.py#L255) uses the totals in its predecessor's verdict. The previous inventory supplies missing legacy totals. On a successor the records-only reader uses exterior totals, ledger energies and accepted volume outcomes from the runner record when available. An accounted imbalance stops adoption and leaves the residuals in the receipt.

A physical residual can coexist with a zero accounted residual because the accounts include changes due to numerical projection. The separate volume audit uses cubic metres. For the equations, independent offline recalculation, optional transport audit and measured workload, see [retained balances](../tectonics/docs/how-it-works/06-physical-integration.md#read-the-retained-balance-of-adopted-intervals). For the workflow reopen and width measurements required outside diagnostics, see [full reader proof](../tectonics/docs/how-it-works/06-physical-integration.md#request-a-full-fresh-reader-proof).

### Why a closed balance can still hide a flux error

Suppose the correct outward transfers through two faces are 10 J and 4 J. A calculation that gives 12 J and 2 J loses the same 14 J from the cell. Each neighbour receives an error of 2 J in opposite directions. The total alone cannot distinguish those solutions.

If two opposite faces carry equal and opposite errors, the cell can finish at the right temperature while both transfers are wrong. In the unfitted sheared-cube case at 1/64 second, the root mean square flux error stayed at 0.14144 W/m² on both the 8-cell and 64-cell grids. At the interval solver’s residual target, every stored cell temperature matched the affine reference on both grids. Compare temperature and face flux separately.

These results belong to the earlier operator. Seven of its nine [manufactured cases](../tectonics/docs/how-it-works/06-physical-integration.md#measure-delivered-heat-on-small-grids) missed at least one target. For the [degree-two HHO route](SYSTEMS_REFERENCE.md#composed-spatial-solve), distinguish the raw solve from the corrected transfers and temperatures actually issued. The old failure count cannot score this route. The independent comparison for real intervals remains open.
