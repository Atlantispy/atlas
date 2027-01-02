"""Assemble a relocatable Windows app; no installs, native edits or old-output overwrite."""
import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import tempfile
import zipfile

import prepare_python

ELECTRON_SHA256 = '11c395820a5aaa8ebcc0686b476d0ac98a730274ebfbdc8cf5538a7c2815cb5d'
_ELECTRON_VERSION = '44.4.5'
ROOT = Path(__file__).resolve().parents[1]
UI_FILES = '''index.html styles.css fonts.css app.mjs state.mjs views.mjs project.mjs
persistence.mjs image-source.mjs result-data.mjs saved-result.mjs job-ui.mjs
section-data.mjs section-ui.mjs new-world-data.mjs new-world-ui.mjs world-data.mjs
world-ui.mjs world-views.mjs world-structure-ui.mjs world-motion-ui.mjs
evolution-data.mjs evolution-ui.mjs evolution-views.mjs serve.mjs result-reader.mjs
job-manager.mjs view-reader.mjs new-world-bridge.mjs world-manager.mjs
evolution-manager.mjs native-launch.mjs bundle-data.mjs'''.split()
UI_PIN = ROOT / 'desktop' / 'ui-snapshot.json'      # tracked name -> SHA-256 pin of the UI owner's snapshot
UI_PIN_SCHEMA = 'atlas.desktop-ui-snapshot.v1'
BUILD_RECORD_SCHEMA = 'atlas.desktop-build-record.v1'
_BUILD_MANIFEST_SCHEMA = 'atlas.desktop-build.v1'
_PYTHON_PAYLOAD_SCHEMA = 'atlas.desktop-python-payload.v1'
_BUILD_RECORD_FIELDS = ('electron', 'python', 'ui', 'output')
_BUILD_RECORD_KEYS = frozenset(('schema', *_BUILD_RECORD_FIELDS))
_REUSE_RECORD_REQUIRED = frozenset(('schema', 'reuse_from', 'output'))
_REUSE_RECORD_ALLOWED = _REUSE_RECORD_REQUIRED | frozenset(('electron', 'python', 'ui'))
_LAUNCHER_FILES = ('package.json', 'main.cjs', 'runtime.cjs', 'smoke.cjs')
_LAUNCHER_RELS = frozenset(('README.md', *(f'resources/app/{name}' for name in _LAUNCHER_FILES)))
_ATLAS_PREFIX_GROUPS = (
    ('resources/app/ui/', 'ui'),
    ('resources/app/', 'launcher'),
    ('resources/atlas/', 'native'),
    ('resources/python/', 'python'),
)
_ATLAS_OWNED_DIRS = frozenset((
    'resources/app', 'resources/app/ui', 'resources/atlas', 'resources/python',
))
_RESERVED_DIR_RELS = frozenset(('resources', *_ATLAS_OWNED_DIRS))
_HEX_DIGITS = frozenset('0123456789abcdef')
W12_EXAMPLE = 'tectonics/examples/w12_column_case.py'


def _is_sha256(value):
    return type(value) is str and len(value) == 64 and all(ch in _HEX_DIGITS for ch in value)


def _is_clean_rel_posix(rel):
    if type(rel) is not str or not rel or '\x00' in rel or '\\' in rel or ':' in rel:
        return False
    posix = PurePosixPath(rel)
    return (bool(posix.parts)
            and not posix.is_absolute()
            and rel == posix.as_posix()
            and '.' not in posix.parts
            and '..' not in posix.parts)


digest = prepare_python.digest
plain_path = prepare_python.checked_path      # absolute, ``..`` collapsed, no link or junction on the way


def _read_bounded_json(path, *, limit=1 << 20, label='JSON file', missing_error=None):
    """Read a regular non-linked UTF-8 JSON file within limit, returning (parsed, sha256)."""
    file_path = plain_path(Path(path))
    try:
        info = file_path.stat()
    except FileNotFoundError:
        raise ValueError(missing_error or f'{label} is not a regular file: {file_path}') from None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(f'{label} is not a regular file: {file_path}')
    if info.st_size > limit:
        raise ValueError(f'{label} exceeds {limit} byte size limit.')
    with file_path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError(f'{label} exceeds {limit} byte size limit.')

    def reject_duplicate_keys(pairs):
        parsed = {}
        for key, value in pairs:
            if key in parsed:
                raise ValueError(f'Duplicate {label} key: {key}')
            parsed[key] = value
        return parsed

    def reject_constant(token):
        raise ValueError(f'Unsupported JSON constant in {label}: {token}')

    parsed = json.loads(
        raw.decode('utf-8'),
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=reject_constant,
    )
    return parsed, hashlib.sha256(raw).hexdigest()


def copy_file(source, target):
    if source.is_symlink() or source.is_junction() or not source.is_file():
        raise ValueError(f'Not a plain source file: {source.name}')
    target.parent.mkdir(parents=True, exist_ok=True)
    with source.open('rb') as incoming, target.open('xb') as outgoing:
        shutil.copyfileobj(incoming, outgoing)


def copy_tree(source, target, select=lambda p: True):
    for item in source.rglob('*'):
        if item.is_symlink() or item.is_junction():
            raise ValueError(f'Symlink in payload: {item.name}')
        if item.is_file() and '__pycache__' not in item.parts and select(item):
            copy_file(item, target / item.relative_to(source))


def load_ui_pin(pin=UI_PIN):
    """Load and validate desktop/ui-snapshot.json, returning (files, sha256)."""
    record, pin_sha256 = _read_bounded_json(
        pin,
        label='UI snapshot pin',
        missing_error=('No pinned UI snapshot: create desktop/ui-snapshot.json from the accepted '
                       "build's manifest (see desktop/README.md)."),
    )
    if type(record) is not dict or record.get('schema') != UI_PIN_SCHEMA:
        raise ValueError('Unsupported UI snapshot pin.')
    files = record.get('files')
    if type(files) is not dict or set(files) != set(UI_FILES):
        raise ValueError('The UI snapshot pin must list exactly the 33 UI files.')
    if any(not _is_sha256(sha) for sha in files.values()):
        raise ValueError('Unsupported UI snapshot pin.')
    return files, pin_sha256


def _verify_ui_files(ui, files):
    found = {}
    for name in UI_FILES:
        source = ui / name
        if source.is_symlink() or source.is_junction() or not source.is_file():
            raise ValueError(f'Not a plain UI file: {name}')
        found[name] = digest(source)
    changed = [name for name in UI_FILES if found[name] != files[name]]
    if changed:
        raise ValueError('UI files differ from the pinned snapshot: ' + ', '.join(changed))
    return found


def ui_snapshot(ui, pin=UI_PIN):
    """Digests of the 33 UI files, which must equal the pinned snapshot exactly; checked before any output."""
    files, _ = load_ui_pin(pin)
    return _verify_ui_files(ui, files)


def portable_sources(root):
    """Every git-tracked delivered checkout file, as repository-relative name -> source path.

    Include whole packages and requirements, consumer Python tools and JSON cases."""
    roots = ['tectonics/src/atlas_tectonics', 'tectonics/src/atlas_runtime.py', 'shared/src/atlas_shared',
             'tectonics/tools', 'tectonics/cases', 'tectonics/requirements']
    only = {'tectonics/tools/': '.py', 'tectonics/cases/': '.json'}
    benchmark = {
        'tectonics/tools/run/run_convection_r4_4.py',
        'tectonics/tools/run/import_tosi_case5b.py',
        'tectonics/tools/report/analyse_convection_r4_4.py',
        'tectonics/cases/convection_r4_4.json',
        'tectonics/cases/tosi_case5b_reference.json',
    }
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--', *roots],
                            check=True, capture_output=True).stdout.decode('utf-8').split(chr(0))
    payload = {name: plain_path(root / name) for name in listed
               if name and not name.startswith(('tectonics/tools/check/', 'tectonics/tools/report/visual_'))
               and name != 'tectonics/tools/report/_visual_staging.py' and name not in benchmark
               and '__pycache__' not in PurePosixPath(name).parts
               and all(name.endswith(suffix) for folder, suffix in only.items() if name.startswith(folder))}
    if not payload:
        raise ValueError('No tracked application sources.')
    return payload


def _write_build_manifest(output, files, *, inputs=None):
    manifest_path = output / 'build-manifest.json'
    manifest = {'schema': _BUILD_MANIFEST_SCHEMA, 'electron': _ELECTRON_VERSION,
                'status': 'WORKING NON-CANON', 'scientific_acceptance': False, 'files': files}
    if inputs is not None:
        manifest['inputs'] = inputs
    # Keep interrupted writes outside the launcher's inventory.
    fd, tmp_path = tempfile.mkstemp(prefix='.bm-', suffix='.tmp', dir=output.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            stream.write(json.dumps(manifest, indent=2) + '\n')
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp_path, manifest_path)
    except BaseException:
        Path(tmp_path).unlink(missing_ok=True)
        raise
    return manifest_path.stat().st_size


def seal(output, expected=None, *, inputs=None):
    count, _ = seal_totals(output, expected, inputs=inputs)
    return count


def seal_totals(output, expected=None, *, inputs=None, python_receipt=None):
    manifest_path = output / 'build-manifest.json'
    files, size = {}, 0
    python_sizes = {}
    for path in sorted(output.rglob('*')):
        if path == manifest_path:
            continue
        try:
            entry = path.stat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(entry.st_mode):
            name = path.relative_to(output).as_posix()
            files[name] = digest(path)
            if python_receipt is not None and name.startswith('resources/python/'):
                python_sizes[name] = entry.st_size
            size += entry.st_size
    if expected:
        mismatched = [name for name, sha in expected.items() if files.get(name) != sha]
        if mismatched:
            if any(name.startswith('resources/app/ui/') for name in mismatched):
                raise ValueError('Copied UI files differ from their pins.')
            raise ValueError('Delivered build files differ from their authenticated pins.')
    if python_receipt is not None:
        if 'resources/python/THIRD_PARTY_NOTICES.txt' not in python_sizes:
            raise ValueError('Python notices file is missing.')
        _verify_python_inventory(python_receipt, files, python_sizes)
    return len(files), size + _write_build_manifest(output, files, inputs=inputs)


def copy_native_payload(root, native, payload):
    for name, source in payload.items():
        copy_file(source, native / name)
    copy_file(plain_path(root / W12_EXAMPLE), native / W12_EXAMPLE)
    for name in ('LICENSE', 'LICENSING.md', 'tectonics/LICENSE', 'tectonics/pyproject.toml', 'shared/pyproject.toml'):
        copy_file(root / name, native / name)


def _parse_record_path(key, val):
    if type(val) is not str or not val.strip() or '\x00' in val:
        raise ValueError(f'Invalid build record path for {key}.')
    p = Path(val)
    if not p.is_absolute() or '..' in p.parts:
        raise ValueError(f'Build record path for {key} must be absolute without "..".')
    return p


def _load_build_record(path, *, allow_reuse):
    record, _ = _read_bounded_json(path, label='Build record')
    if type(record) is not dict or record.get('schema') != BUILD_RECORD_SCHEMA:
        raise ValueError('Unsupported or incomplete build record.')
    keys = set(record)
    if allow_reuse and 'reuse_from' in keys:
        if not (_REUSE_RECORD_REQUIRED <= keys <= _REUSE_RECORD_ALLOWED):
            raise ValueError('Unsupported or incomplete build record.')
    elif keys != _BUILD_RECORD_KEYS:
        raise ValueError('Unsupported or incomplete build record.')
    return tuple(
        _parse_record_path(key, record[key]) if key in record else None
        for key in (*_BUILD_RECORD_FIELDS, 'reuse_from')
    )


def load_build_record(path):
    """Read and validate a 5-field atlas.desktop-build-record.v1 JSON file."""
    return _load_build_record(path, allow_reuse=False)[:4]


def load_build_record_inputs(path):
    """Read and validate an atlas.desktop-build-record.v1 JSON file, permitting reuse_from."""
    return _load_build_record(path, allow_reuse=True)


def _partition_prior_manifest(prior, *, label='prior build manifest'):
    if not prior.is_dir():
        raise ValueError(f'Prior build directory is missing: {prior}')
    manifest, _ = _read_bounded_json(
        prior / 'build-manifest.json', limit=16 << 20, label=label,
    )
    if (type(manifest) is not dict
            or manifest.get('schema') != _BUILD_MANIFEST_SCHEMA
            or manifest.get('electron') != _ELECTRON_VERSION):
        raise ValueError('Unsupported prior build manifest.')
    files = manifest.get('files')
    if type(files) is not dict or not files or 'Atlas.exe' not in files:
        raise ValueError('Incomplete prior build manifest.')
    seen_lower = set()
    groups = {'ui': [], 'launcher': [], 'native': [], 'python': [], 'electron': []}
    for rel, sha in files.items():
        if not _is_clean_rel_posix(rel) or not _is_sha256(sha):
            raise ValueError('Invalid entry in prior build manifest.')
        lowered = rel.lower()
        if (lowered in seen_lower
                or lowered == 'build-manifest.json'
                or lowered in _RESERVED_DIR_RELS):
            raise ValueError('Invalid entry in prior build manifest.')
        seen_lower.add(lowered)
        if lowered == 'readme.md':
            if rel != 'README.md':
                raise ValueError('Invalid entry in prior build manifest.')
            groups['launcher'].append(rel)
            continue
        for prefix, group in _ATLAS_PREFIX_GROUPS:
            if lowered.startswith(prefix):
                if not rel.startswith(prefix):
                    raise ValueError('Invalid entry in prior build manifest.')
                groups[group].append(rel)
                break
        else:
            groups['electron'].append(rel)
    return manifest, files, groups


def _inspect_electron_zip(electron_path):
    if not electron_path.is_file():
        raise ValueError(f'Electron archive is not a regular file: {electron_path}')
    if digest(electron_path) != ELECTRON_SHA256:
        raise ValueError('Electron checksum mismatch.')
    seen_lower, file_lower, dir_lower = set(), set(), set()
    has_electron_exe = False
    with zipfile.ZipFile(electron_path) as archive:
        for info in archive.infolist():
            if stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('Unsafe Electron archive member.')
            raw_name = info.filename
            is_dir = info.is_dir()
            name = raw_name[:-1] if is_dir and raw_name.endswith('/') else raw_name
            if not _is_clean_rel_posix(name):
                raise ValueError('Unsafe Electron archive member.')
            lower_name = name.lower()
            if is_dir:
                if lower_name in ('electron.exe', 'atlas.exe'):
                    raise ValueError('Unsafe Electron archive member.')
                rel = name
            elif lower_name == 'atlas.exe':
                raise ValueError('Unsafe Electron archive member.')
            elif lower_name == 'electron.exe':
                if name != 'electron.exe':
                    raise ValueError('Unsafe Electron archive member.')
                rel = 'Atlas.exe'
                has_electron_exe = True
            else:
                rel = name
            lowered = rel.lower()
            if lowered in seen_lower:
                raise ValueError('Duplicate or case-colliding Electron archive member.')
            seen_lower.add(lowered)
            if (lowered in ('build-manifest.json', 'readme.md')
                    or lowered in _ATLAS_OWNED_DIRS
                    or any(lowered.startswith(prefix) for prefix, _ in _ATLAS_PREFIX_GROUPS)
                    or (lowered == 'resources' and (not is_dir or name != 'resources'))):
                raise ValueError('Electron archive collides with Atlas-owned build paths.')
            for parent in PurePosixPath(rel).parents:
                parent_rel = parent.as_posix()
                if parent_rel != '.':
                    dir_lower.add(parent_rel.lower())
            if is_dir:
                dir_lower.add(lowered)
            else:
                file_lower.add(lowered)
    if file_lower & dir_lower:
        raise ValueError('Electron archive mixes file and directory paths.')
    if not has_electron_exe:
        raise ValueError('Electron archive does not contain electron.exe.')


def _check_python_receipt(receipt, pins):
    packages = receipt.get('packages') if type(receipt) is dict else None
    if type(receipt) is not dict or receipt.get('schema') != _PYTHON_PAYLOAD_SCHEMA or type(packages) is not list:
        raise ValueError('Python payload does not match the receiving Windows requirements.')
    versions = {}
    for package in packages:
        if type(package) is not dict or type(package.get('name')) is not str or type(package.get('version')) is not str:
            raise ValueError('Python payload does not match the receiving Windows requirements.')
        if package['name'] in versions:
            raise ValueError('Python payload does not match the receiving Windows requirements.')
        versions[package['name']] = package['version']
    if any(versions.get(name) != version for name, version in pins.items()):
        raise ValueError('Python payload does not match the receiving Windows requirements.')
    if not _is_sha256(receipt.get('copied_inventory_sha256')):
        raise ValueError('Python payload has no valid inventory. Prepare the Python folder again.')


def _verify_prior_python(prior, prior_files, python_rels, pins):
    python_set = set(python_rels)
    receipt_rel = 'resources/python/atlas-python-payload.json'
    notices_rel = 'resources/python/THIRD_PARTY_NOTICES.txt'
    if receipt_rel not in python_set or notices_rel not in python_set:
        raise ValueError('Prior Python payload is incomplete.')
    if not plain_path(prior / notices_rel).is_file():
        raise ValueError('Prior Python notices file is missing.')
    receipt, sha = _read_bounded_json(
        prior / receipt_rel, limit=16 << 20, label='Python payload receipt',
    )
    if sha != prior_files[receipt_rel]:
        raise ValueError('Prior Python payload receipt differs from prior build manifest.')
    _check_python_receipt(receipt, pins)
    sizes = {}
    for rel in python_set - {receipt_rel, notices_rel}:
        item = plain_path(prior / rel)
        try:
            info = item.stat()
        except FileNotFoundError:
            raise ValueError(f'Missing prior Python file: {rel}') from None
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f'Not a regular prior Python file: {rel}')
        sizes[rel] = info.st_size
    _verify_python_inventory(receipt, prior_files, sizes)
    return receipt, sha


def _verify_python_inventory(receipt, files, sizes):
    file_count = receipt.get('copied_file_count')
    total_bytes = receipt.get('copied_bytes')
    inv_sha = receipt['copied_inventory_sha256']
    interp_sha = receipt.get('interpreter_sha256')
    if (type(file_count) is not int or file_count < 0
            or type(total_bytes) is not int or total_bytes < 0
            or not _is_sha256(interp_sha)
            or interp_sha != files.get('resources/python/python.exe')):
        raise ValueError('Python payload receipt failed authentication.')
    # prepare_python generates RECORD after copying the payload. The build
    # manifest still pins each generated file through copy and final sealing.
    generated = 0
    data_rels = []
    data_bytes = 0
    for rel in sorted(sizes):
        if rel in ('resources/python/atlas-python-payload.json', 'resources/python/THIRD_PARTY_NOTICES.txt'):
            continue
        item = PurePosixPath(rel)
        if ('distribution_count' in receipt and item.name == 'RECORD'
                and item.parent.name.endswith('.dist-info')
                and item.parent.parent == PurePosixPath('resources/python/Lib/site-packages')):
            generated += 1
            continue
        data_rels.append(rel)
        data_bytes += sizes[rel]
    count = receipt.get('distribution_count', 0)
    if type(count) is not int or generated != count:
        raise ValueError('Python payload wheel record count mismatch.')
    if len(data_rels) != file_count or data_bytes != total_bytes:
        raise ValueError('Python payload size or count mismatch.')
    inventory = '\n'.join(
        f'{rel.removeprefix("resources/python/")}\0{files[rel]}\0{sizes[rel]}'
        for rel in data_rels
    )
    if hashlib.sha256(inventory.encode('utf-8')).hexdigest() != inv_sha:
        raise ValueError('Python payload inventory mismatch.')


def _copy_reused(source_root, target_root, rels):
    for rel in rels:
        parts = PurePosixPath(rel).parts
        copy_file(source_root.joinpath(*parts), target_root.joinpath(*parts))


def _resolve_electron(electron_arg, prior, groups, prior_electron_sha):
    if electron_arg is not None:
        _inspect_electron_zip(electron_arg)
        return False
    if prior_electron_sha != ELECTRON_SHA256:
        raise ValueError('Prior build manifest lacks matching inputs.electron_sha256.')
    for rel in groups['electron']:
        if not plain_path(prior.joinpath(*PurePosixPath(rel).parts)).is_file():
            raise ValueError(f'Missing prior Electron file: {rel}')
    return True


def _resolve_python(python_arg, prior, prior_files, groups, pins):
    if python_arg is not None:
        if not python_arg.is_dir():
            raise ValueError('Python payload must be a directory.')
        receipt, payload_sha = _read_bounded_json(
            python_arg / 'atlas-python-payload.json', limit=16 << 20, label='Python payload receipt',
        )
        _check_python_receipt(receipt, pins)
        return False, receipt, payload_sha
    receipt, payload_sha = _verify_prior_python(prior, prior_files, groups['python'], pins)
    return True, receipt, payload_sha


def _resolve_ui(ui_arg, prior, prior_files, groups, pin_files):
    if ui_arg is not None:
        return _verify_ui_files(ui_arg, pin_files)
    if set(groups['ui']) != {f'resources/app/ui/{name}' for name in UI_FILES}:
        raise ValueError('Prior UI snapshot does not match the 33 UI files.')
    if any(prior_files[f'resources/app/ui/{name}'] != pin_files[name] for name in UI_FILES):
        raise ValueError('Prior UI files differ from the pinned snapshot.')
    for rel in groups['ui']:
        if not plain_path(prior.joinpath(*PurePosixPath(rel).parts)).is_file():
            raise ValueError(f'Not a plain prior UI file: {rel}')
    return pin_files


def _refresh_launcher(output):
    manifest, prior_files, _ = _partition_prior_manifest(output, label='build manifest')
    preserved = {rel: sha for rel, sha in prior_files.items() if rel not in _LAUNCHER_RELS}
    manifest_path = output / 'build-manifest.json'
    verified_files = {}
    for path in sorted(output.rglob('*')):
        if path.is_symlink() or path.is_junction():
            raise ValueError('Linked build paths are unsupported.')
        if path == manifest_path:
            continue
        rel = path.relative_to(output).as_posix()
        if rel in _LAUNCHER_RELS:
            continue
        entry = path.lstat()
        if stat.S_ISREG(entry.st_mode):
            verified_files[rel] = digest(path)
    if verified_files != preserved:
        raise ValueError('Delivered build files differ from their authenticated pins.')
    launcher_targets = [
        ('resources/app/' + name, ROOT / 'desktop' / name, plain_path(output / 'resources' / 'app' / name))
        for name in _LAUNCHER_FILES
    ]
    launcher_targets.append(('README.md', ROOT / 'desktop' / 'README.md', plain_path(output / 'README.md')))
    for rel, source, target in launcher_targets:
        shutil.copyfile(source, target)
        verified_files[rel] = digest(target)
    ordered_files = dict(sorted(verified_files.items()))
    _write_build_manifest(output, ordered_files, inputs=manifest.get('inputs'))
    print(json.dumps({'status': 'launcher refreshed', 'files': len(ordered_files)}))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in (*_BUILD_RECORD_FIELDS, 'reuse_from'):
        parser.add_argument('--' + name.replace('_', '-'), type=Path)
    parser.add_argument('--build-record', type=Path, help='JSON build record naming electron, python, ui and output')
    parser.add_argument('--refresh-launcher', type=Path, help='Update only desktop-owned files of an existing development build')
    args = parser.parse_args(argv)
    has_build_inputs = any(getattr(args, name) is not None for name in _BUILD_RECORD_FIELDS)
    if args.refresh_launcher is not None:
        if args.build_record is not None or args.reuse_from is not None or has_build_inputs:
            parser.error('--refresh-launcher cannot be combined with build inputs, --reuse-from or --build-record')
        _refresh_launcher(plain_path(args.refresh_launcher))
        return
    if args.build_record is not None:
        if args.reuse_from is not None or has_build_inputs:
            parser.error('--build-record cannot be combined with --electron, --python, --ui, --output or --reuse-from')
        args.electron, args.python, args.ui, args.output, args.reuse_from = load_build_record_inputs(args.build_record)
    elif args.reuse_from is None and any(getattr(args, name) is None for name in _BUILD_RECORD_FIELDS):
        parser.error('--electron, --python, --ui and --output (or --build-record) are required for a new build')
    elif args.output is None:
        parser.error('--output is required when using --reuse-from')
    for name in (*_BUILD_RECORD_FIELDS, 'reuse_from'):
        value = getattr(args, name)
        if value is not None:
            setattr(args, name, plain_path(value))
    if args.output.exists():
        raise ValueError('Use a new output directory; existing builds are never removed.')
    copied_roots = [ROOT / 'shared/src', ROOT / W12_EXAMPLE]
    copied_roots += [ROOT / 'tectonics' / p for p in ['src', 'tools', 'cases', 'requirements']]
    copied_roots += [p for p in (args.python, args.ui, args.reuse_from) if p is not None]
    if any(args.output.is_relative_to(p) or p.is_relative_to(args.output) for p in copied_roots):
        raise ValueError('Build output must not overlap copied source trees.')
    prior = args.reuse_from
    prior_manifest = prior_files = groups = None
    prior_electron_sha = None
    if prior is not None:
        prior_manifest, prior_files, groups = _partition_prior_manifest(prior)
        prior_inputs = prior_manifest.get('inputs')
        if type(prior_inputs) is dict:
            prior_electron_sha = prior_inputs.get('electron_sha256')
    reuse_electron = _resolve_electron(args.electron, prior, groups, prior_electron_sha)
    pins = prepare_python.requirements([ROOT / 'tectonics/requirements/windows-amd64-cp312-core.txt'])
    reuse_python, python_receipt, payload_sha256 = _resolve_python(args.python, prior, prior_files, groups, pins)
    pin_files, ui_pin_sha256 = load_ui_pin(UI_PIN)
    pinned_ui = _resolve_ui(args.ui, prior, prior_files, groups, pin_files)
    payload = portable_sources(ROOT)
    expected = {f'resources/app/ui/{name}': sha for name, sha in pinned_ui.items()}
    if reuse_electron:
        expected.update({rel: prior_files[rel] for rel in groups['electron']})
    if reuse_python:
        expected.update({rel: prior_files[rel] for rel in groups['python']})
    else:
        expected['resources/python/atlas-python-payload.json'] = payload_sha256
    args.output.mkdir(parents=True)
    if reuse_electron:
        _copy_reused(prior, args.output, groups['electron'])
    else:
        with zipfile.ZipFile(args.electron) as archive:
            archive.extractall(args.output)
        (args.output / 'electron.exe').rename(args.output / 'Atlas.exe')
    app = args.output / 'resources' / 'app'
    for name in _LAUNCHER_FILES:
        copy_file(ROOT / 'desktop' / name, app / name)
    # UI is the owner's pinned source snapshot, with tests/private records excluded.
    ui_source = args.ui if args.ui is not None else prior / 'resources' / 'app' / 'ui'
    for name in UI_FILES:
        copy_file(ui_source / name, app / 'ui' / name)
    native = args.output / 'resources' / 'atlas'
    copy_native_payload(ROOT, native, payload)
    copy_file(ROOT / 'desktop' / 'README.md', args.output / 'README.md')
    if reuse_python:
        _copy_reused(prior, args.output, groups['python'])
    else:
        copy_tree(args.python, args.output / 'resources' / 'python')
    # Bind this build's actual delivered bytes; no historical receipt is repinned.
    inputs = {
        'electron_sha256': ELECTRON_SHA256,
        'ui_snapshot': {'path': 'desktop/ui-snapshot.json', 'schema': UI_PIN_SCHEMA, 'sha256': ui_pin_sha256},
        'python_payload_sha256': payload_sha256,
        'python_inventory_sha256': python_receipt['copied_inventory_sha256'],
    }
    count, size = seal_totals(args.output, expected, inputs=inputs,
                              python_receipt=None if reuse_python else python_receipt)
    print(json.dumps({'status': 'built', 'files': count,
                      'bytes': size,
                      'executable': str(args.output / 'Atlas.exe')}))


if __name__ == '__main__':
    main()
