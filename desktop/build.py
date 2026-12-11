"""Assemble a relocatable Windows app; no installs, native edits or old-output overwrite."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import stat
import subprocess
import zipfile

ELECTRON_SHA256 = '11c395820a5aaa8ebcc0686b476d0ac98a730274ebfbdc8cf5538a7c2815cb5d'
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
_BUILD_RECORD_FIELDS = ('electron', 'python', 'ui', 'output')
_BUILD_RECORD_KEYS = frozenset(('schema', *_BUILD_RECORD_FIELDS))
W12_EXAMPLE = 'tectonics/examples/w12_column_case.py'


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def plain_path(path):
    path = path.absolute()
    for part in (path, *path.parents):
        if part.is_symlink() or part.is_junction():
            raise ValueError('Linked build paths are unsupported.')
    return path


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


def ui_snapshot(ui, pin=UI_PIN):
    """Digests of the 33 UI files, which must equal the pinned snapshot exactly; checked before any output."""
    try:
        record = json.loads(pin.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise ValueError('No pinned UI snapshot: create desktop/ui-snapshot.json from the accepted '
                         "build's manifest (see desktop/README.md).") from None
    if type(record) is not dict or record.get('schema') != UI_PIN_SCHEMA:
        raise ValueError('Unsupported UI snapshot pin.')
    files = record.get('files')
    if type(files) is not dict or sorted(files) != sorted(UI_FILES):
        raise ValueError('The UI snapshot pin must list exactly the 33 UI files.')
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


def portable_sources(root):
    """Every git-tracked file of the application packages, as repository-relative name -> source path."""
    roots = ['tectonics/src/atlas_tectonics', 'tectonics/src/atlas_runtime.py', 'shared/src/atlas_shared']
    listed = subprocess.run(['git', '-C', str(root), 'ls-files', '-z', '--', *roots],
                            check=True, capture_output=True).stdout.decode('utf-8').split(chr(0))
    payload = {name: plain_path(root / name) for name in listed
               if name and '__pycache__' not in PurePosixPath(name).parts}
    if not payload:
        raise ValueError('No tracked application sources.')
    return payload


def seal(output, expected=None):
    count, _ = seal_totals(output, expected)
    return count


def seal_totals(output, expected=None):
    manifest_path = output / 'build-manifest.json'
    files, size = {}, 0
    for path in sorted(output.rglob('*')):
        if path == manifest_path:
            continue
        try:
            entry = path.stat()
        except FileNotFoundError:
            continue
        if stat.S_ISREG(entry.st_mode):
            files[path.relative_to(output).as_posix()] = digest(path)
            size += entry.st_size
    if expected and any(files.get(name) != sha for name, sha in expected.items()):
        raise ValueError('Copied UI files differ from their pins.')
    manifest = {'schema': 'atlas.desktop-build.v1', 'electron': '44.4.5',
                'status': 'WORKING NON-CANON', 'scientific_acceptance': False, 'files': files}
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    return len(files), size + manifest_path.stat().st_size


def copy_native_payload(root, native, payload):
    for name, source in payload.items():
        copy_file(source, native / name)
    copy_tree(root / 'tectonics/tools', native / 'tectonics/tools', lambda p: p.suffix == '.py')
    copy_file(plain_path(root / W12_EXAMPLE), native / W12_EXAMPLE)
    copy_tree(root / 'tectonics/cases', native / 'tectonics/cases', lambda p: p.suffix == '.json')
    copy_tree(root / 'tectonics/requirements', native / 'tectonics/requirements')
    for name in ('LICENSE', 'LICENSING.md', 'tectonics/LICENSE', 'tectonics/pyproject.toml', 'shared/pyproject.toml'):
        copy_file(root / name, native / name)


def load_build_record(path):
    """Read and validate a 5-field atlas.desktop-build-record.v1 JSON file."""
    limit = 1 << 20
    record_path = plain_path(Path(path))
    if not record_path.is_file():
        raise ValueError(f'Build record is not a regular file: {record_path}')
    if record_path.stat().st_size > limit:
        raise ValueError('Build record exceeds 1 MiB size limit.')
    with record_path.open('rb') as stream:
        raw = stream.read(limit + 1)
    if len(raw) > limit:
        raise ValueError('Build record exceeds 1 MiB size limit.')

    def reject_duplicate_keys(pairs):
        parsed = {}
        for key, value in pairs:
            if key in parsed:
                raise ValueError(f'Duplicate build record key: {key}')
            parsed[key] = value
        return parsed

    def reject_constant(token):
        raise ValueError(f'Unsupported JSON constant in build record: {token}')

    record = json.loads(
        raw.decode('utf-8'),
        object_pairs_hook=reject_duplicate_keys,
        parse_constant=reject_constant,
    )
    if type(record) is not dict or set(record) != _BUILD_RECORD_KEYS or record['schema'] != BUILD_RECORD_SCHEMA:
        raise ValueError('Unsupported or incomplete build record.')
    paths = []
    for key in _BUILD_RECORD_FIELDS:
        val = record[key]
        if type(val) is not str or not val.strip() or '\x00' in val:
            raise ValueError(f'Invalid build record path for {key}.')
        p = Path(val)
        if not p.is_absolute() or '..' in p.parts:
            raise ValueError(f'Build record path for {key} must be absolute without "..".')
        paths.append(p)
    return tuple(paths)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in _BUILD_RECORD_FIELDS:
        parser.add_argument('--' + name, type=Path)
    parser.add_argument('--build-record', type=Path, help='JSON build record naming electron, python, ui and output')
    parser.add_argument('--refresh-launcher', type=Path, help='Update only desktop-owned files of an existing development build')
    args = parser.parse_args(argv)
    has_build_inputs = any(getattr(args, name) is not None for name in _BUILD_RECORD_FIELDS)
    if args.refresh_launcher is not None:
        if args.build_record is not None or has_build_inputs:
            parser.error('--refresh-launcher cannot be combined with build inputs or --build-record')
        output = plain_path(args.refresh_launcher)
        manifest = json.loads((output / 'build-manifest.json').read_text(encoding='utf-8'))
        if manifest.get('schema') != 'atlas.desktop-build.v1' or digest(output / 'Atlas.exe') != manifest['files']['Atlas.exe']:
            raise ValueError('Not the expected existing Atlas development build.')
        for name in ['package.json', 'main.cjs', 'runtime.cjs', 'smoke.cjs']:
            target = plain_path(output / 'resources' / 'app' / name)
            shutil.copyfile(ROOT / 'desktop' / name, target)
        shutil.copyfile(ROOT / 'desktop' / 'README.md', plain_path(output / 'README.md'))
        print(json.dumps({'status': 'launcher refreshed', 'files': seal(output)}))
        return
    if args.build_record is not None:
        if has_build_inputs:
            parser.error('--build-record cannot be combined with --electron, --python, --ui or --output')
        args.electron, args.python, args.ui, args.output = load_build_record(args.build_record)
    elif any(getattr(args, name) is None for name in _BUILD_RECORD_FIELDS):
        parser.error('--electron, --python, --ui and --output (or --build-record) are required for a new build')
    for name in _BUILD_RECORD_FIELDS:
        setattr(args, name, plain_path(getattr(args, name)))
    if args.output.exists():
        raise ValueError('Use a new output directory; existing builds are never removed.')
    copied_roots = [args.python, args.ui, ROOT / 'shared/src', ROOT / W12_EXAMPLE]
    copied_roots += [ROOT / 'tectonics' / p for p in ['src', 'tools', 'cases', 'requirements']]
    if any(args.output.is_relative_to(p) or p.is_relative_to(args.output) for p in copied_roots):
        raise ValueError('Build output must not overlap copied source trees.')
    if digest(args.electron) != ELECTRON_SHA256:
        raise ValueError('Electron checksum mismatch.')
    from prepare_python import requirements
    pins = requirements([ROOT / 'tectonics/requirements/windows-amd64-cp312-core.txt'])
    python_receipt = json.loads(plain_path(args.python / 'atlas-python-payload.json').read_bytes())
    versions = {package['name']: package['version'] for package in python_receipt['packages']}
    if (python_receipt['schema'] != 'atlas.desktop-python-payload.v1'
            or any(versions.get(name) != version for name, version in pins.items())):
        raise ValueError('Python payload does not match the receiving Windows requirements.')
    pinned_ui = ui_snapshot(args.ui)
    payload = portable_sources(ROOT)
    args.output.mkdir(parents=True)
    with zipfile.ZipFile(args.electron) as archive:
        for info in archive.infolist():
            path = Path(info.filename)
            if path.is_absolute() or '..' in path.parts or ':' in info.filename or stat.S_ISLNK(info.external_attr >> 16):
                raise ValueError('Unsafe Electron archive member.')
        archive.extractall(args.output)
    (args.output / 'electron.exe').rename(args.output / 'Atlas.exe')
    app = args.output / 'resources' / 'app'
    for name in ['package.json', 'main.cjs', 'runtime.cjs', 'smoke.cjs']:
        copy_file(ROOT / 'desktop' / name, app / name)
    # UI is the owner's pinned source snapshot, with tests/private records excluded.
    for name in UI_FILES:
        copy_file(args.ui / name, app / 'ui' / name)
    native = args.output / 'resources' / 'atlas'
    copy_native_payload(ROOT, native, payload)
    copy_file(ROOT / 'desktop' / 'README.md', args.output / 'README.md')
    copy_tree(args.python, args.output / 'resources' / 'python')
    # Bind this build's actual delivered bytes; no historical receipt is repinned.
    expected = {f'resources/app/ui/{name}': sha for name, sha in pinned_ui.items()}
    count, size = seal_totals(args.output, expected)
    print(json.dumps({'status': 'built', 'files': count,
                      'bytes': size,
                      'executable': str(args.output / 'Atlas.exe')}))


if __name__ == '__main__':
    main()
