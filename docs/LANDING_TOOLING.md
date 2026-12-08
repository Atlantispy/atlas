# Landing tools

## Retired capture, comparison and preparation commands

`tools/atlas.py land capture-compare` and `tools/atlas.py land prepare`, with their modules `tools/atlas_land*.py`, were retired on 8 December 2026. They were last changed on 27 November 2026, and the dev220 to dev226 landings did not use them: each was checked with `tools/check_before_commit.py --staged`, and the IV chain's own release checks compare a chain result with its reference.

The chain's digest checks do not replace the retired decoded comparison: no current command compares materialised restart and record exports field by field. To use the retired commands, for example to replay the dev43/dev44 comparison, use a separate checkout of commit `0b653be0`, which still holds them and their guide:

```text
git worktree add ../atlas-landing-tools 0b653be0
```

## Optional finite-stock reference case

Run from the repository root with the pinned Atlas interpreter. The selected tectonics package resolves its companion package from the same checkout's `shared/src`.

```powershell
python -I -B tools/e4_collar_finite_adoption.py tectonics/src
```

To reproduce the historical refusal, set `$historicalPackageParent` to the parent of the retained build-3 `atlas_tectonics` package and run the tool in a fresh process. It selects the flat layout for that package.

```powershell
python -I -B tools/e4_collar_finite_adoption.py $historicalPackageParent
```

The fixture supplies one physical cell and one source stock. It exercises the real finite-stock preparation, spatial solve and collar adoption. In the original paired run, the then-published snapshot adopted the issued proposal in 1.595 s and returned exit 0. The retained build-3 arm reproduced the original collar identity refusal in 2.216 s and returned exit 1. The recorded times include interpreter startup and fixture setup. The fixture covers this adoption path. Full geometry issuance, packed throughput, checkpoint recovery and multiple intervals require their own checks.
