# Contributing to Atlas

Open pull requests against `remake`, the default branch, using the pull request template.
Before changing anything, follow [offline setup](docs/INDEPENDENT_DEVELOPMENT.md#fresh-checkout-no-network-dependencies)
and read [Scope, safeguards and contribution](README.md#scope-safeguards-and-contribution) for the checks and rules a change must keep.
A change confined to the standard-library tools runs that profile's checks and the static checks in
[AGENTS.md](AGENTS.md#check-and-report). A change to tectonics code, tests or evidence needs the
[tectonics environment](tectonics/README.md#tectonics-environment); with it, run the final staged check in
[CODING_SAFETY.md](docs/CODING_SAFETY.md#before-every-commit) (`python -B tools/check_before_commit.py --staged`)
before committing.

Atlas-owned source code, tests and supporting scripts are licensed under AGPL-3.0-only
([LICENSING.md](LICENSING.md), [LICENSE](LICENSE)); contributions are submitted under those terms.
