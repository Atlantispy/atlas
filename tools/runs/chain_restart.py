"""Stage and optionally launch an in-place diagnostic IV chain restart.

Standard-library wrapper reusing iv1_chain's pinning, inventory, tree-digest,
and release checks alongside interval_admission / catalog / directory locks.
"""
from __future__ import annotations

import argparse
import codecs
import copy
import importlib.util
import difflib
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import sysconfig
import tomllib

_TOOLS = Path(__file__).resolve().parents[1]
_SHARED = Path(__file__).resolve().parents[2] / 'shared' / 'src'
for _entry in (str(_TOOLS), str(_SHARED)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from atlas_shared.execution import save_points as SP  # noqa: E402
from atlas_shared.execution.run_layout import new_attempt  # noqa: E402
from runs import iv1_chain as chain  # noqa: E402

_DEFAULT_CHECKOUT = Path(__file__).resolve().parents[2] / 'tectonics' / 'src'     # this checkout's package
UPGRADE = chain.UPGRADE
KEEPS_FAMILIES = ('queries', 'enclosure', 'heat_faces', 'measurements')
KEPT_BY_DEFAULT = chain.KEPT_BY_DEFAULT      # #91 Slice 2c: a family the keeps leave out is kept


class RestartRefused(ValueError):
    """Fail-closed preparation refusal returned as structured JSON."""


def _require(condition, message):
    if not condition:
        raise RestartRefused(message)


def _canonical_json_bytes(value):
    return (json.dumps(value, indent=1, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')


def _write_json_exclusive(path, value):
    raw = _canonical_json_bytes(value)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as stream:
        stream.write(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}


def _parse_json_mapping(raw_or_path, label):
    if isinstance(raw_or_path, (str, Path)):
        raw = str(raw_or_path)
        if raw.lstrip().startswith('{'):
            try:
                data = json.loads(raw)
            except ValueError as error:
                raise RestartRefused(f'invalid {label} JSON: {error}') from error
        else:
            path = Path(raw)
            _require(path.is_file(), f'{label} JSON file not found: {path}')
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError) as error:
                raise RestartRefused(f'unreadable {label} JSON file {path}: {error}') from error
    elif isinstance(raw_or_path, dict):
        data = raw_or_path
    else:
        raise RestartRefused(f'{label} must be a mapping, JSON string, or file path')
    _require(isinstance(data, dict), f'{label} must decode to a JSON object')
    return data


def _keeps_config(config, keeps, parsed, pkg_change):
    """#91 Slice 2c: only the families the keeps name change the staged config; the rest keep the template's settings.
    Across a package change the record's own families decide the queries and the heat. Without one, the single
    keep_query_leftovers covers both, so naming them differently is refused."""
    named = set(_parse_json_mapping(keeps, 'keeps')) if keeps is not None else set()
    if 'measurements' in named or pkg_change is not None and pkg_change.get('mode') == UPGRADE:
        config['takes_resumed_measurements'] = parsed['measurements'][0]     # an upgrade discards unless asked
    if pkg_change is None and named & {'queries', 'enclosure', 'heat_faces'}:
        values = {parsed['queries'][0], parsed['heat_faces'][0]}     # an omitted one is kept
        _require(len(values) == 1, 'without a package change the query leftovers and the completed heat share '
                 'keep_query_leftovers: name them alike')
        config['keep_query_leftovers'] = values.pop()


def _effective_kept_saves(config, effective_pkg_change, *, continuation=False):
    """Families the staged settings ask to keep, regardless of which saves can be restored."""
    takes_meas = not continuation and config.get('takes_resumed_measurements', False)
    if type(effective_pkg_change) is not dict:
        keep_leftovers = config.get('keep_query_leftovers', True)
        return [f for f in KEEPS_FAMILIES if (takes_meas if f == 'measurements' else keep_leftovers)]
    return [f for f in KEEPS_FAMILIES
            if (f != 'measurements' or takes_meas) and effective_pkg_change.get(f'keeps_{f}', True)]


def _parse_keeps(keeps, *, default_keep=True):
    """``default_keep`` False (an upgrade to another build): a family left out is discarded."""
    normalized = {family: (True, KEPT_BY_DEFAULT) if default_keep else (False, None) for family in KEEPS_FAMILIES}
    if keeps is None:
        return normalized
    data = _parse_json_mapping(keeps, 'keeps')
    unknown = sorted(set(data) - set(KEEPS_FAMILIES))
    _require(not unknown, f'unknown keeps family name(s): {unknown}')
    for family, value in data.items():
        if isinstance(value, (list, tuple)) and len(value) == 2:
            flag, reason = value
        elif isinstance(value, dict) and set(value) <= {'keep', 'reason'} and 'keep' in value:
            flag, reason = value['keep'], value.get('reason')
        else:
            raise RestartRefused(f'keeps[{family!r}] must be [bool, reason_or_null]')
        _require(type(flag) is bool, f'keeps[{family!r}] flag must be true or false')
        if flag:
            _require(isinstance(reason, str) and bool(reason.strip()),
                     f'keeps[{family!r}] true requires a non-empty reason')
            normalized[family] = (True, reason.strip())
        else:
            normalized[family] = (False, None)
    _require(normalized['queries'][0] == normalized['enclosure'][0],
             'keeps queries and enclosure share the query store: keep both or discard both')
    return normalized


def _validate_booking_entry(stage, value):
    _require(isinstance(value, dict) and set(value) == {'bytes', 'basis'},
             f'booking for {stage!r} must hold exactly bytes and basis')
    _require(type(value['bytes']) is int and not isinstance(value['bytes'], bool) and value['bytes'] > 0
             and isinstance(value['basis'], str) and bool(value['basis']) and not value['basis'].startswith('-'),
             f'booking for {stage!r} is not a positive integer with a basis')
    return {'bytes': value['bytes'], 'basis': value['basis']}


def _bookings_from_steps(earlier, source_k):
    extracted = {}
    steps = earlier.get('steps', ())
    for k in range(source_k + 1):
        mode = chain.stage_name(k)
        for stage, idx in ((mode, k * 4), (f'reader-{mode}', k * 4 + 1)):
            argv = steps[idx].get('argv') if idx < len(steps) else None
            if not isinstance(argv, list):
                continue
            try:
                b_idx = argv.index('--booking-bytes') + 1
                basis_idx = argv.index('--booking-basis') + 1
                extracted[stage] = _validate_booking_entry(stage, {
                    'bytes': int(argv[b_idx]),
                    'basis': argv[basis_idx],
                })
            except (ValueError, IndexError, RestartRefused):
                continue
    return extracted


def _saved_attempts(earlier, profile, written_at, *, verify=False):
    """The output folders of the run in this save (#145): the live one, then those its journals record as set aside or
    parked by a restart. ``profile`` names the save where it now is, ``written_at`` where it was first written if elsewhere; an
    earlier journal that is not in the save ends the search."""
    save, attempts, seen, spellings = SP.save_root(profile), [], set(), set()

    def add(path):
        if path in spellings:
            return
        spellings.add(path)
        key = chain._norm_path(path)
        if key not in seen:
            seen.add(key)
            attempts.append(path)

    add(Path(profile['output_directory']))
    for doc in chain.journal_history(earlier, save, SP, written_at, verify=verify):
        leftovers = chain.member(doc, 'resume', 'leftovers') or {}
        if leftovers.get('moved'):
            add(Path(leftovers['aside'], 'attempt'))
        mixed = chain.member(doc, 'resume', 'mixed') or {}
        archive = mixed.get('archive')
        if archive:
            add(Path(archive, 'attempt'))
            add(Path(archive, 'trailing', 'attempt'))
        for aside in mixed.get('reopen_asides') or ():
            add(Path(aside, 'trailing', 'attempt'))
    return attempts


def _saved_peak_booking(attempts, save, k, kind):
    """A new stage's booking from interval k's guard records in ``attempts``, or None where they hold no peak (#145):
    the main process's highest, since a run whose workers do not fit drops them."""
    record = Path(chain.folder(kind, chain.stage_name(k)), 'run.guard.json' if kind == 'run' else 'reopen.guard.json')
    found = []
    for path in (attempt/record for attempt in attempts):
        if os.path.lexists(path):
            peak = chain.member(chain.load_json(chain.ordinary_file(path, save)), 'sampled_peak_bytes', 'parent_rss')
            if type(peak) is int and peak > 0:
                found.append((peak, str(path)))
    if not found:
        return None
    peak, path = max(found)
    return {'bytes': peak, 'basis': f'highest main-process memory of interval {k}: {path}'}


def _resolve_continuation_bookings(earlier, journal_path, home, profile, written_at, template, bookings_arg, source_k,
                                   target_n, *, verify=False):
    tmpl_bookings = template.get('bookings')
    _require(isinstance(tmpl_bookings, dict), 'config template lacks a bookings mapping')
    override = _parse_json_mapping(bookings_arg, 'bookings') if bookings_arg is not None else {}
    preserved_stages = chain.booking_stages(source_k)
    target_stages = chain.booking_stages(target_n)
    target_set = set(target_stages)
    unknown = sorted(set(override) - target_set)
    _require(not unknown, f'unknown booking stage(s): {unknown}')
    sibling_cfg = chain.pinned_sibling_config(earlier, journal_path, home)
    sibling_bookings = sibling_cfg.get('bookings') if isinstance(sibling_cfg, dict) and isinstance(sibling_cfg.get('bookings'), dict) else {}
    step_bookings = _bookings_from_steps(earlier, source_k)
    resolved = {}
    for stage in preserved_stages:
        if stage in sibling_bookings:
            raw = sibling_bookings[stage]
        elif stage in step_bookings:
            raw = step_bookings[stage]
        else:
            _require(stage in tmpl_bookings, f'missing booking for preserved stage {stage!r}')
            raw = tmpl_bookings[stage]
        resolved[stage] = _validate_booking_entry(stage, raw)
        if stage in override:
            _require(_validate_booking_entry(stage, override[stage]) == resolved[stage],
                     f'continuation cannot modify preserved stage {stage!r} booking')
    kinds = {stage: 'reader' if stage.startswith('reader-') else 'run' for stage in target_stages if stage not in resolved}
    needed = {kind for stage, kind in kinds.items() if stage not in override}
    attempts = _saved_attempts(earlier, profile, written_at, verify=verify) if needed else ()
    saved = {kind: _saved_peak_booking(attempts, SP.save_root(profile), source_k, kind) for kind in needed}
    for stage, kind in kinds.items():
        if stage in override:
            raw = override[stage]
        elif saved[kind]:
            raw = saved[kind]
        elif stage in tmpl_bookings:
            raw = tmpl_bookings[stage]
        else:
            raise RestartRefused(f'continuation requires booking for stage {stage!r}')
        resolved[stage] = _validate_booking_entry(stage, raw)
    return resolved


def _parse_readers(readers):
    if readers is None:
        return None
    if isinstance(readers, str):
        items = [readers]
    elif isinstance(readers, (list, tuple)) and all(isinstance(item, str) for item in readers):
        items = list(readers)
    else:
        raise RestartRefused('readers must be a non-empty list of non-empty strings')
    parts = [part.strip() for item in items for part in item.split(',')]
    _require(bool(parts) and all(bool(part) for part in parts),
             'readers must be a non-empty list of non-empty strings')
    return list(dict.fromkeys(parts))


def _unified_diff_bytes(rel_path, old_bytes, new_bytes, *, old_sha=None, new_sha=None):
    try:
        old_lines = old_bytes.decode('utf-8').splitlines() if old_bytes else []
        new_lines = new_bytes.decode('utf-8').splitlines() if new_bytes else []
    except UnicodeDecodeError:
        text = (
            f'--- a/{rel_path}\n'
            f'+++ b/{rel_path}\n'
            f'Binary files differ: old={old_sha} ({len(old_bytes)} B), new={new_sha} ({len(new_bytes)} B)\n'
        )
        return text.encode('utf-8')
    diff_lines = list(difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f'a/{rel_path}' if old_sha is not None else '/dev/null',
        tofile=f'b/{rel_path}' if new_sha is not None else '/dev/null',
        lineterm='',
    ))
    if not diff_lines:
        diff_lines = [f'--- a/{rel_path}', f'+++ b/{rel_path}', f'@@ -0,0 +0,0 @@ sha256 {old_sha} -> {new_sha}']
    return ('\n'.join(diff_lines) + '\n').replace('\r\n', '\n').replace('\r', '\n').encode('utf-8')


def prepare_package_change(
    *,
    package_root,
    earlier_tree_sha256,
    earlier_profile,
    earliest_affected_step,
    staging_dir,
    earlier_package_root=None,
    keeps=None,
    reader_files_only=False,
    package_tree=None,
):
    """Build mechanical P-1 package_change metadata, old copies, and unified diffs.

    ``package_tree``: the caller's chain.tree_digest(package_root), when it has just taken one."""
    parsed_keeps = keeps or _parse_keeps(None)          # both entry points pass their parsed keeps

    pkg_root = Path(os.path.abspath(package_root))
    now_digest, _, _, now_members = package_tree or chain.tree_digest(pkg_root)
    if now_digest == earlier_tree_sha256:
        return None

    _require(earlier_package_root is not None, 'package tree changed: earlier_package_root is required')
    old_root = Path(os.path.abspath(earlier_package_root))
    then_digest, _, _, then_members = chain.tree_digest(old_root)
    _require(then_digest == earlier_tree_sha256,
             'earlier_package_root digest differs from earlier journal package tree_sha256')

    changed = [
        rel for rel in sorted(set(then_members) | set(now_members))
        if then_members.get(rel) != now_members.get(rel)
    ]

    staging_path = Path(os.path.abspath(staging_dir))
    old_copy_root = staging_path / 'old_copy'
    diff_root = staging_path / 'diffs'
    rows = []
    for index, rel in enumerate(changed):
        flat = f'{index:04d}-{Path(rel).name}'            # no package folders: homes sit deep in Windows paths; the row names rel
        old_sha = then_members.get(rel)
        new_sha = now_members.get(rel)
        if old_sha is None:
            old_bytes = b''
            old_copy_path = None
        else:
            old_bytes = (old_root / rel).read_bytes()
            _require(hashlib.sha256(old_bytes).hexdigest() == old_sha,
                     f'earlier package file sha256 mismatch: {old_root / rel}')
            dest = old_copy_root / flat
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(old_bytes)
            old_copy_path = str(dest)
        new_bytes = (pkg_root / rel).read_bytes() if new_sha is not None else b''
        diff_bytes = _unified_diff_bytes(rel, old_bytes, new_bytes, old_sha=old_sha, new_sha=new_sha)
        diff_path = diff_root / f'{flat}.diff'
        diff_path.parent.mkdir(parents=True, exist_ok=True)
        diff_path.write_bytes(diff_bytes)
        rows.append({
            'path': rel,
            'old_sha256': old_sha,
            'new_sha256': new_sha,
            'old_copy': old_copy_path,
            'diff': {'path': str(diff_path), 'sha256': hashlib.sha256(diff_bytes).hexdigest()},
        })

    return {
        'earlier_tree_sha256': earlier_tree_sha256,
        'earlier_profile': {'path': earlier_profile['path'], 'sha256': earlier_profile['sha256']},
        'earliest_affected_step': earliest_affected_step,
        'reader_files_only': reader_files_only,
        'keeps_queries': parsed_keeps['queries'][0],
        'keeps_queries_reason': parsed_keeps['queries'][1],
        'keeps_enclosure': parsed_keeps['enclosure'][0],
        'keeps_enclosure_reason': parsed_keeps['enclosure'][1],
        'keeps_heat_faces': parsed_keeps['heat_faces'][0],
        'keeps_heat_faces_reason': parsed_keeps['heat_faces'][1],
        'keeps_measurements': parsed_keeps['measurements'][0],
        'keeps_measurements_reason': parsed_keeps['measurements'][1],
        'files': rows,
    }


def _resolve_earlier_profile(earlier, journal_path, template, within=None):
    expected_sha = earlier.get('profile_sha256')
    _require(chain.is_sha(expected_sha), 'source journal lacks a valid profile_sha256')
    candidates = []
    for step in earlier.get('steps', ()):
        argv = step.get('argv') if isinstance(step, dict) else None
        if isinstance(argv, list) and '--profile' in argv:
            idx = argv.index('--profile') + 1
            if idx < len(argv) and isinstance(argv[idx], str):
                candidates.append(argv[idx])
    for config_candidate in (journal_path.parent.parent / 'CHAIN-CONFIG.json', journal_path.parent / 'CHAIN-CONFIG.json'):
        if config_candidate.is_file():
            try:
                cfg = json.loads(config_candidate.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                cfg = None
            prof = cfg.get('profile') if isinstance(cfg, dict) else None
            if isinstance(prof, dict) and isinstance(prof.get('path'), str):
                candidates.append(prof['path'])
    tmpl_prof = template.get('profile') if isinstance(template, dict) else None
    if isinstance(tmpl_prof, dict) and isinstance(tmpl_prof.get('path'), str):
        candidates.append(tmpl_prof['path'])

    written_in = {Path(argv[2][len('pycache_prefix='):]).parent for argv in (s.get('argv') for s in earlier.get('steps', ()))
                  if isinstance(argv, list) and len(argv) > 2 and isinstance(argv[2], str)
                  and argv[2].startswith('pycache_prefix=')}
    checkpoint_dirs = {Path(cp['path']).parent for cp in (s.get('checkpoint') for s in earlier.get('steps', ()))
                       if isinstance(cp, dict) and isinstance(cp.get('path'), str)}
    if within is not None:
        # #126: a selected save folder is searched first and, unless its journal shows it was written here (in
        # place), alone: a shared or moved save is never looked for where it used to be
        inner = [str(Path(within).joinpath(*parts[-k:])) for parts in (Path(c).parts for c in candidates)
                 for k in range(1, len(parts))]
        in_place = (any(chain.same_path(d, journal_path.parent) for d in written_in | checkpoint_dirs)
                    or (not checkpoint_dirs and any(
                        chain.inside(p, within)
                        for s in earlier.get('steps', ())
                        if isinstance(s, dict)
                        for p in (
                            *(s.get('outputs') or ()),
                            *(s['argv'][s['argv'].index('--profile') + 1:s['argv'].index('--profile') + 2]
                              if isinstance(s.get('argv'), list) and '--profile' in s['argv'] else ()),
                        )
                        if isinstance(p, str)
                    )))
        if not in_place or earlier.get('save_roots'):   # a moved save's reused steps may name where it was
            candidates = [c for c in candidates if in_place and chain.inside(c, within)]
        candidates = inner + candidates
    seen = set()
    for candidate in candidates:
        resolved = chain._norm_path(candidate)
        if resolved in seen:
            continue
        seen.add(resolved)
        p = Path(os.path.abspath(candidate))
        if p.is_file() and hashlib.sha256(raw := p.read_bytes()).hexdigest() == expected_sha:
            return {'path': str(p), 'sha256': expected_sha}, json.loads(raw, object_pairs_hook=chain._unique)
    raise RestartRefused(f'could not locate earlier profile matching journal sha256 {expected_sha}')


def _saved_frontier(earlier, intervals):
    by_name = {s['step']: s for s in earlier['steps']}
    released = earlier.get('status') in ('RUNNING', 'INTERRUPTED')
    last_entry = earlier['steps'][-1] if earlier['steps'] else None
    frontier = None
    for k in range(intervals + 1):
        for name in chain.interval_steps(k):
            old = by_name.get(name)
            if not chain.passed_in(old):
                frontier = name
                break
            if old.get('accepted') is True or isinstance(old.get('checkpoint'), dict):
                continue
            bare_late = (
                released and 'checkpoint' not in old
                and old is last_entry
                and not (name.endswith('-producer') and f'{name[:-len("-producer")]}-overlap' in by_name)
            )
            if not bare_late:
                frontier = name
                break
        if frontier is not None:
            break
    if frontier is None:
        frontier = chain.interval_steps(intervals)[-1]
    unfinished = earlier.get('unfinished_step')
    if isinstance(unfinished, str) and chain.is_step(unfinished, intervals):
        if chain.step_number(unfinished) < chain.step_number(frontier):
            frontier = unfinished
    return frontier


def _verify_source_settled(check_config, profile, earlier, earlier_sha, trees, copied, upgrade=False):
    if earlier.get('status') in ('RUNNING', 'INTERRUPTED'):
        tree_paths = {k: Path(v) for k, v in trees.items()}
        chain.release_checks(check_config, earlier, earlier_sha, tree_paths, profile, '0' * 64, copied=copied,
                             defer_interpreter_time=upgrade and not copied)
    else:
        identities, _ = chain.recorded_identities(earlier)
        alive = [identity for identity in identities if chain.process_alive(identity)]
        _require(not alive, f'earlier run still has {len(alive)} live process(es)')
    admission, _, _ = chain.load_home_owner(check_config)
    store_dir = Path(trees['store'])
    try:
        with admission.driver_claim(store_dir):
            with admission.admitted((store_dir,)):
                pass
    except Exception as error:
        raise RestartRefused(f'source store admission is busy or requires recovery: {error}') from error
    queries_dir = Path(trees['queries'])
    if queries_dir.is_dir() and (queries_dir / 'owner.lock').exists():
        try:
            with SP.DirectoryLock(queries_dir):
                pass
        except Exception as error:
            raise RestartRefused(f'source queries DirectoryLock is held: {error}') from error
    lock_path = store_dir / 'interval-catalog.json.lock'
    if lock_path.exists():
        try:
            with admission._lock_file(lock_path, True):
                pass
        except Exception as error:
            raise RestartRefused(f'source store publication_lock is busy or invalid: {error}') from error


OWNER = '--trust-owner-runtime'


def _package_layout_supported(pkg_root):
    """A recipient's package folder is a checkout's tectonics/src or a folder of its own named by one .pth: one
    that is the interpreter's shared site-packages holds other packages too, and is refused (a layout limit)."""
    shared = {sysconfig.get_paths().get(name) for name in ('purelib', 'platlib')} - {None}
    _require(not any(chain.same_path(pkg_root, folder) for folder in shared),
             'atlas_tectonics must live in a checkout (tectonics/src) or a dedicated Atlas package directory wired by '
             f'one .pth file, not directly inside site-packages: {pkg_root}')


def _active_package_root(save):
    """The Atlas this Python would import (found, not imported), else this checkout's; never one inside ``save``."""
    spec = importlib.util.find_spec('atlas_tectonics')
    origin = getattr(spec, 'origin', None)
    if isinstance(origin, str) and Path(origin).is_file():
        root = Path(origin).resolve().parents[1]      # resolved, so a linked parent cannot hide a package in the save
        found = Path(os.path.abspath(origin)).parents[1]
        if chain.same_path(found, root):              # the same folder (8.3 spelling only): keep the found spelling
            root = found
    else:
        root = _DEFAULT_CHECKOUT
    _require(not chain.inside(root, save),
             f'this Python finds atlas_tectonics inside the save ({root}): run chain_restart with your own installed '
             f'Python and Atlas, or pass {OWNER} to restart an unmoved, unchanged save with its own runtime')
    return root


def _build_shift(check_config, earlier, pkg_root, package_tree, interpreter_changed):
    """Whether the build now selected differs from the earlier run's: package tree, a checkout's version beside an
    equal tree (its pyproject.toml, read, not run), or interpreter."""
    then_tree = chain.member(earlier, 'pre_checks', 'package', 'tree_sha256')
    version, then_version = _read_src_version(pkg_root)[0], chain.member(earlier, 'pre_checks', 'execution_identity', 'version')
    return (package_tree[0] != then_tree or interpreter_changed or
            version is not None and isinstance(then_version, str) and bool(then_version.strip()) and version != then_version)


def _plan_build(check_config, earlier, source_profile, pkg_root, imported, earlier_package_root, here):
    """(the package tree, whether it differs from the earlier run's, whether this is an upgrade to another build).

    A named configuration: as before. A save named by its journal alone is data (``_data_only_runtime``), and an
    upgrade when the build selected here differs; with ``--trust-owner-runtime`` it is its owner's unchanged save, and
    any difference is refused."""
    then_tree = chain.member(earlier, 'pre_checks', 'package', 'tree_sha256')
    _require(chain.is_sha(then_tree), 'source journal lacks a valid package tree_sha256')
    package_tree = (imported[4] if imported is not None else None) or chain.tree_digest(pkg_root)
    has_pkg_change = package_tree[0] != then_tree
    if imported is None:
        return package_tree, has_pkg_change, False
    if imported[5]:
        root, old = chain.member(check_config, 'interpreter', 'root'), chain.member(earlier, 'pre_checks', 'interpreter')
        listed = {chain.member(old, 'listing_sha256'), chain.member(check_config, 'interpreter', 'listing_sha256')
                  if chain.member(check_config, 'interpreter', 'tree_sha256') == chain.member(old, 'tree_sha256') else None} - {None}
        interpreter_changed = not (listed and chain.tree_digest(root, hashed='listing')[0] in listed) and \
            chain.inventory_digest(chain.tree_inventory(root)[2]) != chain.member(old, 'tree_sha256')
        _require(not _build_shift(check_config, earlier, pkg_root, package_tree, interpreter_changed),
                 f'the build has changed since this save was written; rerun without {OWNER}')
        return package_tree, has_pkg_change, False
    # (the tool itself takes a diagnostic profile only, and no capture: _load_common_inputs)
    interpreter_changed = _data_only_runtime(check_config, earlier, pkg_root, package_tree, here)
    return package_tree, has_pkg_change, earlier_package_root is None and _build_shift(
        check_config, earlier, pkg_root, package_tree, interpreter_changed)


def _data_only_runtime(check_config, earlier, pkg_root, package_tree, here):
    """A save named by its journal alone is data: it continues on this machine's Atlas and this Python, and nothing
    it carries or names is run. The configuration's package, entries, heat pool, interpreter and CHECK3 reader become
    the ones selected here; its delivery materialiser and layout tool are dropped (recorded as not checked).
    Returns whether the interpreter differs from the earlier run's."""
    _require(not chain.inside(sys.prefix, here['target']),
             f'this Python is inside the save ({sys.prefix}): run chain_restart with your own installed Python, or '
             f'pass {OWNER} to restart an unmoved, unchanged save with its own runtime')
    members, entries, pool = package_tree[3], check_config.get('entries'), check_config.get('heat_pool')
    _require(isinstance(entries, dict) and isinstance(pool, dict) and isinstance(pool.get('member'), str)
             and all(isinstance(entry, dict) and isinstance(entry.get('path'), str) for entry in entries.values()),
             'the imported configuration names no entries or heat pool')
    for name, entry in entries.items():
        # an entry is a file of the package: where the configuration had it, or where the sender's package was
        place = next((found for root in (pkg_root, here['sent_root']) if isinstance(root, (str, os.PathLike))
                      and (found := chain.relative(entry['path'], root)) is not None), None)
        _require(place in members, f'entry {name} is not a file of the package now selected: {entry["path"]}')
        entry.update(path=str(Path(pkg_root, place)), sha256=members[place])
    _require(pool['member'] in members, f'heat pool {pool["member"]} is not a file of the package now selected')
    pool['sha256'] = members[pool['member']]
    check_config['package'] = dict(check_config['package'], root=str(pkg_root),
                                   tree_sha256=package_tree[0],
                                   top_level=sorted(name for name in {name.split('/', 1)[0] for name in members}
                                                    if name and not name.casefold().endswith('.dist-info')))
    _require(chain.CHECK3_READER.is_file() and chain.sha_file(chain.CHECK3_READER) == chain.CHECK3_READER_SHA,
             f'this Atlas has no CHECK3 reader equal to its pin: {chain.CHECK3_READER}')
    if isinstance(check_config.get('check3'), dict):
        check_config['check3'] = dict(check_config['check3'],
                                      reader={'path': str(chain.CHECK3_READER), 'sha256': chain.CHECK3_READER_SHA})
    check_config.update(delivery=None, layout_check=None, data_only=True)
    return _refresh_interpreter(check_config, earlier, pkg_root, here, recipient=True)


def _refresh_interpreter(check_config, earlier, pkg_root, here, recipient=False):
    """The interpreter an older save continues with, and whether it differs from the earlier run's.

    A recorded interpreter that is no longer there, or a real one other than the Python running this restart, gives
    way to the running one (the steps are launched with it). The tree is walked once: its hash and its listing
    become the configuration's pins, so the chain's own check reads the listing only. An unchanged pinned
    interpreter is settled by its listing and nothing is hashed. A changed one keeps its one .pth only when that
    already names this package; no .pth of this machine's interpreters is written."""
    python, root = check_config.get('python'), chain.member(check_config, 'interpreter', 'root')
    running, prefix = os.path.abspath(sys.executable), os.path.abspath(sys.prefix)
    # (a data-only import: always the Python running this restart, whatever the save names)
    rebind = (not isinstance(python, str) or not Path(python).is_file() or not isinstance(root, str)
              or not Path(root).is_dir()
              or (recipient or chain.relative(running, prefix) is not None and chain.relative(python, root) is not None)
              and not (chain.same_path(root, prefix) and chain.same_path(python, running)))
    if rebind:
        python, root = running, prefix
        check_config.pop('pth_substitution', None)
    pin, old = ({} if rebind else check_config['interpreter']), chain.member(earlier, 'pre_checks', 'interpreter', 'tree_sha256')
    substituted = not recipient and not rebind and 'pth_substitution' in check_config
    # unchanged by its listing (sizes and times, as the chain's own check takes it): the earlier run's, or the pins'
    # when they are that run's tree
    listed = {chain.member(earlier, 'pre_checks', 'interpreter', 'listing_sha256'),
              pin.get('listing_sha256') if pin.get('tree_sha256') == old else None} - {None}
    if not rebind and not substituted and listed and chain.tree_digest(root, hashed='listing')[0] in listed:
        return False
    listing = {}
    members = chain.tree_inventory(root, listing_members=listing)[2]
    digest, found = chain.inventory_digest(members), chain.site_pth(members)
    as_earlier = digest
    if substituted:     # a copied interpreter: equal to the earlier run's with that run's one .pth put back
        earlier_pth = chain.member(earlier, 'pre_checks', 'interpreter', 'pth_sha256')
        _require(chain.is_sha(earlier_pth) and len(found) == 1,
                 'the copied interpreter does not hold the one .pth its earlier run recorded')
        as_earlier = chain.inventory_digest({**members, found[0]: earlier_pth})
    changed = old is not None and as_earlier != old
    if not (changed or rebind):
        return False
    if substituted:     # copied and changed: its .pth rewrite stands as planned, against this tree with the pin put back
        check_config['interpreter'] = {
            'root': root, 'listing_sha256': chain.inventory_digest(listing),
            'tree_sha256': chain.inventory_digest({**members, found[0]: check_config['pth_substitution']['from_sha256']})}
        return True
    _require(len(found) <= 1, f'.pth files present where at most one is expected: {found}')
    pth = None
    if found:
        pth_path = chain.ordinary_file(Path(root) / found[0], root)
        named = [line.rstrip() for line in pth_path.read_bytes().decode('utf-8-sig').splitlines()
                 if line.strip() and not line.startswith('#')]
        _require(len(named) == 1 and chain.same_path(os.path.join(pth_path.parent, named[0]), pkg_root),
                 f'the interpreter\'s .pth does not name the package now selected: {pth_path}')
        pth = {'path': str(pth_path), 'sha256': members[found[0]]}
    check_config.pop('pth_substitution', None)
    here['write_pth'] = None
    check_config.update(python=python, pth=pth, interpreter={
        'root': root, 'tree_sha256': digest, 'listing_sha256': chain.inventory_digest(listing)})
    return changed


def _upgrade_record(earlier, earlier_profile, earliest_affected_step, parsed_keeps):
    """The upgrade's package_change record: no files (nothing of the old build is put back), the earlier journal's
    own values as anchors (iv1_chain.package_change_checks refuses a record made against another journal)."""
    then = chain.member(earlier, 'pre_checks', 'execution_identity') or {}
    return {
        'mode': UPGRADE,
        'earlier_tree_sha256': chain.member(earlier, 'pre_checks', 'package', 'tree_sha256'),
        'earlier_execution_identity': then.get('execution_identity'), 'earlier_version': then.get('version'),
        'earlier_runtime_sha256': then.get('runtime_sha256'),
        'earlier_interpreter_tree_sha256': chain.member(earlier, 'pre_checks', 'interpreter', 'tree_sha256'),
        'earlier_profile': {'path': earlier_profile['path'], 'sha256': earlier_profile['sha256']},
        'earliest_affected_step': earliest_affected_step,
        'reader_files_only': False,
        **{key: value for family in KEEPS_FAMILIES for key, value in (
            (f'keeps_{family}', parsed_keeps[family][0]), (f'keeps_{family}_reason', parsed_keeps[family][1]))},
        'files': [],
    }


def _refused_result(reason, *, home=None, earliest_affected_step=None, predicted_first_step=None, in_place=True):
    return {
        'status': 'REFUSED',
        'ok': False,
        'in_place': in_place,
        'home': str(home) if home is not None else None,
        'config': None,
        'profile': None,
        'issue_record': None,
        'source_journal': None,
        'journal': None,
        'earliest_affected_step': earliest_affected_step,
        'predicted_first_step': predicted_first_step,
        'actual_rerun_from': None,
        'rerun_from_mismatch': None,
        'package_change': None,
        'kept_saves': [],
        'chain_exit': None,
        'reason': reason,
        'error': reason,
    }


def _load_common_inputs(
    *,
    source_journal,
    config_template,
    package_root,
    source_journal_sha256=None,
    config_template_sha256=None,
    target_home=None,
    issue_record_path=None,
    mode_label='diagnostic restart',
    imported=None,
    earlier_head=None,
    successor_grid=None,
):
    if source_journal_sha256 is not None:
        _require(chain.is_sha(source_journal_sha256), 'source_journal_sha256 must be a 64-hex SHA-256')
    if config_template_sha256 is not None:
        _require(chain.is_sha(config_template_sha256), 'config_template_sha256 must be a 64-hex SHA-256')

    journal_path = Path(os.path.abspath(source_journal))
    if earlier_head is not None:
        head, earlier_sha, confined_root = earlier_head
    elif imported is not None:
        head, earlier_sha = imported[2:4]
        confined_root = None
    else:
        _require(os.path.lexists(journal_path), f'source journal not found: {journal_path}')
        confined_root = os.path.abspath(target_home) if target_home is not None else None
        if confined_root is not None:
            _require(chain.inside(journal_path, confined_root),
                     f'target_home {confined_root} does not hold the selected save and journal')
        head, earlier_sha = chain.read_journal_head(
            journal_path, source_journal_sha256, save=confined_root, ordinary=True, exists=True)
    _require(isinstance(head, dict) and head.get('schema') in chain.EARLIER_SCHEMAS,
             'source_journal is not a valid chain journal')

    template_path = Path(os.path.abspath(config_template))
    if imported is not None:     # the configuration _imported_defaults read once, bound to the journal's own pin
        template, read_sha = imported[6]        # read only: every change is made on check_config, its copy
        _require(config_template_sha256 is None or config_template_sha256 == read_sha,
                 f'sha256 mismatch for {template_path}')
    else:
        _require(template_path.is_file(), f'config template not found: {template_path}')
        template, _ = chain.read_json(template_path, config_template_sha256)
    _require(isinstance(template, dict), 'config template must be a JSON object')
    _require(not template.get('capture', False), f'{mode_label} refuses capture=true')
    _require(not template.get('open_proofs', False), f'{mode_label} refuses open_proofs=true')

    if target_home is None:     # #126: a moved save is restarted in the folder holding the selected journal
        target_home = _journal_home(head, journal_path) or (
            template['save_root'] if isinstance(template.get('save_root'), str) else None)
    data_only = imported is not None and not imported[5]     # a save named by its journal alone, not its owner's
    save = os.path.abspath(target_home) if target_home is not None else None
    if save is None and (data_only or template.get('data_only')):
        # A named template can retain data_only without changing runtime or relocating the save.
        save = confined_root or str(_journal_location(journal_path)[0])
    if save is not None and (confined_root is None or not chain.same_path(confined_root, save)):
        _require(chain.inside(journal_path, save),
                 f'target_home {save} does not hold the selected save and journal')
        chain.ordinary_file(journal_path, save)
    earlier = chain.replay_events(journal_path, head, save=save, verify=save is not None)
    _require(isinstance(earlier.get('steps'), list)
             and all(isinstance(s, dict) and isinstance(s.get('step'), str) for s in earlier['steps']),
             'source_journal is not a valid chain journal')
    if imported is not None:     # #126: the one profile _imported_defaults anchored; no other candidate is opened
        _require(imported[0]['sha256'] == earlier.get('profile_sha256'),
                 'the imported configuration pins a profile other than its journal\'s')
        earlier_profile_ref, source_profile = imported[:2]
    else:
        earlier_profile_ref, source_profile = _resolve_earlier_profile(
            earlier, journal_path, template, None if target_home is None else os.path.abspath(target_home))
    pkg_root = Path(os.path.abspath(package_root))
    _require(isinstance(template.get('package'), dict), 'config template lacks a package mapping')
    check_config = copy.deepcopy(template)
    issue_map = target = None
    here = {'copied': False, 'write_pth': None, 'verify': save is not None, 'target': None,
            'written_at': None,
            'sent_root': template['package'].get('root')}
    if target_home is not None:     # #126: a home other than the one recorded is that save, shared or moved here
        check_config.pop('save_root', None)
        SP, = chain.shared_modules(pkg_root, ('atlas_shared.execution.save_points',))
        target, profile_at = os.path.abspath(target_home), SP.save_root(source_profile)
        here['target'], here['written_at'] = target, profile_at
        # each record from where it was written: the profile at its own root, the journal at its last save_roots entry,
        # the template's issue record where the template was staged
        journal_at = chain.written_root((SP, profile_at), earlier)
        template_at = template.get('save_root') if isinstance(template.get('save_root'), str) else profile_at
        save_moved = not all(chain.same_path(root, target) for root in (profile_at, journal_at))
        sent_root = template['package'].get('root')
        # (a workspace outside the save: the one holding the template's package, not the profile's first one)
        staged_with = SP.workspace_holding(sent_root, source_profile.get('native_root'))
        staged_profile = source_profile if staged_with is None else dict(source_profile, workspace=staged_with)
        if not data_only:
            if save_moved:
                # the configuration and its issue record name the save (and the workspace) where the template was staged
                issue_map = SP.profile_relocation(staged_profile, template_at, target, pkg_root)
                _recipient_interpreter(SP, template, issue_map)
                check_config = SP.relocate(check_config, issue_map)
                check_config['save_root'] = target
                earlier = SP.relocate(earlier, {**issue_map, **SP.relocation(journal_at, target)}, None, chain.WRITTEN)
                source_profile = SP.relocate_profile(source_profile, profile_at, target, pkg_root)
                here['write_pth'] = _rewrite_copied_pth(SP, check_config, pkg_root, sent_root)
        else:
            # data only: the profile's package is this machine's, wherever the save is (also where it was written);
            # no interpreter is looked for and no .pth is written
            profile_ws = source_profile.get('workspace')
            rebased = SP.relocate_profile(source_profile, profile_at, target, pkg_root)
            profile_differs = save_moved or rebased != source_profile
            config_differs = not (isinstance(sent_root, str) and chain.same_path(sent_root, pkg_root)
                                  and isinstance(template.get('python'), str)      # or this Python is another one
                                  and chain.same_path(template['python'], os.path.abspath(sys.executable)))
            _require(not (profile_differs or config_differs) or type(profile_ws) is not str
                     or chain.inside(profile_ws, profile_at) or not chain.inside(target, profile_ws),
                     'B1b: a save nested inside the earlier workspace is moved out of it before it continues on '
                     'another Atlas')
            if profile_differs or config_differs:
                issue_map = SP.profile_relocation(staged_profile, template_at, target, pkg_root)
                check_config = SP.relocate(check_config, issue_map)
                # the chain rebases the profile it reads and the earlier records' names (iv1_chain.save_move)
                check_config['save_root'] = target
                earlier = SP.relocate(earlier, {**issue_map, **SP.profile_relocation(source_profile, profile_at, target, pkg_root),
                                                **SP.relocation(journal_at, target)}, None, chain.WRITTEN)
                source_profile = rebased
                here['sent_root'] = SP.relocate(sent_root, issue_map) if isinstance(sent_root, str) else None
        # K9: copied since the earlier run wrote this journal (not a save moved before that run and restarted in place)
        here['copied'] = not chain.same_path(journal_at, target)
        _require(all(Path(source_profile[name]).is_dir() for name in ('output_directory', 'store_directory')),
                 f'target_home {target} does not hold the selected save and journal')
    source_trees = chain.protected_trees(source_profile)
    home = Path(os.path.commonpath(list(source_trees.values())))
    preferred = target if target is not None else os.path.commonpath([
        os.path.abspath(source_profile['output_directory']), os.path.abspath(source_profile['store_directory'])])
    if chain.same_path(preferred, home):        # the save's own spelling of the same folder, not the resolved one
        home = Path(preferred)
    check_config['profile'] = dict(earlier_profile_ref)
    tmpl_pkg_root = check_config['package'].get('root')
    if not (isinstance(tmpl_pkg_root, str) and chain.same_path(tmpl_pkg_root, pkg_root)):
        check_config['package'] = dict(check_config['package'], root=str(pkg_root))
    check_config['resume_from'] = {'path': str(journal_path), 'sha256': earlier_sha}

    tmpl_issue = check_config.get('issue_record')       # #126: as rebased with the configuration
    _require(isinstance(tmpl_issue, dict) and isinstance(tmpl_issue.get('grid_path'), str),
             'config template lacks issue_record.grid_path')
    if successor_grid is not None:      # where the pinned grid is here: the chain verifies it (iv1_chain.issue_checks)
        grid = Path(os.path.abspath(successor_grid))
        _require(grid.is_file() and grid.stat().st_size > 0, f'successor grid not found: {grid}')
        tmpl_issue = check_config['issue_record'] = dict(tmpl_issue, grid_path=str(grid))
    elif data_only:
        _require(Path(os.path.abspath(tmpl_issue['grid_path'])).is_file(),
                 'successor grid not found at the configuration\'s issue_record.grid_path; pass --successor-grid')
    base_issue_raw = issue_record_path or tmpl_issue.get('path')
    _require(isinstance(base_issue_raw, str) and bool(base_issue_raw.strip()),
             'base issue_record path is missing')
    base_issue_src = Path(os.path.abspath(base_issue_raw))
    _require(base_issue_src.is_file(), f'base issue_record not found: {base_issue_src}')
    base_issue_pin = (None if issue_record_path is not None else tmpl_issue.get('sha256'))
    issue_doc, _ = chain.read_json(base_issue_src, base_issue_pin)
    _require(isinstance(issue_doc, dict), 'issue_record must be a JSON object')
    if issue_map is not None and issue_record_path is None:  # #126: its paths (package change, trees) where the save is
        issue_doc = SP.relocate(issue_doc, issue_map)

    return (journal_path, earlier, earlier_sha, template, earlier_profile_ref,
            source_profile, source_trees, home, pkg_root, check_config, tmpl_issue, issue_doc, here)


def _recipient_interpreter(SP, template, mapping):
    """#126 (Michael): a copied save whose interpreter is not where its configuration names it is resumed with the
    Python running this restart, found without being named: ``mapping`` gains the recorded interpreter root -> the
    folder holding this Python at the same place. Its identity is settled as for any interpreter (the chain's
    interpreter_checks against the configured pins); nothing is accepted here."""
    root, python = chain.member(template, 'interpreter', 'root'), template.get('python')
    place = chain.relative(python, root) if isinstance(root, str) and isinstance(python, str) else None
    if place is None or Path(SP.relocate(root, mapping)).is_dir():
        return
    running, depth = Path(os.path.abspath(sys.executable)), len(Path(place).parts)
    if len(running.parts) > depth and chain.same_path(running.parents[depth - 1] / place, running):
        mapping[os.path.normpath(root)] = str(running.parents[depth - 1])


def _read_src_version(pkg_root):
    """(version, how) of a checkout package folder from the pyproject.toml beside it, read without running anything:
    ``how`` is 'compared', or why there is no version ('not_src_layout', 'missing_manifest')."""
    root = Path(os.path.abspath(pkg_root))
    if root.name != 'src':
        return None, 'not_src_layout'
    manifest = root.parent / 'pyproject.toml'
    if not os.path.lexists(manifest):
        return None, 'missing_manifest'
    try:
        project = tomllib.loads(chain.ordinary_file(manifest, root.parent).read_text(encoding='utf-8')).get('project', {})
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        return None, 'missing_manifest'
    if (isinstance(project, dict) and project.get('name') == 'atlas-tectonics'
            and isinstance(project.get('version'), str) and bool(project['version'].strip())):
        return project['version'], 'compared'
    return None, 'missing_manifest'


def _tree_or_none(root):
    try:
        return chain.tree_digest(root) if Path(root).is_dir() else None
    except (chain.ChainStop, OSError):
        return None


def _journal_location(journal_path):
    now = journal_path.parent
    depth = 3 if now.parent.parent.name.casefold() == 'attempts' else 1
    _require(len(now.parts) > depth, f'no save folder holds the journal: {journal_path}')
    return now.parents[depth - 1], depth


def _imported_defaults(journal_path, source_journal_sha256=None, *, route='data', package_root=None):
    """#126: select template, target, package, import context and confined unexpanded journal head.

    The selected save is the folder the journal's place gives before anything is read: the one holding ``journal``,
    or holding ``attempts/<attempt>/journal``. The journal, the configuration beside the journal's folder and the
    profile it pins are read only inside that folder, as ordinary files with no link on the way, and the save's
    written root (the configuration's ``save_root`` or the profile's own) must be the same folder as the
    configuration names it; any other arrangement is refused, for a save still where it was written too. The staging
    that follows reads this journal, configuration and profile only (_load_common_inputs ``imported``).

    ``route``: 'data' (the default) takes the save as data only: the package is ``package_root`` or the Atlas this
    Python finds, never one inside the save, and the save's folder is always given so its profile is rebased onto
    that package. 'owner' (--trust-owner-runtime) is the save still where it was written, with the package and the
    Python it names, run by that Python. 'named' (a configuration was named, #126): only the package default is
    taken, as before: the save's own when it carries one, else this checkout's."""
    if source_journal_sha256 is not None:
        _require(chain.is_sha(source_journal_sha256), 'source_journal_sha256 must be a 64-hex SHA-256')
    now = journal_path.parent
    save, depth = _journal_location(journal_path)
    earlier, earlier_sha = chain.read_journal_head(journal_path, source_journal_sha256, save=save)
    earlier_head = earlier, earlier_sha, str(save)
    _require(isinstance(earlier, dict), 'source_journal is not a valid chain journal')
    template_path = chain.ordinary_file(now.parent / 'CHAIN-CONFIG.json', save)
    template, template_sha = chain.read_json(template_path)     # (a duplicate key at any depth is refused)
    # read once: the journal's own configuration (its config_sha256), which supplies the next command's defaults
    _require(route == 'named' or earlier.get('config_sha256') in (None, template_sha),
             f'the configuration beside the journal is not the one the journal was written with: {template_path}')
    _require(isinstance(template, dict) and isinstance(template.get('journal_directory'), str)
             and isinstance(template.get('profile'), dict) and isinstance(template['profile'].get('path'), str)
             and chain.is_sha(template['profile'].get('sha256')) and isinstance(template.get('package'), dict)
             and isinstance(template['package'].get('root'), str), f'not a chain configuration: {template_path}')
    then = Path(os.path.abspath(template['journal_directory']))
    package = template['package']['root']
    _require(len(then.parts) > depth, f'the journal is not in the folder its configuration names: {journal_path}')
    was = then.parents[depth - 1]
    _require(os.path.normcase(chain.relative(then, was) or '') == os.path.normcase(chain.relative(now, save) or ''),
             f'the journal is not in the folder its configuration names: {journal_path}')
    rel_prof = chain.relative(template['profile']['path'], was)     # 8.3-insensitive, unlike a lexical relocate
    _require(rel_prof is not None, f'the configuration names a profile outside the imported save: {template_path}')
    checkout = _DEFAULT_CHECKOUT
    SP, = chain.shared_modules(checkout, ('atlas_shared.execution.save_points',))
    profile_path = chain.ordinary_file(save.joinpath(*rel_prof.split('/')), save)
    profile, _ = chain.read_json(profile_path, template['profile']['sha256'])
    _require(isinstance(profile, dict), 'the imported profile is not a JSON object')
    written = template['save_root'] if isinstance(template.get('save_root'), str) else SP.save_root(profile)
    _require(chain.same_path(written, was), f'the save was not written in the folder its configuration names: {template_path}')
    found = ({'path': str(profile_path), 'sha256': template['profile']['sha256']}, profile, earlier, earlier_sha)
    if route == 'named':
        unmoved = chain.same_path(was, save)
        rel_pkg = chain.relative(package, was)
        moved_pkg = (str(save) if chain.same_path(package, was) else
                     str(save.joinpath(*rel_pkg.split('/'))) if rel_pkg is not None else str(checkout))
        return str(template_path), None if unmoved else str(save), package if unmoved else moved_pkg, None, earlier_head
    if route == 'owner':
        root, python = chain.member(template, 'interpreter', 'root'), template.get('python')
        _require(chain.same_path(was, save) and (package_root is None or chain.same_path(package_root, package))
                 and Path(package).is_dir() and isinstance(root, str) and Path(root).is_dir()
                 and isinstance(python, str) and Path(python).is_file()
                 and chain.same_path(os.path.abspath(sys.executable), python),
                 f'{OWNER} restarts a save still where it was written, with the package and the Python it names, run '
                 f'by that Python; rerun without {OWNER} to continue it as data on this machine\'s Atlas')
        return str(template_path), None, package, (*found, _tree_or_none(package), True, (template, template_sha)), earlier_head
    if package_root is not None:
        _require(not chain.inside(package_root, save),
                 f'--package-root is inside the save ({package_root}): a save named by its journal alone continues on '
                 f'this machine\'s Atlas, or unchanged with its own runtime under {OWNER}')
    selected = os.path.abspath(package_root) if package_root is not None else str(_active_package_root(save))
    _package_layout_supported(selected)
    return str(template_path), str(save), selected, (*found, _tree_or_none(selected), False, (template, template_sha)), earlier_head

def _journal_home(earlier, journal_path):
    """#126: for a journal of a save that has moved, the most recent of the roots it was written at that holds the
    journal now (restarted in place, or brought back to an earlier folder); None for any other journal."""
    roots = earlier.get('save_roots')
    holding = [root for root in (roots if isinstance(roots, list) else [])
               if isinstance(root, str) and chain.inside(journal_path, root)]
    return max(holding, key=lambda root: len(os.path.abspath(root)), default=None)     # a copy inside its original

def _rewrite_copied_pth(SP, check_config, pkg_root, sent_root):
    """#126 (A, Michael): a copied interpreter's one .pth line still names the package root it was copied from. Plan
    naming this package root instead and record the substitution against the configured pins (from the hash those
    pins were made with, to the rewritten file's); iv1_chain accepts exactly that (interpreter_checks,
    install_checks). Returns the write to make once staging has passed, or None.

    A file that an earlier, refused or interrupted staging already rewrote differs from its pin: it is taken as
    rewritten only when it is exactly the bytes this would write and the same bytes naming the sender's package root
    (``sent_root``) are the pinned ones."""
    pth = check_config.get('pth')
    if not isinstance(pth, dict) or not isinstance(pth.get('path'), str):
        return None
    # read and later written only as an ordinary file of the interpreter tree, no link on the way
    root = chain.member(check_config, 'interpreter', 'root')
    if not isinstance(root, str):
        return None                 # no interpreter folder: interpreter_checks refuses it
    path = chain.ordinary_file(pth['path'], root)
    raw = path.read_bytes()
    lines = raw.decode('utf-8-sig').splitlines(keepends=True)
    named = [i for i, line in enumerate(lines) if line.strip() and not line.startswith('#')]

    def naming(root):
        line = lines[named[0]]
        text = ''.join([*lines[:named[0]], str(root) + line[len(line.rstrip()):], *lines[named[0] + 1:]])
        return text.encode('utf-8-sig' if raw.startswith(codecs.BOM_UTF8) else 'utf-8')

    pinned = hashlib.sha256(raw).hexdigest() == pth.get('sha256')
    _require(pinned or len(named) == 1, f'.pth differs from its pin: {path}')
    if len(named) != 1:
        return None                 # not one package line: interpreter_checks refuses it
    here = chain.same_path(os.path.join(path.parent, lines[named[0]].rstrip()), pkg_root)
    new = raw if pinned and here else naming(pkg_root)      # already this root: as it is
    _require(pinned or (raw == new and hashlib.sha256(naming(sent_root)).hexdigest() == pth.get('sha256')),
             f'.pth differs from its pin: {path}')
    before = check_config.pop('pth_substitution', None)     # an earlier move's: the pins are still the first ones
    origin = (before['from_sha256'] if isinstance(before, dict) and before.get('to_sha256') == pth['sha256']
              else pth['sha256'])
    to_sha = hashlib.sha256(new).hexdigest()
    check_config['pth'] = dict(pth, sha256=to_sha)
    if origin != to_sha:            # back where the pins were made, nothing is substituted
        check_config['pth_substitution'] = {'path': str(path), 'from_sha256': origin, 'to_sha256': to_sha}
    return None if new == raw else lambda: SP.atomic_write(path, new)

def _launch_staged_chain(staged_config, config_ref, result, predicted_first_step):
    cmd = [
        staged_config['python'], '-B', '-I',
        str(Path(__file__).resolve().parent / 'iv1_chain.py'),
        '--config', config_ref['path'],
        '--config-sha256', config_ref['sha256'],
    ]
    completed = subprocess.run(cmd, capture_output=True, text=True, check=False)
    chain_journal_path = Path(result['journal'])
    printed = {}
    if completed.stdout.strip():
        last_line = completed.stdout.strip().splitlines()[-1]
        if last_line.startswith('[NOT SCIENTIFICALLY PERMISSIBLE] '):
            last_line = last_line[len('[NOT SCIENTIFICALLY PERMISSIBLE] '):]
        try:
            printed = json.loads(last_line)
        except ValueError:
            printed = {}
    journal_data = None
    if chain_journal_path.is_file():
        try:
            journal_data = chain.load_json(chain_journal_path)
        except (OSError, ValueError, chain.ChainStop):
            journal_data = None
    status = (journal_data or {}).get('status') or printed.get('status') or ('PASS' if completed.returncode == 0 else 'STOPPED')
    reason = (journal_data or {}).get('stop') or printed.get('stop') or printed.get('error')
    if not reason and completed.returncode != 0 and completed.stderr.strip():
        reason = completed.stderr.strip()[-300:]
    actual_rerun_from = ((journal_data or {}).get('resume') or {}).get('rerun_from')
    mismatch = None if actual_rerun_from is None else (actual_rerun_from != predicted_first_step)
    result.update(
        status=status,
        ok=status in ('PASS', 'STEP_LIMIT_REACHED'),
        actual_rerun_from=actual_rerun_from,
        rerun_from_mismatch=mismatch,
        chain_exit=completed.returncode,
        reason=reason,
        error=None if status in ('PASS', 'STEP_LIMIT_REACHED') else reason,
    )
    return result


def stage_restart(
    *,
    source_journal,
    config_template,
    package_root,
    earliest_affected_step=None,
    source_journal_sha256=None,
    config_template_sha256=None,
    earlier_package_root=None,
    keeps=None,
    target_home=None,
    release_record=None,
    release_sha256=None,
    issue_record_path=None,
    readers=None,
    reader_files_only=False,
    launch=False,
    imported=None,
    earlier_head=None,
    successor_grid=None,
):
    """Validate, stage, and optionally launch an in-place diagnostic restart.

    #126: with no ``earliest_affected_step`` an unfinished save is continued at its first unfinished step, as long as
    the package is the one it was written with; a deliberate change still names the step."""
    home = None
    predicted_first_step = None
    try:
        _require(earliest_affected_step is None
                 or isinstance(earliest_affected_step, str) and bool(earliest_affected_step.strip()),
                 'earliest_affected_step must be a non-empty string')
        _require(earliest_affected_step is not None or not reader_files_only,
                 'reader_files_only requires earliest_affected_step')
        _require((release_record is None) == (release_sha256 is None),
                 'release_record and release_sha256 must be provided together')
        if release_sha256 is not None:
            _require(chain.is_sha(release_sha256), 'release_sha256 must be a 64-hex SHA-256')
        _require(type(reader_files_only) is bool, 'reader_files_only must be true or false')

        (journal_path, earlier, earlier_sha, template, earlier_profile_ref,
         source_profile, source_trees, home, pkg_root, check_config, tmpl_issue, issue_doc, here) = _load_common_inputs(
            source_journal=source_journal,
            config_template=config_template,
            package_root=package_root,
            source_journal_sha256=source_journal_sha256,
            config_template_sha256=config_template_sha256,
            target_home=target_home,
            issue_record_path=issue_record_path,
            mode_label='diagnostic restart',
            imported=imported,
            earlier_head=earlier_head,
            successor_grid=successor_grid,
        )
        _require(chain.diagnostic_profile(source_profile),
                 'diagnostic restart requires qualification_status DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION')

        intervals = template.get('intervals', 1)
        chain.validate_intervals(intervals)
        tmpl_cont = template.get('continuation', False)
        _require(tmpl_cont is not True, 'diagnostic restart refuses continuation=true')
        chain.validate_continuation(tmpl_cont, intervals)

        _require(earliest_affected_step is None or chain.is_step(earliest_affected_step, intervals),
                 f'earliest_affected_step {earliest_affected_step!r} is not a configured step for intervals={intervals}')
        _require(not reader_files_only or earliest_affected_step in chain.FIRST_LAUNCH,
                 f'reader_files_only cannot target earliest_affected_step {earliest_affected_step!r}')

        chain.validate_resume_extent(earlier, journal_path, intervals, home)

        check_config['continuation'] = False
        check_config['resume_release'] = (
            {'path': os.path.abspath(release_record), 'sha256': release_sha256}
            if release_record is not None else None
        )
        chain.profile_source_selection(check_config, source_profile)
        if imported is not None and earlier.get('status') == 'STEP_LIMIT_REACHED':
            check_config.pop('stop_after', None)        # that limit is spent: the save continues past it
        package_tree, has_pkg_change, upgrade = _plan_build(
            check_config, earlier, source_profile, pkg_root, imported, earlier_package_root, here)
        _require(not (upgrade and reader_files_only), 'an upgrade to another build is not a change of reader files only')
        then_tree = chain.member(earlier, 'pre_checks', 'package', 'tree_sha256')
        _verify_source_settled(check_config, source_profile, earlier, earlier_sha, source_trees, here['copied'], upgrade)

        keeps = None if keeps is None else _parse_json_mapping(keeps, 'keeps')     # read once
        parsed_keeps = _parse_keeps(keeps, default_keep=not upgrade)
        parsed_readers = _parse_readers(readers)
        frontier = _saved_frontier(earlier, intervals)
        if earliest_affected_step is None:
            _require(earlier.get('status') != 'PASS',
                     'the save is finished and nothing is left to continue: a step is redone only after a package change, '
                     'with earliest_affected_step named; otherwise extend the save')
            _require(upgrade or not has_pkg_change,
                     'the package differs from the one the save was written with: name earliest_affected_step')
            earliest_affected_step = frontier       # an upgrade too: completed work stays, the first unfinished step runs
        changed = has_pkg_change or upgrade
        predicted_first_step = (
            earliest_affected_step
            if changed and chain.step_number(earliest_affected_step) < chain.step_number(frontier)
            else frontier
        )
        if (imported is None and earlier.get('status') == 'STEP_LIMIT_REACHED'
                and check_config.get('stop_after') == '1-root-producer'
                and predicted_first_step != '1-root-producer'):
            check_config.pop('stop_after')  # The resumed steps start past this limit.

        complete_intervals = chain.complete_adopted_intervals(earlier['steps'])
        needs_mixed = changed and chain.step_interval(predicted_first_step) < complete_intervals
        if needs_mixed:
            _require(chain.step_number(predicted_first_step) % 4 == 1,
                     f'affected rollback across adopted interval(s) must start at an interval producer, got {predicted_first_step}')

        packet_dir = None
        packet_dir = new_attempt(home)
        pkg_change = _upgrade_record(earlier, earlier_profile_ref, earliest_affected_step, parsed_keeps) if upgrade else \
            prepare_package_change(
                package_root=pkg_root,
                package_tree=package_tree,
                earlier_tree_sha256=then_tree,
                earlier_profile=earlier_profile_ref,
                earliest_affected_step=earliest_affected_step,
                staging_dir=packet_dir / 'package-change',
                earlier_package_root=earlier_package_root,
                keeps=parsed_keeps,
                reader_files_only=reader_files_only,
            )
        staged_issue = copy.deepcopy(issue_doc)
        if parsed_readers is not None:
            staged_issue['readers'] = parsed_readers
        if pkg_change is not None:
            issue_readers = staged_issue.get('readers')
            _require(
                upgrade or isinstance(issue_readers, list) and bool(issue_readers)
                and all(isinstance(r, str) and bool(r.strip()) for r in issue_readers),
                'package_change requires issue_record.readers to be a non-empty list of non-empty strings',
            )
            staged_issue['package_change'] = pkg_change
        elif imported is None or chain.member(earlier, 'resume', 'mixed') is None:
            staged_issue.pop('package_change', None)
        # else: an interrupted mixed restart reopened on the same build keeps the record (and the home assignment) it
        # was planned with; the chain checks both against the journal they were made for (reopen_mixed_restart)
        if needs_mixed:
            staged_issue['protected_home_assignment'] = {
                'trees': source_trees,
                'exclusive_handback': f'chain_restart:{earliest_affected_step}',
            }
        issue_ref = _write_json_exclusive(packet_dir / 'ISSUE-RECORD.json', staged_issue)

        staged_config = copy.deepcopy(check_config)
        staged_config['journal_directory'] = str(packet_dir / 'journal')
        staged_config['issue_record'] = {
            **issue_ref,
            'grid_path': os.path.abspath(tmpl_issue['grid_path']),
        }
        staged_config['continuation'] = False
        staged_config['capture'] = False
        _keeps_config(staged_config, keeps, parsed_keeps, pkg_change)
        if not staged_config.get('data_only'):
            chain.carry_scripts(staged_config, packet_dir / 'carried-scripts', home)

        config_ref = _write_json_exclusive(packet_dir / 'CHAIN-CONFIG.json', staged_config)
        chain.load_config(config_ref['path'], config_ref['sha256'])
        if here['write_pth'] is not None:       # #126 (A): last, so a refused staging leaves the interpreter as it was
            here['write_pth']()
    except (RestartRefused, chain.ChainStop, ValueError, OSError) as error:
        if 'packet_dir' in locals() and packet_dir is not None and packet_dir.exists():
            shutil.rmtree(packet_dir, ignore_errors=True)
        return _refused_result(
            str(error),
            home=home,
            earliest_affected_step=earliest_affected_step if isinstance(earliest_affected_step, str) else None,
            predicted_first_step=predicted_first_step,
            in_place=target_home is None or (home is not None and chain.same_path(Path(target_home), home)),
        )

    kept_saves = _effective_kept_saves(staged_config, staged_issue.get('package_change'))
    journal_target = str(packet_dir / 'journal' / 'CHAIN-JOURNAL.json')
    result = {
        'status': 'STAGED',
        'ok': True,
        'in_place': True,
        'home': str(home),
        'config': config_ref,
        'profile': earlier_profile_ref,
        'issue_record': issue_ref,
        'source_journal': {'path': str(journal_path), 'sha256': earlier_sha},
        'journal': journal_target,
        'earliest_affected_step': earliest_affected_step,
        'predicted_first_step': predicted_first_step,
        'actual_rerun_from': None,
        'rerun_from_mismatch': None,
        'package_change': pkg_change is not None,
        'kept_saves': kept_saves,
        'chain_exit': None,
        'reason': None,
        'error': None,
    }
    if not launch:
        return result
    return _launch_staged_chain(staged_config, config_ref, result, predicted_first_step)


def stage_continuation(
    *,
    source_journal,
    config_template,
    package_root,
    extend_to,
    source_journal_sha256=None,
    config_template_sha256=None,
    earlier_package_root=None,
    earliest_affected_step=None,
    keeps=None,
    target_home=None,
    issue_record_path=None,
    readers=None,
    bookings=None,
    launch=False,
    imported=None,
    earlier_head=None,
    successor_grid=None,
):
    """Validate, stage, and optionally launch an IV(k) -> IV(N) clean PASS continuation."""
    home = None
    predicted_first_step = None
    try:
        chain.validate_intervals(extend_to)
        (journal_path, earlier, earlier_sha, template, earlier_profile_ref,
         source_profile, source_trees, home, pkg_root, check_config, tmpl_issue, issue_doc, here) = _load_common_inputs(
            source_journal=source_journal,
            config_template=config_template,
            package_root=package_root,
            source_journal_sha256=source_journal_sha256,
            config_template_sha256=config_template_sha256,
            target_home=target_home,
            issue_record_path=issue_record_path,
            mode_label='continuation',
            imported=imported,
            earlier_head=earlier_head,
            successor_grid=successor_grid,
        )
        _require(earlier.get('status') == 'PASS',
                 f'continuation requires a PASS source journal, got {earlier.get("status")!r}')
        _require('unfinished_step' not in earlier and 'post_check_failure' not in earlier and 'recorded' not in earlier,
                 'continuation refuses a journal with unfinished_step, post_check_failure, or recorded items')
        _require(template.get('continuation', False) is not True, 'continuation refuses legacy continuation=true')
        _require('overlap' not in template and 'stop_after' not in template,
                 'continuation refuses overlap and stop_after templates')

        extent, max_recorded = chain.earlier_extent(earlier, journal_path, home)
        if extent is not None:
            source_k = extent
        else:
            _require(max_recorded >= 1,
                     "cannot determine earlier run's configured extent: "
                     "missing earlier['intervals'] and matching pinned CHAIN-CONFIG.json")
            source_k = max_recorded
        _require(source_k < extend_to,
                 f'continuation requires target intervals > source_intervals ({extend_to} <= {source_k})')
        _require([s['step'] for s in earlier['steps']] == list(chain.chain_steps(source_k)),
                 f'continuation requires exact sequential steps for source_intervals={source_k}')
        _require(chain.complete_adopted_intervals(earlier['steps']) == source_k + 1,
                 f'continuation requires all {source_k + 1} intervals cleanly adopted with checkpoints')

        staged_bookings = _resolve_continuation_bookings(
            earlier, journal_path, home, source_profile, here['written_at'], template, bookings, source_k, extend_to,
            verify=here['verify'],
        )
        check_config['intervals'] = extend_to
        check_config['continuation'] = {'source_intervals': source_k}
        check_config['bookings'] = staged_bookings
        check_config['resume_release'] = None
        check_config.pop('adopted_interval_one_sha256', None)
        chain.profile_source_selection(check_config, source_profile)
        package_tree, has_pkg_change, upgrade = _plan_build(
            check_config, earlier, source_profile, pkg_root, imported, earlier_package_root, here)
        _verify_source_settled(check_config, source_profile, earlier, earlier_sha, source_trees, here['copied'], upgrade)

        keeps = None if keeps is None else _parse_json_mapping(keeps, 'keeps')     # read once: what was asked for
        parsed_keeps = _parse_keeps(keeps, default_keep=not upgrade)
        # a continuation resumes no producer part way, so it has no resumed measurement to keep (only an explicit ask refuses)
        _require('measurements' not in (keeps or {}) or not parsed_keeps['measurements'][0],
                 'package change continuation refuses keeps.measurements=true')
        parsed_keeps['measurements'] = (False, None)
        parsed_readers = _parse_readers(readers)

        then_tree = chain.member(earlier, 'pre_checks', 'package', 'tree_sha256')
        predicted_first_step = chain.interval_steps(source_k + 1)[0]
        if upgrade and earliest_affected_step is None:
            earliest_affected_step = predicted_first_step

        if earliest_affected_step is not None:
            _require(isinstance(earliest_affected_step, str) and bool(earliest_affected_step.strip()),
                     'earliest_affected_step must be a non-empty string')
            _require(chain.is_step(earliest_affected_step, extend_to),
                     f'earliest_affected_step {earliest_affected_step!r} is not a configured step for intervals={extend_to}')
            _require(chain.step_number(earliest_affected_step) > 4 * (source_k + 1),
                     f'continuation cannot target earliest_affected_step {earliest_affected_step!r} '
                     f'inside adopted intervals 0..{source_k}')
        if has_pkg_change or upgrade:       # checks package_root only (shared/src is outside tree_digest/reuse.py), before any packet is written
            _require(chain.diagnostic_profile(source_profile),
                     'package change continuation requires qualification_status DIAGNOSTIC_UNCERTIFIED_NO_QUALIFICATION')
            _require(issue_doc.get('status') == chain.REVIEWED,
                     'package change continuation requires a REVIEWED issue record')
            _require(earliest_affected_step is not None,
                     'package change continuation requires earliest_affected_step')

        packet_dir = None
        packet_dir = new_attempt(home)
        if upgrade:
            pkg_change = _upgrade_record(earlier, earlier_profile_ref, earliest_affected_step, parsed_keeps)
        elif has_pkg_change:
            pkg_change = prepare_package_change(
                package_root=pkg_root,
                package_tree=package_tree,
                earlier_tree_sha256=then_tree,
                earlier_profile=earlier_profile_ref,
                earliest_affected_step=earliest_affected_step,
                staging_dir=packet_dir / 'package-change',
                earlier_package_root=earlier_package_root,
                keeps=parsed_keeps,
                reader_files_only=False,
            )
            admission_changes = chain.changed_admission_steps(
                dict(pkg_change, reviewed=True), require_reviewed=True,
            )
            _require(not admission_changes,
                     f'package change continuation refuses shared resource admission changes: {sorted(admission_changes)}')
        else:
            pkg_change = None

        staged_issue = copy.deepcopy(issue_doc)
        if parsed_readers is not None:
            staged_issue['readers'] = parsed_readers
        if pkg_change is not None:
            issue_readers = staged_issue.get('readers')
            _require(
                upgrade or isinstance(issue_readers, list) and bool(issue_readers)
                and all(isinstance(r, str) and bool(r.strip()) for r in issue_readers),
                'package_change requires issue_record.readers to be a non-empty list of non-empty strings',
            )
            staged_issue['package_change'] = pkg_change
        else:
            staged_issue.pop('package_change', None)
        staged_issue.pop('protected_home_assignment', None)
        issue_ref = _write_json_exclusive(packet_dir / 'ISSUE-RECORD.json', staged_issue)

        staged_config = copy.deepcopy(check_config)
        staged_config['journal_directory'] = str(packet_dir / 'journal')
        staged_config['issue_record'] = {
            **issue_ref,
            'grid_path': os.path.abspath(tmpl_issue['grid_path']),
        }
        staged_config['capture'] = False
        _keeps_config(staged_config, keeps, parsed_keeps, pkg_change)
        if pkg_change is not None:
            staged_config['takes_resumed_measurements'] = False
        if not staged_config.get('data_only'):
            chain.carry_scripts(staged_config, packet_dir / 'carried-scripts', home)

        config_ref = _write_json_exclusive(packet_dir / 'CHAIN-CONFIG.json', staged_config)
        chain.load_config(config_ref['path'], config_ref['sha256'])
        if here['write_pth'] is not None:       # #126 (A): last, so a refused staging leaves the interpreter as it was
            here['write_pth']()
    except (RestartRefused, chain.ChainStop, ValueError, OSError) as error:
        if 'packet_dir' in locals() and packet_dir is not None and packet_dir.exists():
            shutil.rmtree(packet_dir, ignore_errors=True)
        return _refused_result(
            str(error),
            home=home,
            earliest_affected_step=earliest_affected_step if isinstance(earliest_affected_step, str) else None,
            predicted_first_step=predicted_first_step,
            in_place=target_home is None or (home is not None and chain.same_path(Path(target_home), home)),
        )

    kept_saves = _effective_kept_saves(staged_config, staged_issue.get('package_change'), continuation=True)
    journal_target = str(packet_dir / 'journal' / 'CHAIN-JOURNAL.json')
    result = {
        'status': 'STAGED',
        'ok': True,
        'in_place': True,
        'home': str(home),
        'config': config_ref,
        'profile': earlier_profile_ref,
        'issue_record': issue_ref,
        'source_journal': {'path': str(journal_path), 'sha256': earlier_sha},
        'journal': journal_target,
        'earliest_affected_step': earliest_affected_step,
        'predicted_first_step': predicted_first_step,
        'actual_rerun_from': None,
        'rerun_from_mismatch': None,
        'package_change': pkg_change is not None,
        'kept_saves': kept_saves,
        'chain_exit': None,
        'reason': None,
        'error': None,
    }
    if not launch:
        return result
    return _launch_staged_chain(staged_config, config_ref, result, predicted_first_step)


class _JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise RestartRefused(message)


def main(argv=None):
    parser = _JsonArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--source-journal', required=True)
    parser.add_argument('--source-journal-sha256')
    parser.add_argument('--config-template', help='default: the configuration staged with the journal (#126)')
    parser.add_argument('--config-template-sha256')
    parser.add_argument('--package-root', help='default: the configuration package root, where an imported save now is (#126)')
    parser.add_argument('--earlier-package-root')
    parser.add_argument('--earliest-affected-step',
                        help='default: the first unfinished step of an unfinished save, package unchanged (#126)')
    parser.add_argument('--keeps-json')
    parser.add_argument('--target-home')
    parser.add_argument('--release-record')
    parser.add_argument('--release-sha256')
    parser.add_argument('--issue-record')
    parser.add_argument('--successor-grid', help='where the issue record\'s pinned successor grid is on this machine')
    parser.add_argument('--trust-owner-runtime', action='store_true',
                        help='restart an unmoved, unchanged save with the package and Python it names (without '
                             '--config-template); the default continues it as data on this machine\'s Atlas')
    parser.add_argument('--readers', '--reader', action='append', dest='readers')
    parser.add_argument('--reader-files-only', action='store_true')
    parser.add_argument('--extend-to', type=int)
    parser.add_argument('--bookings-json')
    launch_group = parser.add_mutually_exclusive_group()
    launch_group.add_argument('--launch', action='store_true')
    launch_group.add_argument('--no-launch', action='store_true')
    try:
        args = parser.parse_args(argv)
        imported = earlier_head = None
        _require(not (args.trust_owner_runtime and args.config_template is not None),
                 f'{OWNER} applies only without --config-template')
        if args.config_template is None or args.package_root is None:
            route = 'named' if args.config_template is not None else 'owner' if args.trust_owner_runtime else 'data'
            try:
                template, target, package, imported, earlier_head = _imported_defaults(
                    Path(os.path.abspath(args.source_journal)), args.source_journal_sha256, route=route,
                    package_root=args.package_root)
            except (chain.ChainStop, ValueError, OSError, KeyError, TypeError) as error:
                raise RestartRefused(f'the save cannot be imported from its journal: {error}') from None
            args.config_template = args.config_template or template
            args.target_home = args.target_home or target
            args.package_root = args.package_root or package
        if args.extend_to is not None:
            _require(args.release_record is None and args.release_sha256 is None,
                     'continuation refuses --release-record / --release-sha256')
            _require(not args.reader_files_only, 'continuation refuses --reader-files-only')
            result = stage_continuation(
                source_journal=args.source_journal,
                source_journal_sha256=args.source_journal_sha256,
                config_template=args.config_template,
                config_template_sha256=args.config_template_sha256,
                package_root=args.package_root,
                extend_to=args.extend_to,
                earlier_package_root=args.earlier_package_root,
                earliest_affected_step=args.earliest_affected_step,
                keeps=args.keeps_json,
                target_home=args.target_home,
                issue_record_path=args.issue_record,
                readers=args.readers,
                bookings=args.bookings_json,
                launch=bool(args.launch),
                imported=imported,
                earlier_head=earlier_head,
                successor_grid=args.successor_grid,
            )
        else:
            _require(args.bookings_json is None, '--bookings-json requires --extend-to')
            result = stage_restart(
                source_journal=args.source_journal,
                source_journal_sha256=args.source_journal_sha256,
                config_template=args.config_template,
                config_template_sha256=args.config_template_sha256,
                package_root=args.package_root,
                earliest_affected_step=args.earliest_affected_step,
                earlier_package_root=args.earlier_package_root,
                keeps=args.keeps_json,
                target_home=args.target_home,
                release_record=args.release_record,
                release_sha256=args.release_sha256,
                issue_record_path=args.issue_record,
                readers=args.readers,
                reader_files_only=args.reader_files_only,
                launch=bool(args.launch),
                imported=imported,
                earlier_head=earlier_head,
                successor_grid=args.successor_grid,
            )
    except (RestartRefused, SystemExit) as error:
        if isinstance(error, SystemExit):
            return error.code if isinstance(error.code, int) else 0
        result = _refused_result(str(error))
        print(json.dumps(result, sort_keys=True), flush=True)
        return 1

    print(json.dumps(result, sort_keys=True), flush=True)
    if result['chain_exit'] is not None:
        return result['chain_exit']
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
