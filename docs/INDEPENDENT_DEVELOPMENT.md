# Independent Atlas development

Atlas is vibe-coded with OpenAI ChatGPT/Codex and Anthropic Claude Code under the owner's direction.
This is a runnable **public-component development package**,
not a substitute installation of the private scientific runtime.

The public package provides a fresh offline environment, an editable source
installation, explicit new execution identities, public test fixtures and focused
test commands. The retained R31, R12 and native R1–R5 stacks left this branch with
the `engineering/` tree (#111), so it does not run them, fabricate the missing R11
scientific seal or create a replacement historical checkpoint codec.

## Capability boundary

| Profile or command | Runnable public scope | Deliberately excluded |
| --- | --- | --- |
| `tooling` | The development package tests. | Real checkpoints, native codec operation, live backup or Windows integration. |
| `doctor` | Read-only capability and environment-policy information. No Atlas/native imports. | An installation or proof that missing components are available. |

`all-public` means the explicit profile above, **not all repository tests**.

## Fresh checkout: no network dependencies

Use an ordinary writable local filesystem and CPython **3.12 or 3.13**, with no
optimisation. The tested interpreter/platform is recorded in
[the obtained evidence](#obtained-evidence-15-september-2026); a supported-minor
policy is not a claim that every OS/interpreter combination has been tested.

No package manager, administrator rights, compiler, GIS libraries or account
credentials are needed for these public profiles. `venv` and all dependencies are
from Python's standard library. The bootstrap does not contact a package index.
Run from the repository root; paths containing spaces are supported. Avoid
symlink/reparse source roots. `.gitattributes` preserves existing source-bound
bytes on Windows checkouts; **do not renormalise historical source trees**.

### Windows PowerShell

```powershell
py -3.13 -I -B tools/develop.py bootstrap
.\.atlas-dev\venv\Scripts\python.exe -I -B tools/develop.py test --binding .atlas-dev/bindings/initial.json --profile all-public --report .atlas-dev/tests-initial.json
```

### Linux or macOS

```sh
python3.13 -I -B tools/develop.py bootstrap
.atlas-dev/venv/bin/python -I -B tools/develop.py test --binding .atlas-dev/bindings/initial.json --profile all-public --report .atlas-dev/tests-initial.json
```

Python 3.12 can be substituted deliberately. Activation and changes to PowerShell
execution policy are unnecessary: invoke the environment's interpreter directly.
Windows/macOS commands are provided for contributors but were not executed on
those operating systems in this delivery.

`bootstrap` creates `.atlas-dev/venv` exclusively, without pip, installed third-party
distributions or system-site-package access. A plain, path-only
`atlas_public_source.pth` exposes the checkout's `development`
source directory to the new interpreter and test subprocesses. It contains no
executable `.pth` statements. Source files are not copied into or rewritten by the
installation. The source paths are verified on subsequent commands.

The last bootstrap step captures `.atlas-dev/bindings/initial.json`. Existing
environments and records are refused, not overwritten or adopted. A failed setup
retains its partial directory for inspection. Recreate a moved environment in a
new checkout; a virtual environment is not a portable backup.

## Make a change, then identify it explicitly

Read `AGENTS.md` and the relevant route in `CODING_SAFETY.md`. Change only the
requested boundary. Use the smallest applicable profile. After reviewing the
source difference, capture a **new** development binding:

```sh
.atlas-dev/venv/bin/python -I -B tools/develop.py capture --output .atlas-dev/bindings/change-001.json
.atlas-dev/venv/bin/python -I -B tools/develop.py check --binding .atlas-dev/bindings/change-001.json
.atlas-dev/venv/bin/python -I -B tools/develop.py test --binding .atlas-dev/bindings/change-001.json --profile tooling --report .atlas-dev/tests-change-001.json
```

Use the Windows interpreter path on Windows. Choose a new record name each time.
No command updates an old binding to make changed bytes pass. An intentional
source change makes the previous binding refuse execution; keep that previous
record as evidence. The inventory covers source, tests and policy files under `development/`,
`tools/` and `tests/`. Bindings captured before the [generator retirement](RETIRED.md)
retain their original inventory. Capture a new binding for this checkout.
It is hashing for change detection, not another broad content audit.

Each binding has the explicit schema `atlas.public-development.binding.v1` and
scope `PUBLIC_SYNTHETIC_DEVELOPMENT_ONLY`. It records source-file bytes/hashes,
checkout location, Python version, interpreter/base-interpreter hashes and runtime
metadata. Cached fixture results also bind the fixture and synthetic producer.
The launcher source-captures the development package and verifies executed bytes,
not only current disk contents. A new interpreter, source change or checkout
location requires a new identity.
This does **not** grant scientific acceptance, compatibility with another runtime,
or authority to alter original seals, hash checks, tolerances or a run's declared step limit.

These are local change-detection records, not cryptographic signatures against a
hostile user who can rewrite both sources and records. They are not a full lock of
all operating-system libraries or the entire standard library. Do not infer
cross-platform bitwise identity merely because tests pass. The original source/
runtime validators remain untouched and mandatory on their own routes.

## Interpreting the results

`test` launches each selected profile in a fresh subprocess. The parent and each
child verify the selected binding once. A child checks a newly loaded development
module against that inventory before executing it. The parent checks the returned
profile, scope, binding and process exit. A profile failure stops the aggregate.
Failed imports count as errors. The machine-readable report
(`atlas.public-development.suite.v1`) has `schema`, `scope`, `binding_sha256`,
`status` (`PASS` only when every selected profile passed) and `profiles`, one
entry per profile run (`atlas.public-development.tests.v1`) with `profile`,
`binding_sha256`, `tests_run`, `failures`, `errors`, `skipped` and `status`
(`PASS`, `INCOMPLETE` or `FAIL`). The profiles come from
[development/PROFILES.json](../development/PROFILES.json)
(`atlas.public-development.profiles.v1`): each profile lists 1 to 32 dotted test
names under `tests` and states its `coverage`; `unavailable_routes` explains the
routes this harness cannot run. A skipped test makes the profile `INCOMPLETE`, not
a fully passed result. The command exits nonzero for incomplete evidence.
Permission-dependent symlink tests may be incomplete on Windows; simulated
reparse tests are not a substitute for real Windows execution.

The commands do not expose arbitrary recipes, historical resume, world simulation,
cleanup, automatic sync, background tasks or scientific acceptance. Test workers
and all generated data are synthetic. Developer tests execute repository code;
this is **not** a security sandbox for untrusted pull requests.

## Faster development checks

For the tectonics suites, [DEVELOPMENT_TOOLS.md](DEVELOPMENT_TOOLS.md) describes `verify.py --ci` (the measured
slow tests omitted), a parallel test runner, a conservative test-impact selector and a one-command patch-candidate
verifier. They report only their selected coverage. Use the qualification required
by the affected route or stage; a focused pass does not claim a full-suite pass,
and documentation edits do not require unrelated simulations. Follow the
[shared check-scope policy](DEVELOPMENT_TOOLS.md#when-the-full-gate-is-still-required)
and reuse adequate unchanged evidence.

Use the [optional finite-stock collar case](LANDING_TOOLING.md#optional-finite-stock-reference-case) for a
quick check of finite-stock adoption. The scratch capture, comparison and preparation commands are retired; see
[Landing tools](LANDING_TOOLING.md).

## Troubleshooting

- **`INCOMPLETE` on Windows.** A skipped permission-dependent symlink test makes a
  profile incomplete rather than failed; see the previous section.

## Keep local records private

`.atlas-dev/` is ignored by Git. It contains absolute local source/interpreter paths,
source manifests, cache authentication material and test receipts. Never commit
this directory or copy its records to public issues without reviewing/redacting
private information. Keep ordinary source changes separate from local runtime
state. This setup does not touch the original Windows workspace.

For broader runtime portability, preserve
the source/identity boundary and publish a separately reviewed successor with its
own real evidence, rather than inventing missing historical files.

## Standard-library implementation references

- Python 3.13 `venv`: https://docs.python.org/3.13/library/venv.html
- Python 3.13 `unittest`: https://docs.python.org/3.13/library/unittest.html
- Python 3.13 `importlib`: https://docs.python.org/3.13/library/importlib.html

No project-wide licence or third-party notice was changed by this development setup.

## Obtained evidence, 15 September 2026

Historical record. The `smoke` command, the `runtime`/`numerics` profiles and the
safety/recovery tooling tests it names were retired with the `engineering/` tree (#111).

The original Linux/CPython 3.13.5 qualification used a fresh checkout materialised
from the prepared Git index, without `.atlas-dev`. Offline bootstrap needed no
manual repair; the four-node smoke returned `2,3,3,11`, with exact independent/
retained-oracle agreement and full warm-cache reuse. `all-public` passed 277
tests: 127 runtime, 25 numerics and 125 tooling (31 safety, 49 recovery, 45
development), with no failures, errors or skips. Runtime tests spawned real
workers; numerics excluded long analytical decay and native continuation.

Unmocked CLI controls refused another checkout's binding and a one-byte fixture
mutation (exit 2), accepted restored exact bytes (exit 0), reused real cache in
a subsequent process, and refused an existing bootstrap environment. Unit checks
also covered membership/runtime/executed-source drift, historical-schema refusal,
strict fixture bounds, exclusive publication, interrupted setup, path-only
installation, malformed inputs and symlink/reparse refusal. Some tiny unit
fixtures mocked runtime metadata; the clean CLI/profile runs did not. The safety
map passed 13 maps/41 paths; the prepared diff had no whitespace errors.

This qualified public components only. Windows/macOS, Python 3.12, full R31,
native R5 codec/history, original Windows integration and historical restart were
not executed. No source-bound scientific tree, numerical policy, tolerance or
256-step boundary changed; no simulation, benchmark, live backup or cleanup ran.
New public identities do not adopt historical seals or provide a hostile-code
security boundary. The executable bootstrap/test commands remain above.

The [complete original qualification and tested SHA-256 table](https://github.com/Atlantispy/atlas/blob/1f1d78a6dd2ab3d1c533af9f9b5b79e769ce57fd/docs/INDEPENDENT_DEVELOPMENT_EVIDENCE.md)
retain exact file identities and commands. Its basis was public commit
`10a49165fdd7d4fa5bc349719d3219df321dc15c`, tree
`891dd286a3835e01f1ff957dbed8abdc9e1d44ac`; unchanged engineering/shared trees were
`de32de5bbbff9a31640321f459d8c90fbb034246` and
`4b5dfce5f416bff0f0456b8d438e9742866dabec`. These identify that delivery, not a
fresh pass or execution binding for this guide's present bytes.
