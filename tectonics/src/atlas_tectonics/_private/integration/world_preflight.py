"""Check a seeded world before it is bound into a run profile (design seeded-world-iv-chain-r3, section 3).

The same checks the run makes before any mechanics: generate the planet partition, place the collar box, map and fund
its cells, and build the initial exterior partition within the producer's component ceiling. Nothing is solved. A caller that launches this as a subprocess must use the producer's own interpreter
and environment, as ``tools/runs/iv1_chain.py`` ``probe_check`` does, and treat a missing interpreter or package
as a failure.

    python -m atlas_tectonics._private.integration.world_preflight WORLD.json

prints one JSON line: ``{"status": "PASS", ...}`` with the observed geometry, or ``{"status": "REFUSED",
"reason": ...}`` with exit status 2.
"""
import json
import sys

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_shared.execution.world_spec import WorldSpecError, is_seeded, validate_world_spec
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.geometry import differential_geometry as G
from atlas_tectonics._private.integration import fresh_interval_driver as DRIVER
from atlas_tectonics._private.integration.heat import initial_spatial_owner as SPATIAL
from atlas_tectonics._private.integration.heat.runtime_radial_fixture import differential_fixture_for_world
from atlas_tectonics._private.regional import runtime_regional_source as F


def world_preflight(raw, budget=None):
    """The checked world's observed geometry; raises WorldSpecError, SeededWorldRefused, TectonicsError or MemoryLimitError."""
    world = validate_world_spec(raw)
    if not is_seeded(world):
        raise WorldSpecError('preflight checks a seeded world; the fixture needs none')
    budget = WorkBudget(1 << 30) if budget is None else budget
    with differential_fixture_for_world(world, budget=budget, **DRIVER.FIXTURE) as case:
        sphere, _, footprint = case['source'][:3]
        _, partition = SPATIAL.initial_partition(case, **DRIVER.INITIAL_PARTITION)
        return dict(world=world, spherical_faces=len(sphere.network.face_ids),
                    footprint_faces=list(footprint.face_ids),
                    collar_cells=list(case['collar']._native.cells),
                    mapped_cells=len(case['volume_map'].record()['cell_sources']),
                    partition_components=G.partition_stream_query_counts(partition)[0],
                    max_partition_components=DRIVER.INITIAL_PARTITION['max_components'])


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit('usage: world_preflight WORLD.json')
    with open(argv[0], encoding='utf-8') as stream:
        raw = json.load(stream)
    try:
        report = dict(status='PASS', **world_preflight(raw))
    except (WorldSpecError, F.SeededWorldRefused, TectonicsError, MemoryLimitError) as error:
        print(json.dumps(dict(status='REFUSED', reason=str(error)), sort_keys=True))
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
