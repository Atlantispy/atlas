# Atlas for Windows

Open **Atlas.exe**. Keep it with the accompanying `resources`, runtime files and
licence notices; the executable is not a single-file distribution. No Python,
Node, terminal command or administrator installation is required to run it.

Use **New World**, **Save World** and **Load World** in the application. Saved
`.atlas` files are portable project exports. Internal working files and UI drafts
are stored under `%APPDATA%/Atlas`, not in the application folder. Closing the
window cancels active calculations and closes the owned backend; saved exports
are not deleted. The existing browser-based Atlas workspace is separate.

This is an unsigned development build: Windows may display a publisher warning.
The [current delivery summary](../docs/CURRENT_STATE.md) records the accepted
build and its backend scope. The regional UI does not supply whole-planet
advancement. Native source and runtime checks remain active when opening or
continuing old work; an older job is never rebound: it keeps its original record.

## Inspect a saved region

Use **Load World** to open the `.atlas` project. In builds with the regional viewer, the footprint on the initial plate globe locates the calculation. The magnified view shows parcels inside that region. Select saved times and keep the same colour scale when comparing them. Use the small-change scale for subtle differences and the wide scale for larger contrasts. Only the saved region was calculated.

A job from a different execution environment can still be displayed and saved again with **Save World**. Atlas carries the original job through unchanged. Since `0.1.0.dev423` the job tool can continue it under the installed build, which is recorded against each output it adds. The dev296 trial preserved all nine archive members on the same Windows PC. See [desktop evidence](../docs/CURRENT_STATE.md#current-delivery-and-acceptance) for the build and machine limits.

The separate [interval summary](../docs/INTERVAL_RESULTS.md) opens with the reporting command. Use the full project for desktop inspection.

## Rebuild

A rebuild needs four inputs. Three can be reproduced from this repository:

1. The official Electron 44.4.5 archive: `node desktop/fetch_electron.mjs CACHE_DIRECTORY`
   fetches it, and `build.py` verifies its pinned SHA-256.
2. The Python payload: `desktop/prepare_python.py --help` stages it from the tested
   Windows CPython 3.12 environment without modifying it. Prepare it using
   `tectonics/requirements/windows-amd64-cp312-core.txt` from this checkout so the
   payload includes the pinned exact-arithmetic dependency.
3. The portable tectonics and shared sources, declared package data, W12 example,
   cases and requirements from the same checkout.
4. The UI owner's source snapshot: exactly the 33 files named by `UI_FILES` in
   `build.py`, from `index.html`, `styles.css` and `app.mjs` to `serve.mjs` and the
   view, data, reader and manager modules. **It is not in this repository**, so a
   reviewer cannot rebuild the accepted application from a clone. The build refuses
   a snapshot unless every file matches `desktop/ui-snapshot.json`, a
   name-to-SHA-256 pin of those 33 files with schema `atlas.desktop-ui-snapshot.v1`.
   Use the UI owner's snapshot that matches this checkout's pin. It includes
   the launcher paths for the grouped tools. A clone alone lacks the UI source.
   To reproduce an older build, use its repository revision and matching
   snapshot together.

Run `python -B desktop/build.py --electron ARCHIVE --python PYTHON_PAYLOAD
--ui UI_SNAPSHOT_DIRECTORY --output NEW_OUTPUT_DIRECTORY`, or pass
`python -B desktop/build.py --build-record BUILD_RECORD.json` (`atlas.desktop-build-record.v1`
naming `electron`, `python`, `ui` and `output`). Existing destinations
are refused. To rebuild quickly after native or launcher edits when the heavy
inputs are unchanged, pass `--reuse-from EXISTING_BUILD` with `--output NEW_OUTPUT_DIRECTORY`
(or set `"reuse_from"` in `BUILD_RECORD.json`): omitted `--electron`, `--python`
and `--ui` inputs are authenticated against `build-manifest.json`,
`atlas-python-payload.json` and `desktop/ui-snapshot.json` and copied once from
`EXISTING_BUILD`, while native sources and launcher files are always copied
fresh from this checkout and every delivered byte is verified before writing the
new `build-manifest.json`. Any subset of `--electron`, `--python` and `--ui`
can still be supplied alongside `--reuse-from` to override individual inputs.
`--refresh-launcher EXISTING_BUILD` updates only desktop-owned launcher files
(`package.json`, `main.cjs`, `runtime.cjs`, `smoke.cjs` and `README.md`) in
place and preserves declared `inputs` in `build-manifest.json`. The build
includes the pinned UI snapshot and unchanged native Python sources, not
personal projects, caches or coordination records. `build-manifest.json`
records delivered file hashes and declared build `inputs`. Keep it with the
build.

Builds and checkouts run one execution: identity is captured once per backend and
reused at its boundaries; it never changes the physical calculation or scientific
identity. Debug is a run with `--run-profile` (see
[execution policy](../docs/CODING_SAFETY.md#release-and-debug-runs)).
This source integration does not alter the installed 3 October EXE; a separate
authorised rebuild and installed-app check are still required.

## Checks

- `node --test desktop/runtime.test.cjs` runs wherever Node is available.
- `python -B -m unittest discover -s desktop -p "test_*.py" -v` runs the copy,
  UI-pin and payload guards. The two payload tests that call
  `prepare_python.prepare` run only on Windows CPython 3.12, the supported
  packaging platform. Elsewhere they are skipped with that reason, and a separate
  test checks that `prepare` refuses the platform before touching any file. A skip
  or pass on another platform is not validation of the Windows executable.
- The packaged executable's `--smoke-test NEW_DIRECTORY` mode exercises the real
  isolated desktop/backend route and exits, saving a report and screenshot. It
  never opens the user's normal profile.

None of these is a full scientific test suite.

## Obtained Windows qualification

The recorded 3 October build packaged all 389 native files from `30a79e6`, with
the unchanged pinned UI and CPython runtime. Two I03 path/mesh/event
save-reopen-continue regressions passed using that packaged source/interpreter
(4.858 s). The executable created, exported, loaded and saved a six-plate,
192-cell world with identical reloaded fields (20.837 s); the installed reopen
check passed in 4.676 s and the globe screenshot was inspected. The hidden-window
check waits for painted globe content and opens the saved world from the start
page. These checks used an isolated profile and preserved the normal user data.

The preceding 2 October build supplied the 39-dependency runtime-pin and
copy/launcher/security qualification at its own bindings. Its packaged I02
workflow reached initial state only, with zero accepted advances. Old timing and
delivery chronology remain in
[Git history](https://github.com/Atlantispy/atlas/blob/1f1d78a6dd2ab3d1c533af9f9b5b79e769ce57fd/desktop/README.md).
Packaging/lifecycle coverage does not replace scientific evidence, qualify Linux,
or establish that later source edits are installed. A new build needs its own
actual affected packaging and installed-route checks.

## Design and security

Implementation references: [Electron distribution](https://www.electronjs.org/docs/latest/tutorial/distribution-overview)
and [Electron security](https://www.electronjs.org/docs/latest/tutorial/security).
The renderer has no Node access, is sandboxed and cannot navigate to remote
content. A random per-launch token protects the loopback backend. Network assets,
telemetry and automatic updates are not enabled.
