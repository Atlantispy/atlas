"""Prepare central save paths before a new IV chain configuration is frozen."""
from hashlib import sha256
import json
import os
from tempfile import NamedTemporaryFile
from pathlib import Path
from uuid import uuid4

from atlas_shared.execution import save_points
from atlas_shared.execution.run_layout import module_directory, new_attempt
from atlas_shared.execution.world_spec import validate_world_spec
from runs import iv1_chain as chain


def write_binding(path, value):
    raw = json.dumps(value, indent=1, sort_keys=True, allow_nan=False).encode() + b'\n'
    # Concurrent prepares for the same initial attempt may reuse identical bytes.
    # Link a finished sibling file exclusively so readers never see a partial binding.
    with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        temp = Path(stream.name)
        try:
            stream.write(raw)
            stream.close()
            try:
                os.link(temp, path)
            except FileExistsError:
                if path.read_bytes() != raw:
                    raise ValueError('the selected run already has a different frozen configuration')
        finally:
            stream.close()
            temp.unlink(missing_ok=True)
    return {'path': str(path), 'sha256': sha256(raw).hexdigest()}


def prepare(config_path, config_pin, save_root, run_id=None):
    config, _ = chain.load_config(config_path, config_pin)
    binding = config['profile']
    profile, _ = chain.read_json(binding['path'], binding['sha256'])
    validate_world_spec(profile.get('world'))
    continuing = config['resume_from'] is not None or config['continuation'] or 'adopted_interval_one_sha256' in config
    if continuing and run_id is None:
        raise ValueError('select the existing run ID to resume')
    run_id = uuid4().hex[:12] if run_id is None else run_id
    module = module_directory(save_root, run_id, 'tectonics')
    if continuing:
        recorded = save_points.save_root(profile)
        config.pop('save_root', None)
        # #126: the same run (its run ID and module folder) shared or moved to this save folder; another run's
        # profile is left as written, for the ownership test below to refuse
        if (not chain.same_path(recorded, module) and
                [os.path.normcase(part) for part in Path(recorded).parts[-2:]] ==
                [os.path.normcase(part) for part in module.parts[-2:]]):
            profile, config['save_root'] = save_points.relocate_profile(profile, recorded, str(module), config['package']['root']), str(module)
        queries = Path(profile['workspace']) / profile['completed_query_directory']
        if (Path(profile['output_directory']) != module / 'outputs' or Path(profile['store_directory']) != module / 'store'
                or queries != module / 'queries'):
            raise ValueError('the selected run does not own this continuation profile')
        if config['resume_from'] is not None:
            journal = Path(config['resume_from']['path']).resolve()
            if (not journal.is_file() or journal.name != 'CHAIN-JOURNAL.json' or journal.parent.name != 'journal'
                    or journal.parent.parent.parent != (module / 'attempts').resolve()):
                raise ValueError('the resume journal belongs to another run or attempt layout')
        if not module.is_dir():
            raise ValueError('the selected run is missing')
        attempt = new_attempt(module)
    else:
        module.mkdir(parents=True, exist_ok=True)
        if any(item.name != 'attempts' for item in module.iterdir()):
            raise ValueError('the selected run already has tectonics data')
        attempts = module / 'attempts'
        attempts.mkdir(exist_ok=True)
        previous = set(attempts.iterdir())
        successors = {prior: attempts / sha256(prior.name.encode()).hexdigest()[:12] for prior in previous}
        roots = previous.difference(successors.values())
        if previous and len(roots) != 1:
            raise ValueError('the selected run has ambiguous pre-journal attempts')
        attempt = roots.pop() if roots else attempts / 'initial'
        while attempt in previous:
            prior = attempt
            previous.remove(prior)
            if not prior.is_dir() or (prior / 'journal').exists():
                raise ValueError('the selected run already has a journal or an unknown attempt')
            process = prior / 'process'
            if process.exists():
                result = process / 'result.json'
                if not result.is_file():
                    raise ValueError('the previous process has no final result')
                receipt = json.loads(result.read_bytes())
                state = receipt.get('process') if type(receipt) is dict else None
                if type(state) is not dict:
                    raise ValueError('the previous process receipt lacks finality')
                if (state.get('tree_final') is not True or state.get('outcome') != 'failed'
                        or type(state.get('active_members')) is not int or state['active_members'] != 0):
                    raise ValueError('the previous process is not a final failed attempt')
                attempt = successors[prior]
            else:
                attempt = prior
                break
        if previous:
            raise ValueError('the selected run has unrelated attempts')
        attempt.mkdir(exist_ok=True)

    if not continuing:
        queries = module / 'queries'
        workspace = Path(profile['workspace'])
        query_name = queries.relative_to(workspace).as_posix() if queries.is_relative_to(workspace) else str(queries)
        profile.update(output_directory=str(module / 'outputs'), store_directory=str(module / 'store'),
                       completed_query_directory=query_name)
        config['profile'] = write_binding(attempt / 'profile.json', profile)
    config['journal_directory'] = str(attempt / 'journal')
    chain.carry_scripts(config, attempt / 'carried-scripts', module)      # #126: a moved save holds its pinned scripts
    issued = write_binding(attempt / 'CHAIN-CONFIG.json', config)
    return {'run_id': run_id, 'run_directory': str(module.parent), 'config': issued,
            'journal': str(attempt / 'journal' / 'CHAIN-JOURNAL.json'),
            'tracked_run_directory': str(attempt / 'process')}
