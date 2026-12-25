"""Bounded read-only summary of a completed interval result; no simulation, no restart.

SPDX-License-Identifier: AGPL-3.0-only

    export --store-directory DIR --out FILE   write the summary of the newest adopted interval
    read --file FILE                          check and print a summary someone sent

The summary file is all a recipient needs: it carries no engine, store, heat or query
record. Its schema string alone decides whether it can be read; the exporter's version in
it is provenance and is never compared. Continuing a run from someone else's result is a
different, stricter route and is not offered here.

This is a checkout tool, as the W12 bridge it reuses is: export reads the store with this
checkout's engine, not with whichever engine produced the store. The producer's own
identities are copied from its records.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import sys

if __package__:
    from . import read_tectonics as bridge  # noqa: E402  the W12 bridge's path, JSON and error handling
else:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import read_tectonics as bridge  # noqa: E402  the W12 bridge's path, JSON and error handling

SCHEMA = 'atlas.interval-result-summary.v1'
MAX_SUMMARY = 64 << 10
PROVENANCE = ('exporter_version', 'workflow_id', 'state_id', 'producer_identity', 'runtime_identity',
              'catalog_sha256')
KEYS = {'schema', 'interval', 'time_s', 'duration_s', 'plate_angular_velocity_rad_s', 'temperature_k',
        'counts', 'provenance', 'content_sha256'}


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def _sealed(summary):
    return {**summary, 'content_sha256': hashlib.sha256(_canonical(summary)).hexdigest()}


def _heat(heat):
    low, high, mean = float(heat.min()), float(heat.max()), float(heat.mean())
    if _number(mean):
        mean = min(max(mean, low), high)                                # a rounded mean stays in range
    return {'cells': int(heat.size), 'minimum': low, 'maximum': high, 'mean': mean}


def _number(value):
    return type(value) in (int, float) and value == value and abs(value) != float('inf')


def checked(summary):
    """The summary, or ReadError: exact keys, plain finite numbers, and the file's own digest."""
    def need(ok, message):
        if not ok:
            raise bridge.ReadError('INVALID_SUMMARY', message)
    need(type(summary) is dict and summary.get('schema') == SCHEMA,
         'This file is not an interval result summary this Atlas can read.')
    need(set(summary) == KEYS, 'The summary has missing or unknown fields.')
    body = {key: value for key, value in summary.items() if key != 'content_sha256'}
    need(summary['content_sha256'] == hashlib.sha256(_canonical(body)).hexdigest(),
         'The summary was changed or damaged after it was written.')
    need(type(summary['interval']) is int and summary['interval'] >= 0, 'The interval number is not valid.')
    need(_number(summary['time_s']) and _number(summary['duration_s']), 'The times are not valid.')
    rows = summary['plate_angular_velocity_rad_s']
    need(type(rows) is list and 0 < len(rows) <= 64
         and all(type(row) is list and len(row) == 3 and all(map(_number, row)) for row in rows),
         'The plate angular velocities are not valid.')
    heat = summary['temperature_k']
    need(type(heat) is dict and set(heat) == {'cells', 'minimum', 'maximum', 'mean'}
         and type(heat['cells']) is int and heat['cells'] > 0
         and all(_number(heat[key]) for key in ('minimum', 'maximum', 'mean'))
         and heat['minimum'] <= heat['mean'] <= heat['maximum'], 'The temperature summary is not valid.')
    counts = summary['counts']
    need(type(counts) is dict and set(counts) == {'plates', 'network_vertices', 'arrays', 'array_bytes'}
         and all(type(value) is int and value >= 0 for value in counts.values())
         and counts['plates'] == len(rows), 'The counts are not valid.')
    provenance = summary['provenance']
    need(type(provenance) is dict and set(provenance) == set(PROVENANCE)
         and all(type(value) is str and len(value) <= 128 for value in provenance.values()),
         'The provenance is not valid.')
    return summary


def export(store_directory):
    """Summary of the newest adopted interval in a completed store folder. Opens nothing for writing."""
    directory = bridge._path(store_directory, directory=True)
    catalog_path = bridge._path(directory/'interval-catalog.json')
    import atlas_tectonics           # first: a plain checkout finds atlas_shared through it
    from atlas_shared.execution.budgets import MemoryLimitError
    from atlas_shared.machine.resources_gate import ResourcesRefused
    from atlas_tectonics._private.codecs.compact_restart_store import CompactRestartStore
    from atlas_tectonics._private.integration import run_fresh_interval as fresh
    from atlas_tectonics._private.integration.run_prepared_restart import new_retained_scope
    from atlas_tectonics.integration.resources import is_sha256, machine_budget
    try:
        scope = new_retained_scope(machine_budget(None))
    except ResourcesRefused as error:
        raise bridge.ReadError('INVALID_SETTING', str(error)) from error
    except MemoryLimitError as error:
        raise bridge.ReadError('RESOURCE_LIMIT', str(error)) from error
    try:
        with CompactRestartStore.open_catalog(catalog_path, scope=scope) as store:
            interval = store.store_set.head.interval
            if interval < 1:
                # shortcut: Root's record has another shape and no advance; add it when a reader wants Root alone
                raise bridge.ReadError('NO_INTERVAL', 'This store holds only the starting state; no interval has finished.')
            # The adoption record names the exact runner record and catalogue it accepted; the chain's own reader checks both.
            try:
                adopted = fresh.read_record(bridge._path(fresh.adopted_path(directory, interval)),
                                            schema=fresh.ADOPTED_SCHEMA)
                if not is_sha256(adopted.get('runner_record_sha256')):           # read_record reads unpinned when given None
                    raise bridge.ReadError('NOT_ADOPTED', 'The adoption record names no runner record.')
                runner = fresh.read_record(bridge._path(fresh.runner_record_path(directory, interval)),
                                           schema=fresh.RUNNER_RECORD_SCHEMA,
                                           expected_sha256=adopted['runner_record_sha256'])
            except fresh.FreshRefused as error:
                raise bridge.ReadError('NOT_ADOPTED', 'The adoption or runner record is not the one the run wrote.') from error
            endpoint = runner['advanced_endpoint']
            catalog_sha256 = store.store_set.catalog_digest
            if (adopted['status'] != fresh.ADOPTED_STATUS or adopted['interval'] != interval
                    or runner['interval'] != interval or adopted['catalog_digest'] != catalog_sha256):
                raise bridge.ReadError('NOT_ADOPTED', 'The newest interval is not the one its adoption record accepted.')
            key = endpoint['head']
            metadata, arrays = store.metadata(key), store.get(key)
    except MemoryLimitError as error:
        raise bridge.ReadError('RESOURCE_LIMIT', 'The store needs more memory than the export may use: free memory '
                               'less the reserve (or what ATLAS_RESOURCES allows when set), or 256 MiB where psutil '
                               'is not installed.') from error
    finally:
        scope.close()                                                    # the store closes only its own share
    if arrays is None:
        raise bridge.ReadError('MISSING_INPUT', 'The store does not hold the recorded end state.')
    omega = arrays['certification-force:omega_rad_s']                   # one row per plate, the run's plate order
    heat = arrays['spatial-audit:joined-heat:temperature_k']            # one value per thermal cell
    return checked(_sealed({
        'schema': SCHEMA, 'interval': interval, 'time_s': float(endpoint['time_s']),
        'duration_s': float(metadata['advance']['duration_s']),
        'plate_angular_velocity_rad_s': [[float(value) for value in row] for row in omega],
        'temperature_k': _heat(heat),
        'counts': {'plates': int(omega.shape[0]),
                   'network_vertices': int(arrays['differential-network:sphere.vertex_home'].size),
                   'arrays': len(arrays), 'array_bytes': int(sum(value.nbytes for value in arrays.values()))},
        'provenance': {'exporter_version': atlas_tectonics.__version__, 'workflow_id': runner['workflow_id'],
                       'state_id': endpoint['state_id'], 'producer_identity': runner['producer_identity'],
                       'runtime_identity': runner['runtime_identity'], 'catalog_sha256': catalog_sha256}}))


def read(path):
    return checked(bridge._read_json(path, MAX_SUMMARY))


def response(action):
    try:
        return {'schema': SCHEMA, 'status': 'ok', 'summary': action()}
    except bridge.ReadError as error:
        code, message = error.code, str(error)
    except ImportError:
        code, message = 'DEPENDENCY_UNAVAILABLE', 'The Atlas engine needed to read a store is unavailable.'
    except FileExistsError:
        code, message = 'OUTPUT_EXISTS', 'The output file already exists; it was not replaced.'
    except FileNotFoundError:
        code, message = 'MISSING_INPUT', 'A required file is missing; an interval must be adopted before export.'
    except (json.JSONDecodeError, UnicodeError, RecursionError, KeyError, TypeError, ValueError, OverflowError):
        code, message = 'INVALID_INPUT', 'The input has an invalid format.'
    except OSError:
        code, message = 'READ_FAILED', 'The input could not be read.'
    except Exception as error:
        from atlas_tectonics._validation import TectonicsError
        from atlas_tectonics.codecs.storage import StoreError
        if not isinstance(error, (TectonicsError, StoreError)):
            raise
        code, message = 'VERIFICATION_FAILED', 'The store or its records failed verification; nothing was exported.'
    return {'schema': SCHEMA, 'status': 'error', 'error': {'code': code, 'message': message}}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest='command', required=True)
    command = commands.add_parser('export')
    command.add_argument('--store-directory', required=True, type=Path)
    command.add_argument('--out', required=True, type=Path)
    commands.add_parser('read').add_argument('--file', required=True, type=Path)
    args = parser.parse_args(argv)
    if args.command == 'read':
        value = response(lambda: read(args.file))
    else:
        def write():
            if not args.out.parent.is_dir():                             # before the store is read
                raise bridge.ReadError('MISSING_OUTPUT_FOLDER', 'The folder for the output file does not exist.')
            summary = export(args.store_directory)
            with args.out.open('xb') as stream:                          # never replaces an existing file
                stream.write(_canonical(summary))
            return summary
        value = response(write)
    print(json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(',', ':')))
    return 0 if value['status'] == 'ok' else 2


if __name__ == '__main__':
    raise SystemExit(main())
