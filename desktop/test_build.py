"""Small copy-boundary tests; do not assemble a second complete runtime."""
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import warnings
import zipfile

import prepare_python

SPEC = importlib.util.spec_from_file_location('desktop_build', Path(__file__).with_name('build.py'))
build = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(build)


class BuildTests(unittest.TestCase):
    def test_copy_preserves_scientific_source_bytes_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source, target = root / 'source.py', root / 'out' / 'copy.py'
            source.write_bytes(b'# source\r\nx = -0.0\r\n')
            build.copy_file(source, target)
            self.assertEqual(source.read_bytes(), target.read_bytes())
            with self.assertRaises(FileExistsError):
                build.copy_file(source, target)

    def test_tree_excludes_bytecode_and_unselected_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / 'source'
            (source / '__pycache__').mkdir(parents=True)
            (source / 'a.py').write_text('x = 1\n')
            (source / 'private.txt').write_text('not selected')
            (source / '__pycache__' / 'a.pyc').write_bytes(b'cached')
            build.copy_tree(source, root / 'out', lambda p: p.suffix == '.py')
            self.assertEqual([p.name for p in (root / 'out').iterdir()], ['a.py'])

    def test_ui_contract_is_explicit_and_unique(self):
        self.assertEqual(len(build.UI_FILES), 33)
        self.assertEqual(len(set(build.UI_FILES)), 33)
        self.assertIn('native-launch.mjs', build.UI_FILES)
        self.assertIn('bundle-data.mjs', build.UI_FILES)
        self.assertTrue(all('/' not in name and not name.endswith('.test.mjs') for name in build.UI_FILES))

    def test_ui_snapshot_must_match_its_pin_before_any_output(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            ui = root / 'ui'
            ui.mkdir()
            for name in build.UI_FILES:
                (ui / name).write_bytes(name.encode())
            pin = root / 'ui-snapshot.json'
            record = {'schema': build.UI_PIN_SCHEMA,
                      'files': {name: build.digest(ui / name) for name in build.UI_FILES}}
            pin.write_text(json.dumps(record), encoding='utf-8')
            self.assertEqual(build.ui_snapshot(ui, pin), record['files'])
            (ui / 'serve.mjs').write_bytes(b'edited')
            with self.assertRaisesRegex(ValueError, 'serve.mjs'):
                build.ui_snapshot(ui, pin)
            (ui / 'serve.mjs').unlink()
            with self.assertRaisesRegex(ValueError, 'Not a plain UI file: serve.mjs'):
                build.ui_snapshot(ui, pin)
            (ui / 'serve.mjs').write_bytes(b'serve.mjs')
            del record['files']['bundle-data.mjs']
            pin.write_text(json.dumps(record), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'exactly the 33'):
                build.ui_snapshot(ui, pin)
            with self.assertRaisesRegex(ValueError, 'No pinned UI snapshot'):
                build.ui_snapshot(ui, root / 'absent.json')
        self.assertEqual(build.UI_PIN, build.ROOT / 'desktop' / 'ui-snapshot.json')

    def test_build_manifest_tracks_delivered_bytes_not_itself(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            file = root / 'Atlas.exe'
            file.write_bytes(b'fixture')
            self.assertEqual(build.seal(root), 1)
            record = json.loads((root / 'build-manifest.json').read_text())
            self.assertEqual(record['files'], {'Atlas.exe': build.digest(file)})
            file.write_bytes(b'changed development fixture')
            count, size = build.seal_totals(root)
            self.assertEqual(count, 1)
            self.assertEqual(size, file.stat().st_size + (root / 'build-manifest.json').stat().st_size)
            current = json.loads((root / 'build-manifest.json').read_text())
            self.assertNotEqual(record['files']['Atlas.exe'], current['files']['Atlas.exe'])

    def test_load_build_record_accepts_valid_record(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            expected = tuple(root / name for name in ('electron.zip', 'python', 'ui', 'out'))
            record_path = root / 'build-record.json'
            payload = {'schema': build.BUILD_RECORD_SCHEMA,
                       'electron': str(expected[0]), 'python': str(expected[1]),
                       'ui': str(expected[2]), 'output': str(expected[3])}
            record_path.write_text(json.dumps(payload), encoding='utf-8')
            loaded = build.load_build_record(record_path)
            self.assertEqual(loaded, expected)
            self.assertTrue(all(isinstance(item, Path) for item in loaded))

    def test_load_build_record_refuses_invalid_inputs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            valid = {'schema': build.BUILD_RECORD_SCHEMA,
                     'electron': str(root / 'electron.zip'), 'python': str(root / 'python'),
                     'ui': str(root / 'ui'), 'output': str(root / 'out')}
            valid_bytes = json.dumps(valid).encode('utf-8')

            with self.subTest('missing'):
                with self.assertRaises(ValueError):
                    build.load_build_record(root / 'missing.json')

            directory = root / 'record-dir'
            directory.mkdir()
            with self.subTest('directory'):
                with self.assertRaises(ValueError):
                    build.load_build_record(directory)

            record_path = root / 'record.json'
            raw_cases = [
                ('oversized', valid_bytes + b' ' * ((1 << 20) + 1 - len(valid_bytes))),
                ('non-utf-8', b'\xff\xfe' + valid_bytes),
                ('malformed', b'{"schema": '),
                ('non-object', b'[]'),
                ('duplicate-key', (
                    f'{{"schema": {json.dumps(build.BUILD_RECORD_SCHEMA)}, '
                    f'"electron": {json.dumps(valid["electron"])}, '
                    f'"electron": {json.dumps(valid["electron"])}, '
                    f'"python": {json.dumps(valid["python"])}, '
                    f'"ui": {json.dumps(valid["ui"])}, '
                    f'"output": {json.dumps(valid["output"])}}}'
                ).encode('utf-8')),
                ('nan', (
                    f'{{"schema": {json.dumps(build.BUILD_RECORD_SCHEMA)}, '
                    f'"electron": NaN, "python": {json.dumps(valid["python"])}, '
                    f'"ui": {json.dumps(valid["ui"])}, "output": {json.dumps(valid["output"])}}}'
                ).encode('utf-8')),
                ('infinity', (
                    f'{{"schema": {json.dumps(build.BUILD_RECORD_SCHEMA)}, '
                    f'"electron": Infinity, "python": {json.dumps(valid["python"])}, '
                    f'"ui": {json.dumps(valid["ui"])}, "output": {json.dumps(valid["output"])}}}'
                ).encode('utf-8')),
            ]
            for label, content in raw_cases:
                with self.subTest(label):
                    record_path.write_bytes(content)
                    with self.assertRaises(ValueError):
                        build.load_build_record(record_path)

            dict_cases = [
                ('wrong-schema', {**valid, 'schema': 'atlas.desktop-build-record.v2'}),
                ('extra-key', {**valid, 'extra': 'unused'}),
                ('missing-key', {k: v for k, v in valid.items() if k != 'output'}),
                ('empty-path', {**valid, 'ui': ''}),
                ('whitespace-path', {**valid, 'ui': '   \t\n'}),
                ('non-str-path', {**valid, 'python': 123}),
                ('nul-byte-path', {**valid, 'electron': str(root / 'a\x00b')}),
                ('relative-path', {**valid, 'electron': 'relative/electron.zip'}),
                ('parent-traversal', {**valid, 'output': str(root / 'a' / '..' / 'out')}),
            ]
            for label, payload in dict_cases:
                with self.subTest(label):
                    record_path.write_text(json.dumps(payload), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        build.load_build_record(record_path)

            record_path.write_bytes(valid_bytes)
            with self.subTest('symlink-record'):
                with patch.object(Path, 'is_symlink', lambda p: p.name == 'record.json'):
                    with self.assertRaisesRegex(ValueError, 'Linked'):
                        build.load_build_record(record_path)

            linked_dir = root / 'linked'
            linked_dir.mkdir()
            linked_record = linked_dir / 'record.json'
            linked_record.write_bytes(valid_bytes)
            with self.subTest('junction-ancestor'):
                with patch.object(Path, 'is_junction', lambda p: p.name == 'linked'):
                    with self.assertRaisesRegex(ValueError, 'Linked'):
                        build.load_build_record(linked_record)

    def test_main_build_record_mutual_exclusion_and_routing(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            electron = root / 'electron.zip'
            python = root / 'python'
            ui = root / 'ui'
            output = root / 'out'
            record_path = root / 'build-record.json'

            def write_record(out_path):
                record_path.write_text(json.dumps({
                    'schema': build.BUILD_RECORD_SCHEMA,
                    'electron': str(electron), 'python': str(python),
                    'ui': str(ui), 'output': str(out_path),
                }), encoding='utf-8')

            write_record(output)
            bad_cli = [
                ['--build-record', str(record_path), '--electron', str(electron)],
                ['--build-record', str(record_path), '--electron', ''],
                ['--build-record', str(record_path), '--python', str(python)],
                ['--build-record', str(record_path), '--ui', str(ui)],
                ['--build-record', str(record_path), '--output', str(output)],
                ['--build-record', str(record_path), '--refresh-launcher', str(output)],
                ['--refresh-launcher', str(output), '--electron', str(electron)],
                [],
                ['--electron', str(electron), '--python', str(python), '--ui', str(ui)],
            ]
            for argv in bad_cli:
                with self.subTest(argv=argv), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        build.main(argv)
                    self.assertEqual(cm.exception.code, 2)

            output.mkdir()
            with self.subTest('routes-output-exists'):
                with self.assertRaisesRegex(ValueError, 'new output directory'):
                    build.main(['--build-record', str(record_path)])

            with self.subTest('routes-overlap'):
                write_record(ui / 'nested')
                with self.assertRaisesRegex(ValueError, 'overlap'):
                    build.main(['--build-record', str(record_path)])

            with self.subTest('routes-electron-sha256'):
                electron.write_bytes(b'not-electron')
                fresh_output = root / 'fresh-out'
                write_record(fresh_output)
                with self.assertRaisesRegex(ValueError, 'Electron checksum mismatch'):
                    build.main(['--build-record', str(record_path)])
                self.assertFalse(fresh_output.exists())

    def _make_synthetic_env(self, root, pins=None):
        pins = {'numpy': '2.4.6'} if pins is None else pins
        repo = root / 'repo'
        tracked = [
            'tectonics/src/atlas_tectonics/__init__.py',
            'tectonics/src/atlas_runtime.py',
            'shared/src/atlas_shared/__init__.py',
            'tectonics/tools/tool.py', 'tectonics/cases/case.json',
            'tectonics/requirements/windows-amd64-cp312-core.txt',
        ]
        other_repo_files = [
            'desktop/package.json', 'desktop/main.cjs', 'desktop/runtime.cjs',
            'desktop/smoke.cjs', 'desktop/README.md',
            build.W12_EXAMPLE,
            'LICENSE', 'LICENSING.md', 'tectonics/LICENSE',
            'tectonics/pyproject.toml', 'shared/pyproject.toml',
        ]
        for rel in [*tracked, *other_repo_files]:
            target = repo / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(f'# {rel}\n', encoding='utf-8')

        electron_zip = root / 'electron.zip'
        with zipfile.ZipFile(electron_zip, 'w') as archive:
            archive.writestr('electron.exe', b'MZ-fake-electron-bin')
            archive.writestr('ffmpeg.dll', b'fake-ffmpeg-dll')
            archive.writestr('resources/default_app.asar', b'asar-bytes')
        electron_sha = build.digest(electron_zip)

        ui_dir = root / 'ui'
        ui_dir.mkdir()
        for name in build.UI_FILES:
            (ui_dir / name).write_bytes(f'ui:{name}\n'.encode('utf-8'))
        ui_pin = root / 'ui-snapshot.json'
        ui_pin.write_text(json.dumps({
            'schema': build.UI_PIN_SCHEMA,
            'files': {name: build.digest(ui_dir / name) for name in build.UI_FILES},
        }), encoding='utf-8')

        py_dir = self._write_python_payload(root / 'python', pins=pins)
        return {
            'repo': repo,
            'tracked': tracked,
            'electron_zip': electron_zip,
            'electron_sha': electron_sha,
            'ui_dir': ui_dir,
            'ui_pin': ui_pin,
            'py_dir': py_dir,
            'pins': pins,
        }

    def _write_python_payload(self, py_dir, *, pins, extra_files=None):
        py_dir.mkdir(parents=True, exist_ok=True)
        files = {
            'python.exe': b'MZ-fake-python-bin',
            'Lib/site-packages/demo.py': b'VALUE = 1\n',
        }
        if extra_files:
            files.update(extra_files)
        digests = {}
        for rel, content in sorted(files.items()):
            target = py_dir / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            digests[rel] = (build.digest(target), len(content))
        inventory = '\n'.join(
            f'{rel}\0{sha}\0{sz}' for rel, (sha, sz) in sorted(digests.items())
        )
        for name, version in pins.items():
            record = py_dir / 'Lib/site-packages' / f"{name.upper()}-{version}.dist-info" / 'RECORD'
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text(f'{record.parent.name}/RECORD,,\n', encoding='utf-8')
        receipt = {
            'schema': 'atlas.desktop-python-payload.v1',
            'distribution_count': len(pins),
            'interpreter_sha256': digests['python.exe'][0],
            'copied_file_count': len(digests),
            'copied_bytes': sum(sz for _, sz in digests.values()),
            'copied_inventory_sha256': hashlib.sha256(inventory.encode('utf-8')).hexdigest(),
            'packages': [{'name': name, 'version': ver} for name, ver in sorted(pins.items())],
        }
        (py_dir / 'atlas-python-payload.json').write_text(json.dumps(receipt), encoding='utf-8')
        (py_dir / 'THIRD_PARTY_NOTICES.txt').write_text('notices\n', encoding='utf-8')
        return py_dir

    def _run_patched_build(self, env, argv):
        with (patch.object(build, 'ROOT', env['repo']),
              patch.object(build, 'ELECTRON_SHA256', env['electron_sha']),
              patch.object(build, 'UI_PIN', env['ui_pin']),
              patch.object(build, 'portable_sources',
                           lambda root: {rel: root / rel for rel in env['tracked']}),
              patch.object(prepare_python, 'requirements', lambda _paths: dict(env['pins'])),
              redirect_stdout(io.StringIO())):
            build.main(argv)

    def test_load_build_record_inputs_with_and_without_reuse_from(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            electron, python, ui, output, prior = (
                root / name for name in ('electron.zip', 'python', 'ui', 'out', 'prior')
            )
            record_path = root / 'record.json'

            record_path.write_text(json.dumps({
                'schema': build.BUILD_RECORD_SCHEMA,
                'electron': str(electron), 'python': str(python),
                'ui': str(ui), 'output': str(output),
            }), encoding='utf-8')
            self.assertEqual(build.load_build_record_inputs(record_path), (electron, python, ui, output, None))

            record_path.write_text(json.dumps({
                'schema': build.BUILD_RECORD_SCHEMA,
                'reuse_from': str(prior), 'output': str(output),
            }), encoding='utf-8')
            self.assertEqual(build.load_build_record_inputs(record_path), (None, None, None, output, prior))
            with self.assertRaises(ValueError):
                build.load_build_record(record_path)

            record_path.write_text(json.dumps({
                'schema': build.BUILD_RECORD_SCHEMA,
                'reuse_from': str(prior), 'ui': str(ui), 'output': str(output),
            }), encoding='utf-8')
            self.assertEqual(build.load_build_record_inputs(record_path), (None, None, ui, output, prior))

            for bad in (
                {'schema': build.BUILD_RECORD_SCHEMA, 'reuse_from': str(prior)},
                {'schema': build.BUILD_RECORD_SCHEMA, 'reuse_from': str(prior), 'output': str(output), 'extra': 'x'},
                {'schema': build.BUILD_RECORD_SCHEMA, 'reuse_from': str(prior), 'ui': None, 'output': str(output)},
                {'schema': build.BUILD_RECORD_SCHEMA, 'reuse_from': 'relative/prior', 'output': str(output)},
                {'schema': build.BUILD_RECORD_SCHEMA, 'reuse_from': str(root / '..' / 'prior'), 'output': str(output)},
            ):
                with self.subTest(bad=bad):
                    record_path.write_text(json.dumps(bad), encoding='utf-8')
                    with self.assertRaises(ValueError):
                        build.load_build_record_inputs(record_path)

    def test_portable_sources_selects_only_tracked_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            env = self._make_synthetic_env(Path(folder))
            repo = env['repo']
            (repo / 'tectonics/tools/notes.txt').write_bytes(b'')
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            subprocess.run(['git', '-C', str(repo), 'add', '-f', *env['tracked'],
                            'tectonics/tools/notes.txt'], check=True)
            (repo / 'tectonics/tools/local.py').write_bytes(b'')
            self.assertEqual(set(build.portable_sources(repo)), set(env['tracked']))

    def test_explicit_python_requires_matching_payload(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = self._make_synthetic_env(root)
            payload = env['py_dir']
            receipt = payload / 'atlas-python-payload.json'
            argv = ['--electron', str(env['electron_zip']), '--python', str(payload), '--ui', str(env['ui_dir'])]
            def refused(name, reason):
                output = root / name
                with self.assertRaisesRegex(ValueError, reason):
                    self._run_patched_build(env, [*argv, '--output', str(output)])
                self.assertFalse((output / 'build-manifest.json').exists())
            extra = payload / 'Lib/site-packages/extra.pth'
            extra.write_bytes(b'')
            refused('extra', 'size or count')
            extra.unlink()
            notices = payload / 'THIRD_PARTY_NOTICES.txt'
            notices.unlink()
            refused('missing', 'notices')
            notices.write_text('notices\n', encoding='utf-8')
            data = json.loads(receipt.read_text(encoding='utf-8'))
            data['distribution_count'] = True
            receipt.write_text(json.dumps(data), encoding='utf-8')
            refused('boolean', 'record count')

    def test_synthetic_build_inputs_reuse_from_and_refresh_launcher(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = self._make_synthetic_env(root)
            prior = root / 'build-prior'

            self._run_patched_build(env, [
                '--electron', str(env['electron_zip']),
                '--python', str(env['py_dir']),
                '--ui', str(env['ui_dir']),
                '--output', str(prior),
            ])
            prior_manifest = json.loads((prior / 'build-manifest.json').read_text(encoding='utf-8'))
            expected_inputs = {
                'electron_sha256': env['electron_sha'],
                'ui_snapshot': {
                    'path': 'desktop/ui-snapshot.json',
                    'schema': build.UI_PIN_SCHEMA,
                    'sha256': build.digest(env['ui_pin']),
                },
                'python_payload_sha256': build.digest(env['py_dir'] / 'atlas-python-payload.json'),
                'python_inventory_sha256': json.loads(
                    (env['py_dir'] / 'atlas-python-payload.json').read_text(encoding='utf-8')
                )['copied_inventory_sha256'],
            }
            self.assertEqual(prior_manifest['inputs'], expected_inputs)

            # --refresh-launcher updates desktop-owned files and preserves declared inputs.
            (env['repo'] / 'desktop' / 'main.cjs').write_text('// refreshed launcher\n', encoding='utf-8')
            self._run_patched_build(env, ['--refresh-launcher', str(prior)])
            refreshed_manifest = json.loads((prior / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(refreshed_manifest['inputs'], expected_inputs)
            self.assertNotEqual(
                refreshed_manifest['files']['resources/app/main.cjs'],
                prior_manifest['files']['resources/app/main.cjs'],
            )
            prior_snapshot = dict(refreshed_manifest['files'])

            # Update launcher and native checkout sources before --reuse-from.
            (env['repo'] / 'desktop' / 'main.cjs').write_text('// rebuilt launcher v2\n', encoding='utf-8')
            (env['repo'] / 'tectonics/src/atlas_runtime.py').write_text('VERSION = 2\n', encoding='utf-8')

            reused_cli = root / 'build-reused-cli'
            seen_digests = []
            real_digest = build.digest

            def tracking_digest(path):
                seen_digests.append(path)
                return real_digest(path)

            with patch.object(build, 'digest', side_effect=tracking_digest):
                self._run_patched_build(env, ['--reuse-from', str(prior), '--output', str(reused_cli)])

            # Zero duplicate hashing: digest() must never run on paths inside prior.
            self.assertTrue(all(not p.is_relative_to(prior) for p in seen_digests))

            cli_manifest = json.loads((reused_cli / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(cli_manifest['inputs'], expected_inputs)
            for rel, sha in prior_snapshot.items():
                if rel in ('resources/app/main.cjs', 'resources/atlas/tectonics/src/atlas_runtime.py'):
                    self.assertNotEqual(cli_manifest['files'][rel], sha)
                else:
                    self.assertEqual(cli_manifest['files'][rel], sha)

            # Verify prior remained completely untouched.
            for rel, sha in prior_snapshot.items():
                self.assertEqual(build.digest(prior / rel), sha)

            # --build-record with reuse_from and omitted optional fields.
            reused_rec = root / 'build-reused-rec'
            record_path = root / 'reuse-record.json'
            record_path.write_text(json.dumps({
                'schema': build.BUILD_RECORD_SCHEMA,
                'reuse_from': str(prior),
                'output': str(reused_rec),
            }), encoding='utf-8')
            self._run_patched_build(env, ['--build-record', str(record_path)])
            rec_manifest = json.loads((reused_rec / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(rec_manifest['files'], cli_manifest['files'])
            self.assertEqual(rec_manifest['inputs'], expected_inputs)

            # Partial UI override copies from --ui while reusing Electron and Python from prior.
            ui_copy = root / 'ui-override'
            shutil.copytree(env['ui_dir'], ui_copy)
            reused_partial = root / 'build-reused-partial'
            self._run_patched_build(env, [
                '--reuse-from', str(prior), '--ui', str(ui_copy), '--output', str(reused_partial),
            ])
            partial_manifest = json.loads((reused_partial / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(partial_manifest['files'], cli_manifest['files'])

            # Explicit --python override ALWAYS honours --python even when atlas-python-payload.json matches prior (K1).
            same_receipt_py = root / 'python-same-receipt'
            shutil.copytree(env['py_dir'], same_receipt_py)
            (same_receipt_py / 'THIRD_PARTY_NOTICES.txt').write_text('updated notices v2\n', encoding='utf-8')
            reused_py_notices = root / 'build-reused-py-notices'
            self._run_patched_build(env, [
                '--reuse-from', str(prior), '--python', str(same_receipt_py), '--output', str(reused_py_notices),
            ])
            self.assertEqual(
                (reused_py_notices / 'resources/python/THIRD_PARTY_NOTICES.txt').read_text(encoding='utf-8'),
                'updated notices v2\n',
            )
            self.assertEqual(
                (prior / 'resources/python/THIRD_PARTY_NOTICES.txt').read_text(encoding='utf-8'),
                'notices\n',
            )

            # Partial Python override with updated payload copies new files while reusing Electron and UI.
            new_py = self._write_python_payload(
                root / 'python-new', pins=env['pins'], extra_files={'Lib/site-packages/extra.py': b'Z = 9\n'},
            )
            reused_py = root / 'build-reused-py'
            self._run_patched_build(env, [
                '--reuse-from', str(prior), '--python', str(new_py), '--output', str(reused_py),
            ])
            py_manifest = json.loads((reused_py / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertIn('resources/python/Lib/site-packages/extra.py', py_manifest['files'])
            self.assertEqual(py_manifest['files']['Atlas.exe'], prior_snapshot['Atlas.exe'])
            self.assertEqual(
                py_manifest['inputs']['python_payload_sha256'],
                build.digest(new_py / 'atlas-python-payload.json'),
            )

            # Explicit --electron override ALWAYS extracts the verified zip (K4), even when prior lacks or differs.
            new_electron_zip = root / 'electron-v2.zip'
            with zipfile.ZipFile(new_electron_zip, 'w') as archive:
                archive.writestr('electron.exe', b'MZ-new-electron-v2')
                archive.writestr('resources/', b'')
                archive.writestr('resources/default_app.asar', b'asar-v2')
            new_electron_env = {**env, 'electron_sha': build.digest(new_electron_zip)}
            reused_electron = root / 'build-reused-electron-override'
            self._run_patched_build(new_electron_env, [
                '--reuse-from', str(prior),
                '--electron', str(new_electron_zip),
                '--output', str(reused_electron),
            ])
            self.assertEqual((reused_electron / 'Atlas.exe').read_bytes(), b'MZ-new-electron-v2')
            electron_manifest = json.loads((reused_electron / 'build-manifest.json').read_text(encoding='utf-8'))
            self.assertEqual(electron_manifest['inputs']['electron_sha256'], new_electron_env['electron_sha'])
            self.assertEqual((prior / 'Atlas.exe').read_bytes(), b'MZ-fake-electron-bin')

    def test_reuse_from_adversarial_negatives(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = self._make_synthetic_env(root)
            prior = root / 'prior-good'
            self._run_patched_build(env, [
                '--electron', str(env['electron_zip']),
                '--python', str(env['py_dir']),
                '--ui', str(env['ui_dir']),
                '--output', str(prior),
            ])

            record_path = root / 'rec.json'
            record_path.write_text(json.dumps({
                'schema': build.BUILD_RECORD_SCHEMA,
                'reuse_from': str(prior), 'output': str(root / 'out'),
            }), encoding='utf-8')
            bad_cli = [
                ['--refresh-launcher', str(prior), '--reuse-from', str(prior)],
                ['--build-record', str(record_path), '--reuse-from', str(prior)],
                ['--reuse-from', str(prior)],
            ]
            for argv in bad_cli:
                with self.subTest(argv=argv), redirect_stderr(io.StringIO()):
                    with self.assertRaises(SystemExit) as cm:
                        build.main(argv)
                    self.assertEqual(cm.exception.code, 2)

            with self.subTest('overlap-reuse-from'):
                with self.assertRaisesRegex(ValueError, 'overlap'):
                    self._run_patched_build(env, ['--reuse-from', str(prior), '--output', str(prior / 'nested')])

            with self.subTest('symlink-inside-prior'):
                out = root / 'out-symlink'
                with patch.object(Path, 'is_symlink', lambda p: p.name == 'Atlas.exe'):
                    with self.assertRaisesRegex(ValueError, 'Linked'):
                        self._run_patched_build(env, ['--reuse-from', str(prior), '--output', str(out)])
                self.assertFalse(out.exists())

            with self.subTest('unsafe-electron-member-before-mkdir'):
                unsafe_zip = root / 'unsafe-electron.zip'
                with zipfile.ZipFile(unsafe_zip, 'w') as archive:
                    archive.writestr('../escape.dll', b'bad')
                unsafe_env = {**env, 'electron_sha': build.digest(unsafe_zip)}
                out = root / 'out-unsafe-zip'
                with self.assertRaisesRegex(ValueError, 'Unsafe Electron'):
                    self._run_patched_build(unsafe_env, [
                        '--electron', str(unsafe_zip),
                        '--python', str(env['py_dir']),
                        '--ui', str(env['ui_dir']),
                        '--output', str(out),
                    ])
                self.assertFalse(out.exists())

            with self.subTest('missing-electron-input-pin'):
                broken = root / 'prior-no-electron-pin'
                shutil.copytree(prior, broken)
                manifest_path = broken / 'build-manifest.json'
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                del manifest['inputs']['electron_sha256']
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                out = root / 'out-no-electron-pin'
                with self.assertRaisesRegex(ValueError, 'electron_sha256'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse(out.exists())

            with self.subTest('ui-pin-drift'):
                broken = root / 'prior-ui-drift'
                shutil.copytree(prior, broken)
                manifest_path = broken / 'build-manifest.json'
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                manifest['files']['resources/app/ui/serve.mjs'] = '0' * 64
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                out = root / 'out-ui-drift'
                with self.assertRaisesRegex(ValueError, 'pinned snapshot'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse(out.exists())

            with self.subTest('python-inventory-mismatch'):
                broken = root / 'prior-py-inv'
                shutil.copytree(prior, broken)
                manifest_path = broken / 'build-manifest.json'
                manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                manifest['files']['resources/python/Lib/site-packages/demo.py'] = 'f' * 64
                manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                out = root / 'out-py-inv'
                with self.assertRaisesRegex(ValueError, 'inventory mismatch'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse(out.exists())

            with self.subTest('python-requirement-drift'):
                drifted = {**env, 'pins': {'numpy': '9.9.9'}}
                out = root / 'out-py-req-drift'
                with self.assertRaisesRegex(ValueError, 'Windows requirements'):
                    self._run_patched_build(drifted, ['--reuse-from', str(prior), '--output', str(out)])
                self.assertFalse(out.exists())

            with self.subTest('on-disk-tamper-atlas-exe'):
                broken = root / 'prior-tamper-exe'
                shutil.copytree(prior, broken)
                exe = broken / 'Atlas.exe'
                exe.write_bytes(b'X' * len(exe.read_bytes()))
                out = root / 'out-tamper-exe'
                with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse((out / 'build-manifest.json').exists())

            with self.subTest('on-disk-tamper-python-exe'):
                broken = root / 'prior-tamper-py'
                shutil.copytree(prior, broken)
                py_exe = broken / 'resources' / 'python' / 'python.exe'
                py_exe.write_bytes(b'Y' * len(py_exe.read_bytes()))
                out = root / 'out-tamper-py'
                with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse((out / 'build-manifest.json').exists())

            with self.subTest('on-disk-tamper-ui-file'):
                broken = root / 'prior-tamper-ui'
                shutil.copytree(prior, broken)
                ui_file = broken / 'resources' / 'app' / 'ui' / 'serve.mjs'
                ui_file.write_bytes(b'Z' * len(ui_file.read_bytes()))
                out = root / 'out-tamper-ui'
                with self.assertRaisesRegex(ValueError, 'Copied UI files differ'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse((out / 'build-manifest.json').exists())

            self.assertFalse(build._is_clean_rel_posix('a\\b.dll'))
            zip_bad_cases = [
                ('empty-name', [('', b'x')]),
                ('dot-name', [('.', b'x')]),
                ('dot-prefix', [('./electron.exe', b'x')]),
                ('backslash-traversal', [('electron.exe', b'x'), ('a\\..\\b.dll', b'x')]),
                ('colon', [('electron.exe', b'x'), ('C:b.dll', b'x')]),
                ('dir-electron-exe', [('electron.exe/', b'')]),
                ('dir-atlas-exe', [('electron.exe', b'x'), ('Atlas.exe/', b'')]),
                ('duplicate-electron-exe', [('electron.exe', b'x'), ('electron.exe', b'y')]),
                ('atlas-exe-alongside', [('electron.exe', b'x'), ('Atlas.exe', b'y')]),
                ('case-collision', [('electron.exe', b'x'), ('foo.dll', b'a'), ('FOO.DLL', b'b')]),
                ('file-dir-collision', [('electron.exe', b'x'), ('locales', b'a'), ('locales/en.pak', b'b')]),
                ('build-manifest-collision', [('electron.exe', b'x'), ('BUILD-MANIFEST.JSON', b'{}')]),
                ('readme-collision', [('electron.exe', b'x'), ('readme.md', b'x')]),
                ('reserved-resources-file', [('electron.exe', b'x'), ('resources', b'x')]),
                ('reserved-resources-wrong-case-dir', [('electron.exe', b'x'), ('Resources/', b'')]),
                ('atlas-app-collision', [('electron.exe', b'x'), ('Resources/App/main.cjs', b'x')]),
                ('atlas-native-collision', [('electron.exe', b'x'), ('RESOURCES/ATLAS/LICENSE', b'x')]),
                ('atlas-python-collision', [('electron.exe', b'x'), ('resources/python/', b'')]),
                ('missing-electron-exe', [('icudtl.dat', b'x')]),
            ]
            for label, members in zip_bad_cases:
                with self.subTest(zip_case=label):
                    bad_zip = root / f'bad-{label}.zip'
                    with warnings.catch_warnings():
                        warnings.simplefilter('ignore', UserWarning)
                        with zipfile.ZipFile(bad_zip, 'w') as archive:
                            for member_name, member_bytes in members:
                                info = zipfile.ZipInfo(member_name)
                                info.filename = member_name
                                archive.writestr(info, member_bytes)
                    bad_env = {**env, 'electron_sha': build.digest(bad_zip)}
                    out = root / f'out-zip-{label}'
                    with self.assertRaises(ValueError):
                        self._run_patched_build(bad_env, [
                            '--electron', str(bad_zip),
                            '--python', str(env['py_dir']),
                            '--ui', str(env['ui_dir']),
                            '--output', str(out),
                        ])
                    self.assertFalse(out.exists())

            prior_case_variants = [
                'BUILD-MANIFEST.JSON',
                'readme.md',
                'Resources/app/main.cjs',
                'resources/App/ui/index.html',
                'Resources/atlas/LICENSE',
                'Resources/python',
                'Resources/python/python.exe',
            ]
            for index, variant in enumerate(prior_case_variants):
                with self.subTest(prior_variant=variant):
                    broken = root / f'prior-variant-{index}'
                    shutil.copytree(prior, broken)
                    manifest_path = broken / 'build-manifest.json'
                    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
                    manifest['files'][variant] = '0' * 64
                    manifest_path.write_text(json.dumps(manifest), encoding='utf-8')
                    out = root / f'out-variant-{index}'
                    with self.assertRaisesRegex(ValueError, 'Invalid entry in prior build manifest'):
                        self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                    self.assertFalse(out.exists())

    def test_refresh_launcher_verifies_non_launcher_build_files(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = self._make_synthetic_env(root)
            prior = root / 'build-prior'
            self._run_patched_build(env, [
                '--electron', str(env['electron_zip']),
                '--python', str(env['py_dir']),
                '--ui', str(env['ui_dir']),
                '--output', str(prior),
            ])
            manifest_bytes = (prior / 'build-manifest.json').read_bytes()
            launcher_rels = ('README.md', *(f'resources/app/{name}' for name in ('package.json', 'main.cjs', 'runtime.cjs', 'smoke.cjs')))
            launcher_bytes = {rel: (prior / rel).read_bytes() for rel in launcher_rels}
            before_main = launcher_bytes['resources/app/main.cjs']
            (env['repo'] / 'desktop' / 'main.cjs').write_text('// refreshed v2\n', encoding='utf-8')

            with self.subTest('missing-electron-dll-leaves-launcher-and-manifest-untouched'):
                broken = root / 'refresh-missing-dll'
                shutil.copytree(prior, broken)
                (broken / 'ffmpeg.dll').unlink()
                with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                    self._run_patched_build(env, ['--refresh-launcher', str(broken)])
                self.assertEqual((broken / 'build-manifest.json').read_bytes(), manifest_bytes)
                self.assertEqual((broken / 'resources' / 'app' / 'main.cjs').read_bytes(), before_main)
                for rel, content in launcher_bytes.items():
                    self.assertEqual((broken / rel).read_bytes(), content)

            with self.subTest('mutated-electron-dll-refused-before-touching-launcher-and-reuse-from-still-fails'):
                broken = root / 'refresh-tampered-dll'
                shutil.copytree(prior, broken)
                dll = broken / 'ffmpeg.dll'
                dll.write_bytes(b'T' * len(dll.read_bytes()))
                with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                    self._run_patched_build(env, ['--refresh-launcher', str(broken)])
                self.assertEqual((broken / 'build-manifest.json').read_bytes(), manifest_bytes)
                self.assertEqual((broken / 'resources' / 'app' / 'main.cjs').read_bytes(), before_main)
                for rel, content in launcher_bytes.items():
                    self.assertEqual((broken / rel).read_bytes(), content)
                out = root / 'out-from-tampered-refresh'
                with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                    self._run_patched_build(env, ['--reuse-from', str(broken), '--output', str(out)])
                self.assertFalse((out / 'build-manifest.json').exists())

            with self.subTest('extra-non-launcher-file-refused-before-touching-launcher'):
                for name, rel in (('root-extra', 'extra.dll'), ('app-extra', 'resources/app/extra.cjs')):
                    with self.subTest(kind=name):
                        broken = root / f'refresh-{name}'
                        shutil.copytree(prior, broken)
                        (broken / rel).write_bytes(b'unexpected')
                        with self.assertRaisesRegex(ValueError, 'authenticated pins'):
                            self._run_patched_build(env, ['--refresh-launcher', str(broken)])
                        self.assertEqual((broken / 'build-manifest.json').read_bytes(), manifest_bytes)
                        self.assertEqual((broken / 'resources' / 'app' / 'main.cjs').read_bytes(), before_main)
                        for launcher_rel, content in launcher_bytes.items():
                            self.assertEqual((broken / launcher_rel).read_bytes(), content)


if __name__ == '__main__':
    unittest.main()
