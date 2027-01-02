# Tectonics environment

26 September 2026. Roadmap Phase A5.

This page records the tested Windows tectonics environment as reproducible setup
inputs. Package-version pins are **not** proof of identical native binaries or of
checkpoint-continuation compatibility.

## What was inspected

The existing Windows scientific virtual environment was inspected read-only on
26 September 2026, with system site-packages excluded. Only installed package
metadata was read, through `importlib.metadata`. No package was imported,
installed, upgraded, rebuilt or downloaded. The dependencies declared in
[tectonics/pyproject.toml](../tectonics/pyproject.toml) were followed through each
package's `Requires-Dist`, including extras requested by a parent.

| Fact | Observed |
| --- | --- |
| Interpreter | CPython 3.12.14, MSC v.1944 64-bit (AMD64), build of 25 August 2026 |
| Platform | Windows 11 (10.0.26200), AMD64 (`win32`, `win-amd64`) |
| Installed | 41 distributions: the 40 pinned below and the pip installer, which is not pinned |
| Origin | pip installed every pinned package from a wheel; compiled ones use cp312 or abi3 `win_amd64` wheels |

## Pinned routes

The machine-readable record is
[windows-amd64-cp312.json](../tectonics/requirements/windows-amd64-cp312.json), with
one pip input per route beside it. The acceptance and visual inputs each include core.

| Route | Declared in pyproject | pip input | Pins | Main libraries |
| --- | --- | --- | ---: | --- |
| core | `[project] dependencies` | `windows-amd64-cp312-core.txt` | 28 | numpy 2.4.6, scipy 1.17.1, numba 0.65.1 with llvmlite 0.47.0, threadpoolctl 3.7.0, blosc2 4.13.1, shapely 2.1.2 |
| acceptance | extra `acceptance` | `windows-amd64-cp312-acceptance.txt` | +1 | psutil 7.2.2 |
| visual | extra `visual` | `windows-amd64-cp312-visual.txt` | +10 | matplotlib 3.11.2 stack |

The record (`atlas.tectonics-environment.v1`) has exactly these fields, and the
checker refuses any other: `schema`; `status`, `observed`, `declared_by` and
`provenance` (non-empty text); `scope` (`implementation`, `python`, `sys_platform`,
`machine`, and integer `pointer_bits`); `observation` (`system`, `release`,
`os_version`, `compiler`, `build`); `not_pinned` and `unpinned_tools` (name to
reason); `limits` (a list of text); and `routes`. Each route has `requirements`,
`declared`, `note`, `includes` (other routes that include nothing) and `packages`.
Each package uses its normalised name, belongs to one route only, and has `version`
and `wheel`, plus exactly one of `direct: true` or `required_by`.

Historical receipt corroboration (`tectonics/evidence/`) was retired in #111;
archived records from `1542b8d7` reflected runs of earlier source revisions rather than
claiming that current code passes in this environment today. A clean installation
of all three routes from PyPI has been verified on Windows (below); that shows the
pins install and import, not how Atlas behaves with them:

- **Core:** numpy 2.4.6, scipy 1.17.1, numba 0.65.1, llvmlite 0.47.0, threadpoolctl
  3.7.0, blosc2 4.13.1, shapely 2.1.2 and their 21 transitive packages (numexpr,
  ndindex, msgpack, pydantic, httpx/h2 and rich stacks).
- **Acceptance:** psutil 7.2.2 for process memory metrics in acceptance checks.
- **Visual:** matplotlib 3.11.2 and its nine requirements. No Windows receipt
  recorded a visual run at this version (the earlier recorded matplotlib, 3.10.8,
  came from a Linux CPython 3.13.5 environment), so visual execution on Windows
  remains unverified. One convection test also imports pillow, which this route
  supplies through matplotlib.

**Not covered:**

- The qualification tool for importing Tosi case 5b uses pdfplumber and pypdf, which are
  neither declared nor installed in the inspected environment. That reference-data
  import route has no pins.
- The pip installer itself is not pinned.

## Recreate an environment

With a 64-bit Windows CPython 3.12.14 as `python`, from the repository root:

```text
python -I -m venv NEW_ENV
NEW_ENV\Scripts\python.exe -I -m pip --isolated --require-virtualenv install --no-cache-dir --index-url https://pypi.org/simple -r tectonics\requirements\windows-amd64-cp312-core.txt
NEW_ENV\Scripts\python.exe -I -m pip --isolated check
NEW_ENV\Scripts\python.exe -I -B tools\atlas.py check environment
```

For the optional routes, install from the acceptance or visual file (each includes
core), and check with `--route acceptance`, `--route visual` or `--all`. The pip
files refuse source builds (`--only-binary=:all:`), because every observed package
came from a wheel. The verified invocation used `--isolated` and an explicit PyPI
index; the actual wheel origins are recorded below.

### Clean installation verified, 26 September 2026

A new virtual environment was created from the recorded CPython 3.12.14, with system
site-packages excluded and only its bundled pip 25.0.1. All three routes were then
installed in turn with the commands above, the cache disabled and the verified run's
additional `--disable-pip-version-check`, `--progress-bar off`, `--report` and `--log`
options. The scientific environment was only read. Full commands, wheel names and
SHA-256 digests are in the
[archived installation evidence at `1542b8d7`](https://github.com/Atlantispy/atlas/blob/1542b8d717ffd7dd8478be7637a9cda3b532aee0/tectonics/evidence/environment-install.json).

| Step | Result | Time |
| --- | --- | ---: |
| Core install | 28 wheels from `files.pythonhosted.org`, exact pins | 38.5 s |
| Acceptance install | psutil 7.2.2 | 1.0 s |
| Visual install | 10 wheels | 10.1 s |
| Metadata checker, all routes | PASS; no build or wheel-tag notes; pip is the only other distribution | 0.27 s |
| `pip check` | No broken requirements | 0.34 s |
| Environment-checker tests | 10 of 10 pass | 0.15 s |
| Import/render smoke check | SciPy, numba/llvmlite, blosc2, GEOS 3.13.1, psutil and a matplotlib Agg PNG all work | 3.7 s |

About 121 MB of wheels were downloaded; nothing came from a cache, a direct URL or a
source build. Pip's installed-file records report matching hashes for all 189 native
`.pyd` and `.dll` files in the two environments. This comparison read `RECORD`
metadata, not the installed files' bytes. Setting aside install-time bytecode and
pip's `REQUESTED` markers, the only differing recorded hashes are those of the
15 console-script launchers pip writes for each environment.

This shows that the pins install and load on this Windows machine from this PyPI
snapshot. It is not native execution-identity equality, checkpoint-continuation
compatibility, physics validation or geological acceptance.

## Check an environment

Run the checker with the interpreter you want to check:

Run it through [`tools/atlas.py`](DEVELOPMENT_TOOLS.md#one-command-toolsatlaspy):

```text
python -I -B tools/atlas.py check environment [--route core|acceptance|visual] [--all]
```

`--route` is repeatable (default `core`; routes it includes are added). `--lock PATH` names another
repository-relative environment record (default `tectonics/requirements/windows-amd64-cp312.json`), and `--root`
another repository root (default: the folder containing `tools/`).

It uses only the standard library and `importlib.metadata`. It imports no Atlas or
numerical package, installs nothing and writes nothing. It exits 1 when:

- the interpreter is outside the pinned scope (CPython 3.12.14, `win32`, AMD64, 64-bit);
- a pinned package is missing, has another version or has several installed versions;
- a pip file disagrees with the JSON record, or contains anything other than exact
  `name==version` pins, `-r` includes and `--only-binary=:all:`;
- the expanded requirements omit the wheel-only directive, repeat an included
  path or exceed the limits of 32 files, four nesting levels and 1 MB per file.

Some differences are reported as notes, not failures: a different Windows or CPython
build, a different wheel tag for the same version, and installed packages outside
the checked routes.

## What pins do not establish

Atlas's native execution identity (`atlas_tectonics.integration.reuse.ExecutionContext`)
records the full `sys.version`, the machine and the platform, the numpy, SciPy, shapely,
GEOS and decimal versions, the exact-arithmetic backend and, for the numba backend, the
numba/llvmlite versions and the CPU name and features. It hashes no source or binary
file. So identical version strings can still produce a different identity on another
CPU, and another build of the same versions produces the same one.

Pins specify a package set; they do not recreate binaries. A refused continuation
is never made acceptable by matching pins. Integrity and compatibility refusals
stay authoritative: never repin a checkpoint or edit a binding to get past one.

## Read-only viewing versus exact continuation

| Task | What it needs |
| --- | --- |
| Inspect, save again or continue saved new-world work (`new_world_bundle.py inspect`/`result`/`save`/`load`, `new_world_job.py resume`) | Received files must match saved IDs, declare a supported format and support law, and fit size and resource limits. Bundle save, inspection and load read the world manifest without native world decoding. Jobs require the native package. Opening the world requires its native reader. Supported jobs retain their original bindings and can continue under a different build, recorded on its outputs. |
| View a W12 native result (`read_tectonics.py`, `view_tectonics.py`) | A working environment for the route. Fields, completed outputs and native dependencies are read; a result made by another build is shown, with `verified.source_runtime = source_match and runtime_match` saying whether the reading build made it. |
| Resume or continue native work (`run_tectonics.py --resume`, the W12 job worker, `tectonics_job.py resume`) | A working environment for the route. Work saved by another build is continued from its first unfinished output, with the case, request and earlier records unchanged; new reports record the continuing build (`continued_sources`). |

## Platforms

Only Windows AMD64 with CPython 3.12.14 was inspected and pinned. `pyproject.toml`
allows Python 3.12 and 3.13, but no 3.13 set is pinned.

Linux is unverified for the current code. On 26 September no Linux environment was
available to check: WSL is not installed on the inspected machine, no WSL
distribution is registered, and Docker and Podman are absent. None was created.
Earlier Linux x86_64 CPython 3.13.5 receipts record a different, partial version set:

- `combined-resource-acceptance.json`: numpy 2.3.5, scipy 1.17.0, numba 0.65.1,
  llvmlite 0.47.0, blosc2 4.3.3 and threadpoolctl 3.6.0.
- `review-cleanup.json`: shapely 2.1.2 and matplotlib 3.10.8.

Those receipts cover older sources and no transitive closure, so no Linux pin set
is offered. No cross-platform lock or wheel hashes are recorded.

## Updating the record

When the environment changes on purpose:

1. Inspect it read-only again.
2. Update this maintained record and its pip files together, including the
   observation date and provenance. Do not create routine dated copies; Git retains
   committed versions. Preserve any exact record still bound by a run or checkpoint.

Never edit pins to match an environment nobody has checked.
