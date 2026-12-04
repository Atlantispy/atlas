"""Prepare central save paths before a new IV chain configuration is frozen."""
from hashlib import sha256
import json
from pathlib import Path
from uuid import uuid4

from atlas_shared.execution.run_layout import module_directory, new_attempt
from runs import iv1_chain as chain


def write_binding(path, value):
    raw = json.dumps(value, indent=1, sort_keys=True, allow_nan=False).encode() + b'\n'
    with path.open('xb') as stream:
        stream.write(raw)
    return {'path': str(path), 'sha256': sha256(raw).hexdigest()}


def prepare(config_path, config_pin, save_root, run_id=None):
    config, _ = chain.load_config(config_path, config_pin)
    binding = config['profile']
    profile, _ = chain.read_json(binding['path'], binding['sha256'])
    continuing = config['resume_from'] is not None or config['continuation'] or 'adopted_interval_one_sha256' in config
    if continuing and run_id is None:
        raise ValueError('select the existing run ID to resume')
    run_id = uuid4().hex[:12] if run_id is None else run_id
    module = module_directory(save_root, run_id, 'tectonics')
    if continuing:
        queries = Path(profile['workspace']) / profile['completed_query_directory']
        if (Path(profile['output_directory']) != module / 'outputs' or Path(profile['store_directory']) != module / 'store'
                or queries != module / 'queries'):
            raise ValueError('the selected run does not own this continuation profile')
        if not module.is_dir():
            raise ValueError('the selected run is missing')
    else:
        try:
            module.mkdir(parents=True, exist_ok=False)
        except FileExistsError as error:
            raise ValueError(f'run {run_id} already has tectonics data; use a continuation configuration or a new run ID') from error

    attempt = new_attempt(module)
    if not continuing:
        queries = module / 'queries'
        workspace = Path(profile['workspace'])
        query_name = queries.relative_to(workspace).as_posix() if queries.is_relative_to(workspace) else str(queries)
        profile.update(output_directory=str(module / 'outputs'), store_directory=str(module / 'store'),
                       completed_query_directory=query_name)
        config['profile'] = write_binding(attempt / 'profile.json', profile)
    config['journal_directory'] = str(attempt / 'journal')
    issued = write_binding(attempt / 'CHAIN-CONFIG.json', config)
    return {'run_id': run_id, 'run_directory': str(module.parent), 'config': issued,
            'journal': str(attempt / 'journal' / 'CHAIN-JOURNAL.json'),
            'tracked_run_directory': str(attempt / 'process')}
