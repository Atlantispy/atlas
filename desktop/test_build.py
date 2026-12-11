"""Small copy-boundary tests; do not assemble a second complete runtime."""
from contextlib import redirect_stderr
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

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


if __name__ == '__main__':
    unittest.main()
