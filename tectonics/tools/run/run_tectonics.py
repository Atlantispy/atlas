"""Run/resume the public W12 column assembly through the real Atlas graph.

SPDX-License-Identifier: AGPL-3.0-only
Source checkout entry point. No private data, downloads or historical checkpoints.
"""
if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

import argparse
import json
from pathlib import Path
import platform
import sys
import time
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
ACCOUNTED_BYTES = 128 << 20
STORE_BYTES = 32 << 20


# The managed worker (w12_job_worker.py) shares the helpers below, so importing this module must change nothing.
def _reader():      # imported on use: importing this module must change nothing
    import tectonics.tools.report.read_tectonics as reader
    return reader


def _example_sources():
    return _reader().current_example_sources()


def _resume_configuration(directory, *, expected_cells=None):
    """The saved ``case.json`` of a run being resumed (shared with the worker). A case made by another version of
    Atlas is continued: its recorded example sources are format-checked, not compared with this build's."""
    reader = _reader()
    refusal = 'case/source binding differs; do not edit or repin the saved run'
    try:
        configuration = reader._read_json(Path(directory)/'case.json', 65536)
    except reader.ReadError:
        raise ValueError(refusal) from None
    return reader.validate_case_configuration(configuration, expected_cells=expected_cells, error=ValueError,
        message=refusal, cells_message='case/source binding differs; resume cannot change the source grid')


def _case_record(cells):
    return dict(schema='atlas.w12-public-run.v1', cells=cells, example_sources=_example_sources())


def _native(*, extra_paths=()):
    sys.path[:0] = [str(ROOT/'src'), str(ROOT/'examples'), *extra_paths]
    from atlas_tectonics.mechanics.assembly import PreparedColumnAssembly
    from atlas_shared.execution.budgets import WorkBudget
    from atlas_tectonics.codecs.storage import ArrayStore, StoreLimits
    from w12_column_case import make_column_case
    from tectonics.tools.run.w12_graph import run_graph
    import numpy as np
    import scipy
    import blosc2
    import numba
    import shapely

    return SimpleNamespace(PreparedColumnAssembly=PreparedColumnAssembly,
        WorkBudget=WorkBudget, ArrayStore=ArrayStore, StoreLimits=StoreLimits,
        make_column_case=make_column_case, run_graph=run_graph, np=np,
        scipy=scipy, blosc2=blosc2, numba=numba, shapely=shapely)


def _runtime(native):
    return dict(python=sys.version, platform=platform.platform(), numpy=native.np.__version__,
        scipy=native.scipy.__version__, blosc2=native.blosc2.__version__,
        numba=native.numba.__version__, shapely=native.shapely.__version__)


def _context(source):
    return dict(world_id='public-synthetic-control', snapshot_id='w12-columns-v1',
        calendar_id=source['epoch']['id'], spatial_frame_id=source['frame']['id'],
        vertical_reference=source['frame']['depth_reference_id'], scenario_id='stationary-cooling-compaction-support')


def _store_limits(StoreLimits):
    return StoreLimits(4096, 8<<20, STORE_BYTES, decoded_cache_bytes=65536,
                       max_manifest_bytes=1<<20, verified_cache_entries=32, sqlite_cache_bytes=65536)


def _base_report(source, config, runtime, **status):
    return dict(schema='atlas.w12-public-run-report.v1', **status,
        source_status='WORKING NON-CANON', public_example=source, configuration=config, runtime=runtime,
        limits=dict(accounted_bytes=ACCOUNTED_BYTES, store_bytes=STORE_BYTES, accepted_output_count=3,
                    process_rss_measured=False), physical_acceptance=False, whole_world_generation=False)


def main():
    sys.dont_write_bytecode = True
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True, help='new run directory, or exact existing directory with --resume')
    parser.add_argument('--resume', action='store_true')
    parser.add_argument('--cells', type=int, help='5..64 synthetic columns; defaults to 8 for a new run')
    parser.add_argument('--stop-after', type=int, choices=(0,1,2), help='commit only this declared output index; no full graph until final')
    args = parser.parse_args()
    native = _native()
    np = native.np

    directory = args.directory.resolve()
    config_path = directory/'case.json'
    if args.resume:
        current_sources = _example_sources()
        config = _resume_configuration(directory, expected_cells=args.cells)
    else:
        config = _case_record(8 if args.cells is None else args.cells)
        if type(config['cells']) is not int or not 5 <= config['cells'] <= 64:
            raise ValueError('cells must be between 5 and 64')
        directory.mkdir(parents=False, exist_ok=False)
        with config_path.open('x', encoding='utf-8', newline='\n') as stream:
            json.dump(config, stream, indent=2, allow_nan=False)
            stream.write('\n')
    budget = native.WorkBudget(ACCOUNTED_BYTES)
    started = time.perf_counter()
    case = native.make_column_case(cells=config['cells'], budget=budget)
    source = case['provenance']
    report = _base_report(source, config, _runtime(native), status='INCOMPLETE')
    if args.resume and current_sources != config['example_sources']:
        report['continued_sources'] = current_sources      # this report's writer; case.json keeps its maker's
    with native.ArrayStore(directory/'native.sqlite', limits=_store_limits(native.StoreLimits), budget=budget) as store:
        with native.PreparedColumnAssembly(case['initial'], case['initial_surface'], case['support_policy'],
                case['schedule'], store=store, context=_context(source), source_id=source['source_id'],
                reservoir_weights=np.full(config['cells'], 1./config['cells']),
                external_pressure_pa=np.zeros(config['cells']), budget=budget) as plan:
            if args.stop_after is not None and args.stop_after < 2:
                product = plan.run(args.stop_after)
                plan.verify_product(product)
                report['execution_path'] = 'committed native prefix; graph final output not requested'
                report['product'] = product
            else:
                report['graph_result'] = native.run_graph(plan, graph_cache_root=directory/'graph-cache')
                report['product'] = report['graph_result']['product']
                report['execution_path'] = 'captured R11 contract / R24 executor / R12 graph cache'
            report['plan_statistics'] = plan.statistics()
        report['storage'] = store.statistics()
    if budget.reserved_bytes:
        raise AssertionError('assembly resource reservation leak')
    report.update(status=('PASS_SUPPORTED_NATIVE_PREFIX' if args.stop_after is not None and args.stop_after < 2
                          else 'PASS_SUPPORTED_SYNTHETIC_ASSEMBLY'),
                  seconds=time.perf_counter()-started,
                  timing_scope='case construction, native/graph execution, verification and store close; excludes interpreter/import startup and report serialisation',
                  released_resources=budget.statistics())
    for number in range(1, 10001):
        destination = directory/('run-%05d.json' % number)
        try:
            with destination.open('x', encoding='utf-8', newline='\n') as stream:
                json.dump(report, stream, indent=2, allow_nan=False)
                stream.write('\n')
            break
        except FileExistsError:
            continue
    else:
        raise ValueError('run-report limit reached')
    print(json.dumps(dict(status=report['status'], report=str(destination), seconds=report['seconds'],
        product_id=report['product']['product_id'], plan_statistics=report['plan_statistics'],
        peak_accounted_bytes=report['released_resources']['peak_reserved_bytes']), indent=2))


if __name__ == '__main__':
    main()
