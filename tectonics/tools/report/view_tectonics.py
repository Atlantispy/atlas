"""Read-only native W12 history and calculated cross-section view adapter.

SPDX-License-Identifier: AGPL-3.0-only
One bounded snapshot and one selected output; never runs physics or repins jobs.
"""
from __future__ import annotations

if __name__ == '__main__' and not __package__:
    import sys as _script_sys
    from pathlib import Path as _ScriptPath

    _script_sys.path.insert(0, str(_ScriptPath(__file__).resolve().parents[3]))

import argparse
from contextlib import nullcontext
import hashlib
import json
from pathlib import Path
import sqlite3
import time

import tectonics.tools.report.read_tectonics as reader

SCHEMA = 'atlas.tectonics-view.v1'
FIELDS = ('void_ratio', 'porosity', 'bulk_thickness_m', 'grain_volume_m3')
CAPABILITIES = dict(catalogue=True, section=True, generate=False, globe=False)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'),
                                    allow_nan=False).encode()).hexdigest()


def _inputs(directory, report_name):
    return reader.read_run_inputs(directory, report_name)


def _store(directory):
    return reader.open_snapshot_store(directory, prefix='atlas-view-', category='ui-view-json-and-snapshot')


def _catalogue(store, anchor, configuration):
    definition = anchor['definition']
    initial_time = anchor['native_state_descriptor']['binding']['reference_time_s']
    times = [initial_time] + [step['time_s'] for step in definition['schedule']]
    entries, products, missing = [], {}, False
    for index, value in enumerate(times):
        key = _hash(dict(schema='atlas.w12-column-checkpoint.v1', plan_id=anchor['plan_id'], index=index))
        marker = store.metadata(key)
        if marker is None:
            missing = True
            entries.append(dict(output_index=index, time_s=value, availability='missing', product_id=None))
            continue
        if missing:
            raise reader.ReadError('INCOMPLETE_RESULT', 'The saved checkpoint prefix has a gap.')
        product = store.metadata(marker['product_id'])
        if product is None:
            raise reader.ReadError('INCOMPLETE_RESULT', 'A saved output lacks its complete native record.')
        entries.append(dict(output_index=index, time_s=value, availability='committed', product_id=product['product_id']))
        products[index] = (product, marker)
    if anchor['output_index'] not in products:
        raise reader.ReadError('INCOMPLETE_RESULT', 'The nominated report has no matching native completed output.')
    catalogue = dict(plan_id=anchor['plan_id'], context=anchor['context'], epoch_id=anchor['epoch_id'],
        source_status=anchor['source_status'], source_cells=configuration['cells'], times=entries,
        fields=list(FIELDS), supported_views=['column-section'],
        time_semantics='Declared native seconds in the identified epoch; no interpolation.',
        verification='Completed marker metadata and product records read; selected payload arrays, native state '
                     'and observed commit marker read on selection (store checksums guard payloads; saved build '
                     'labels are compared by equality only).')
    catalogue['catalogue_id'] = _hash(catalogue)
    return catalogue, products


def read_view(directory, report_name='run-00001.json', *, action='catalogue',
              output_index=None, field='void_ratio', cell_start=0, cell_stop=None,
              expected_plan_id=None):
    if action not in {'catalogue', 'section'} or field not in FIELDS:
        raise reader.ReadError('INVALID_SELECTION', 'Select a supported view action and field.')
    if (output_index is not None and (type(output_index) is not int or not 0 <= output_index <= 2)
            or type(cell_start) is not int or cell_start < 0
            or cell_stop is not None and (type(cell_stop) is not int or cell_stop <= cell_start)
            or expected_plan_id is not None and not reader.is_sha256(expected_plan_id)):
        raise reader.ReadError('INVALID_SELECTION', 'The saved time, cell interval or plan selector is invalid.')
    started = time.perf_counter()
    directory, configuration, anchor = _inputs(directory, report_name)
    from atlas_tectonics.integration.reuse import ExecutionContext
    with _store(directory) as (store, budget):
        catalogue, products = _catalogue(store, anchor, configuration)
        if expected_plan_id is not None and expected_plan_id != catalogue['plan_id']:
            raise reader.ReadError('CONTEXT_MISMATCH', 'The selected source plan changed; reload its catalogue.')
        answer = dict(schema=SCHEMA, status='ok', capabilities=dict(CAPABILITIES), catalogue=catalogue)
        if action == 'section':
            index = anchor['output_index'] if output_index is None else output_index
            if index not in products:
                raise reader.ReadError('MISSING_OUTPUT', 'That declared output has not been saved; no simulation was started.')
            if cell_start >= configuration['cells'] or cell_stop is not None and cell_stop > configuration['cells']:
                raise reader.ReadError('INVALID_SELECTION', 'The selected cells are outside the native strip.')
            product, marker = products[index]
            from tectonics.tools.report.w12_section_geometry import build_section
            with ExecutionContext() as execution:
                native = reader._result(store, product, configuration, budget,
                                        execution_id=execution.identity, marker=marker)
            geometry = build_section(native, field=field, cell_start=cell_start, cell_stop=cell_stop)
            answer['view'] = dict(output_index=index, time_s=native['time_s'], epoch_id=native['epoch_id'],
                product_id=native['product_id'], native_state_id=native['native_state_id'],
                geometry=geometry, explanation=native['explanation'],
                provenance=native['provenance'])
            answer['view']['view_id'] = _hash(dict(product_id=native['product_id'],
                selection=geometry['selection'], field=field))
    answer['provenance'] = dict(read_only=True, simulation_run=False,
        store_access='one mode=ro snapshot; temporary copy removed after decoding',
        read_seconds=time.perf_counter()-started,
        peak_accounted_bytes=budget.statistics()['peak_reserved_bytes'],
        selected_output_full_verification=action == 'section',
        loading='Metadata/markers for three declared times; on section selection (reported via '
                'selected_output_full_verification for schema compatibility), reads the selected payload '
                'arrays, W03 native state and observed commit marker (store checksums guard payloads); '
                'only selected field/cells returned.')
    if len(json.dumps(answer, allow_nan=False).encode()) > reader.MAX_RESPONSE:
        raise reader.ReadError('OUTPUT_LIMIT', 'The selected view exceeds its response limit.')
    return answer


def response(directory=None, report_name='run-00001.json', *, root=None, job_id=None, **selection):
    try:
        lock = nullcontext()
        if root is not None:
            if directory is not None or job_id is None:
                raise reader.ReadError('INVALID_SELECTION', 'Choose one configured result source.')
            import tectonics.tools.run.tectonics_job as jobs
            _, job = jobs._paths(root, job_id)
            lock = jobs._lock(job/'worker.lock')
        elif directory is None or job_id is not None:
            raise reader.ReadError('INVALID_SELECTION', 'A configured result source is required.')
        with lock:
            if root is not None:
                jobs._request(job)
                state = jobs._state(job)
                if state['report'] is None:
                    raise reader.ReadError('MISSING_OUTPUT', 'This job has no saved report to inspect.')
                directory, report_name = job/'run', state['report']
            return read_view(directory, report_name, **selection)
    except reader.ReadError as exc:
        code, message = exc.code, str(exc)
    except FileNotFoundError:
        code, message = 'MISSING_INPUT', 'A configured saved input is missing.'
    except (ImportError, ModuleNotFoundError):
        code, message = 'DEPENDENCY_UNAVAILABLE', 'A required view dependency is unavailable.'
    except sqlite3.Error:
        code, message = 'INVALID_STORE', 'The saved native store could not be read safely.'
    except OSError:
        code, message = 'READ_FAILED', 'The configured local result could not be read.'
    except Exception as exc:
        import tectonics.tools.run.tectonics_job as jobs
        if isinstance(exc, jobs.JobError):
            code, message = exc.code, str(exc)
        else:
            code, message = 'VERIFICATION_FAILED', 'Saved metadata, geometry or native dependencies failed verification; no view was produced.'
    return dict(schema=SCHEMA, status='error', error=dict(code=code, message=message))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('catalogue', 'section'))
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument('--directory', type=Path)
    source.add_argument('--root', type=Path)
    parser.add_argument('--job-id')
    parser.add_argument('--report', default='run-00001.json')
    parser.add_argument('--output-index', type=int)
    parser.add_argument('--field', default='void_ratio', choices=FIELDS)
    parser.add_argument('--cell-start', type=int, default=0)
    parser.add_argument('--cell-stop', type=int)
    parser.add_argument('--expected-plan-id')
    args = parser.parse_args()
    answer = response(args.directory, args.report, root=args.root, job_id=args.job_id,
        action=args.action, output_index=args.output_index, field=args.field,
        cell_start=args.cell_start, cell_stop=args.cell_stop, expected_plan_id=args.expected_plan_id)
    print(json.dumps(answer, allow_nan=False, separators=(',', ':')))
    return 0 if answer['status'] == 'ok' else 2


if __name__ == '__main__':
    raise SystemExit(main())
