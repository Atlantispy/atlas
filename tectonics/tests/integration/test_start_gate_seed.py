"""#118: start-gate admission and overlap finalisation enforce seed 0 and recorded seed evidence."""
from __future__ import annotations

import ast
import contextlib
import hashlib
import importlib
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import types
from types import SimpleNamespace
import unittest

REPO_ROOT = Path(__file__).resolve().parents[3]
SHARED_SRC = REPO_ROOT / 'shared' / 'src'
TECTONICS_SRC = REPO_ROOT / 'tectonics' / 'src'
_ATLAS_SUBMODULE_PACKAGES = (
    'atlas_tectonics',
    'atlas_tectonics._private',
    'atlas_tectonics._private.integration',
    'atlas_tectonics._private.integration.geometry',
)
RG = SG = OR = OG = None


def _clear_atlas_modules():
    for key in list(sys.modules):
        if key == 'atlas_tectonics' or key.startswith('atlas_tectonics.'):
            del sys.modules[key]


def _atlas_modules_snapshot():
    return {
        key: value
        for key, value in sys.modules.items()
        if key == 'atlas_tectonics' or key.startswith('atlas_tectonics.')
    }


def _restore_atlas_modules(saved):
    _clear_atlas_modules()
    sys.modules.update(saved)


@contextlib.contextmanager
def _atlas_test_modules():
    """Bind SG/RG/OR/OG for a test class and restore any synthetic sys.modules shim on exit."""
    global RG, SG, OR, OG
    saved_path = None
    for module_name, src_dir in (('atlas_shared', SHARED_SRC), ('atlas_tectonics', TECTONICS_SRC)):
        if (
            (module_name not in sys.modules and importlib.util.find_spec(module_name) is None)
            or importlib.machinery.PathFinder.find_spec(module_name) is None
        ):
            if str(src_dir) not in sys.path:
                if saved_path is None:
                    saved_path = list(sys.path)
                sys.path.insert(0, str(src_dir))

    shimmed = 'atlas_tectonics' not in sys.modules and importlib.util.find_spec('shapely') is None
    saved_atlas = _atlas_modules_snapshot() if shimmed else None
    try:
        if shimmed:
            spec = importlib.util.find_spec('atlas_tectonics')
            base = Path(spec.submodule_search_locations[0])
            for name in _ATLAS_SUBMODULE_PACKAGES:
                package = types.ModuleType(name)
                package.__path__ = [str(base.joinpath(*name.split('.')[1:]))]
                sys.modules[name] = package
        RG = importlib.import_module('atlas_tectonics._private.integration.route2_gate')
        SG = importlib.import_module('atlas_tectonics._private.integration.start_gate')
        OR = importlib.import_module('atlas_tectonics._private.integration.geometry.overlap_reader')
        OG = importlib.import_module('atlas_tectonics._private.integration.geometry.reader_overlap_gate')
        yield
    finally:
        if shimmed:
            _restore_atlas_modules(saved_atlas)
            RG = SG = OR = OG = None
        if saved_path is not None:
            sys.path[:] = saved_path


class _SeedGateTestCase(unittest.TestCase):
    _module_scope = None

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        scope = _atlas_test_modules()
        scope.__enter__()
        cls._module_scope = scope

    @classmethod
    def tearDownClass(cls):
        scope = cls._module_scope
        cls._module_scope = None
        try:
            if scope is not None:
                scope.__exit__(None, None, None)
        finally:
            super().tearDownClass()

_MACHINE = {
    'physical_cores': 4,
    'logical_cpus': 8,
    'load_percent': 0.0,
    'busy_cores': 0.0,
    'available_bytes': 8 << 30,
    'total_bytes': 16 << 30,
}
_OMIT = object()


def _decision():
    return SG.decide(
        SG.stage_key('root', 0),
        booking=(1 << 20, 'synthetic seed gate unit booking'),
        machine=_MACHINE,
        environ={},
    )


def _pre_limits(decision):
    return {key: value for key, value in decision.items() if key != 'limits'}


def _admitted_observation(decision, *, available=None, seed=0):
    row = dict(decision, available_bytes=decision['gate_bytes'] if available is None else available)
    if seed is _OMIT:
        row.pop('hash_randomization', None)
    else:
        row['hash_randomization'] = seed
    return row


def _canonical_sha(value):
    raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _overlap_fixture(folder):
    attempt = str(Path(folder).resolve())
    launcher = {'pid': 101, 'created_ticks': 202}
    waiter = {'pid': 303, 'created_ticks': 404}
    producer_pins = {
        'producer_receipt_sha256': 'c' * 64,
        'guard_receipt_sha256': 'd' * 64,
        'runner_sha256': 'e' * 64,
        'sealed_sha256': 'f' * 64,
    }
    expected = {
        'attempt': attempt,
        'stage': 'root',
        'interval': 0,
        'profile_sha256': 'a' * 64,
    }
    gate_payload = {
        'schema': OG.SCHEMA,
        'launcher': launcher,
        'launcher_nonce': 'b' * 64,
        'waiter': waiter,
        **expected,
        **producer_pins,
    }
    gate_file = Path(attempt) / 'GATE'
    OG.atomic_publish(gate_file, gate_payload)
    gate_pin = OG.gate_sha256(gate_payload)
    spec = {
        'schema': OR.SPEC_SCHEMA,
        'gate_path': str(gate_file),
        'launcher': launcher,
        'launcher_nonce': 'b' * 64,
        'timeout_seconds': 5.0,
        **expected,
    }
    return {
        'gate_file': gate_file,
        'gate_payload': gate_payload,
        'gate_pin': gate_pin,
        'expected': expected,
        'producer_pins': producer_pins,
        'waiter': waiter,
        'spec': spec,
    }


def _route2_fixture(folder, admitted):
    out_dir = Path(folder).resolve() / 'r2'
    out_dir.mkdir(parents=True, exist_ok=True)
    profile_row = {'schema': 'atlas.private.prepared-restart.r1', 'output_directory': str(out_dir / 'producer')}
    run_row = {
        'schema': 'atlas.prepared-restart-reopen-result.v1',
        'status': RG.READER_PASS['successor'],
        'mode': 'successor',
        'store_route': 'readonly',
        'producer_receipt_sha256': 'a' * 64,
        'independent_process_reopen': True,
        'start_gate': admitted,
    }
    guard_row = {
        'schema': 'atlas.private.continuation-guard.r3',
        'status': 'STOPPED',
        'workload_exit_confirmed': True,
        'workload_exit_code': 0,
        'cleanup': {'remaining': [], 'action_errors': []},
        'limits': SG.guardian_limits(admitted),
        'sampled_peak_bytes': {'parent_rss': 123456, 'process_tree_rss': 999999},
    }
    control_row = {'schema': 'atlas.private.continuation-guard-control.r1'}
    rows = {'profile': profile_row, 'run': run_row, 'guard': guard_row, 'control': control_row}
    snapshots = {}
    for name, value in rows.items():
        path = out_dir / ('reopen.json' if name == 'run' else f'{name}.json')
        raw = json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
        path.write_bytes(raw)
        snapshots[name] = (value, {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()})
    key = {
        'step': 'reader',
        'profile': _canonical_sha(profile_row),
        'mode': 'successor',
        'store_route': 'readonly',
        'producer_receipt_sha256': 'a' * 64,
    }
    return key, snapshots


def _propagated_pythonpath():
    return os.pathsep.join(dict.fromkeys(os.path.abspath(entry) if entry else os.getcwd() for entry in sys.path))


def _child_env(pythonhashseed=None):
    env = dict(os.environ)
    env['PYTHONPATH'] = _propagated_pythonpath()
    if pythonhashseed is None:
        env.pop('PYTHONHASHSEED', None)
    else:
        env['PYTHONHASHSEED'] = str(pythonhashseed)
    return env


_CHILD_HARNESS = r"""
import contextlib, importlib.util, json, os, sys, types
from pathlib import Path
from unittest import mock

action = sys.argv[1]
payload = json.loads(sys.stdin.read())

# Under -E or -I CPython ignores PYTHONPATH; recover the parent's sys.path explicitly.
if sys.flags.ignore_environment or sys.flags.isolated:
    for entry in reversed(payload['sys_path']):
        if entry not in sys.path:
            sys.path.insert(0, entry)

if 'atlas_tectonics' not in sys.modules and importlib.util.find_spec('shapely') is None:
    spec = importlib.util.find_spec('atlas_tectonics')
    base = Path(spec.submodule_search_locations[0])
    for name, folder in (
        ('atlas_tectonics', base),
        ('atlas_tectonics._private', base / '_private'),
        ('atlas_tectonics._private.integration', base / '_private' / 'integration'),
        ('atlas_tectonics._private.integration.geometry', base / '_private' / 'integration' / 'geometry'),
    ):
        package = types.ModuleType(name)
        package.__path__ = [str(folder)]
        sys.modules[name] = package

from atlas_tectonics._private.integration import route2_gate as RG
from atlas_tectonics._private.integration import start_gate as SG
from atlas_tectonics._private.integration.geometry import overlap_reader as OR
from atlas_tectonics._private.integration.geometry import reader_overlap_gate as OG


def capture(fn):
    try:
        return {'ok': True, 'value': fn()}
    except Exception as exc:
        return {'ok': False, 'type': type(exc).__name__, 'message': str(exc)}


if action == 'admit_matrix':
    if payload.get('mutate_env'):
        os.environ['PYTHONHASHSEED'] = '0'
    decision = payload['decision']
    pre_limits = {k: v for k, v in decision.items() if k != 'limits'}
    encoded = SG.encode(decision)
    encoded_pre = SG.encode(pre_limits)
    gate = decision['gate_bytes']
    admit_res = capture(lambda: SG.admit(decision, gate))
    child_res = capture(lambda: SG.child_admit(encoded, gate))
    out = {
        'hash_randomization': sys.flags.hash_randomization,
        'admit': {
            'ok': admit_res['ok'],
            'type': admit_res.get('type'),
            'message': admit_res.get('message'),
            'seed': admit_res['value']['hash_randomization'] if admit_res['ok'] else None,
            'seed_type': type(admit_res['value']['hash_randomization']).__name__ if admit_res['ok'] else None,
        },
        'child': {
            'ok': child_res['ok'],
            'type': child_res.get('type'),
            'message': child_res.get('message'),
            'seed': child_res['value']['hash_randomization'] if child_res['ok'] else None,
            'seed_type': type(child_res['value']['hash_randomization']).__name__ if child_res['ok'] else None,
        },
    }
    if payload.get('check_extras'):
        pre_res = capture(lambda: SG.admit(pre_limits, gate))
        out['pre_limits'] = {
            'ok': pre_res['ok'],
            'seed': pre_res['value']['hash_randomization'] if pre_res['ok'] else None,
            'seed_type': type(pre_res['value']['hash_randomization']).__name__ if pre_res['ok'] else None,
        }
        out['child_pre_limits'] = capture(lambda: SG.child_admit(encoded_pre, gate))
        out['mem_fail'] = capture(lambda: SG.admit(decision, gate - 1))
        out['child_mem_fail'] = capture(lambda: SG.child_admit(encoded, gate - 1))
    print(json.dumps(out))

elif action == 'overlap_path1':
    encoded = SG.encode(payload['decision'])
    free_bytes = payload['decision']['gate_bytes']
    record = {}
    saves = []
    entered = False
    guard = types.SimpleNamespace(phase=lambda name: None, check=lambda force=False: None)
    with mock.patch.object(OG, 'process_alive', return_value=True):
        try:
            with OR.admitted_before_gate(
                admission=contextlib.nullcontext('rebuilt'),
                spec=payload['spec'],
                record=record,
                save=lambda: saves.append(dict(record)),
                guard=guard,
                producer_inputs=lambda pin: {'receipt_sha256': pin},
                memory_admit=lambda free: SG.child_admit(encoded, free),
                available_memory=lambda: free_bytes,
                waiter=payload['waiter'],
            ) as (rebuilt, producer):
                entered = True
            res = {'ok': True, 'rebuilt': rebuilt, 'producer': producer}
        except Exception as exc:
            res = {'ok': False, 'type': type(exc).__name__, 'message': str(exc)}
    obs = record.get('memory_before_open_pending')
    print(json.dumps({
        'res': res,
        'entered': entered,
        'save_count': len(saves),
        'has_memory_before_open_pending': 'memory_before_open_pending' in record,
        'seed': obs['hash_randomization'] if isinstance(obs, dict) and 'hash_randomization' in obs else None,
        'seed_type': type(obs['hash_randomization']).__name__ if isinstance(obs, dict) and 'hash_randomization' in obs else None,
    }))

elif action == 'overlap_path2_pass':
    out = {}
    for label, record in payload['records'].items():
        out[label] = capture(lambda r=record: OR.validate_finalise(
            r,
            expected=payload['expected'],
            path=payload['gate_file'],
            pin=payload['gate_pin'],
            producer_pins=payload['producer_pins'],
            waiter=payload['waiter'],
            memory_validator=SG.admit,
        ))
    out['route2'] = capture(lambda: RG._validate(payload['route2_key'], payload['route2_snapshots']))
    print(json.dumps(out))

elif action == 'overlap_path2_refusals':
    results = []
    for item in payload['cases']:
        res = capture(lambda r=item['record']: OR.validate_finalise(
            r,
            expected=payload['expected'],
            path=payload['gate_file'],
            pin=payload['gate_pin'],
            producer_pins=payload['producer_pins'],
            waiter=payload['waiter'],
            memory_validator=SG.admit,
        ))
        results.append({'name': item['name'], **res})
    route2_results = []
    for item in payload['route2_cases']:
        res = capture(lambda snaps=item['snapshots']: RG._validate(payload['route2_key'], snaps))
        route2_results.append({'name': item['name'], **res})
    print(json.dumps({'finalise': results, 'route2': route2_results}))
"""


def _run_child(action, payload, *, pythonhashseed=None, python_flags=()):
    full_payload = dict(
        payload,
        sys_path=[os.path.abspath(entry) if entry else os.getcwd() for entry in sys.path],
    )
    done = subprocess.run(
        [sys.executable, '-B', *python_flags, '-c', _CHILD_HARNESS, action],
        input=json.dumps(full_payload),
        env=_child_env(pythonhashseed),
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode != 0:
        raise AssertionError(
            f'child failed ({action}, seed={pythonhashseed!r}, flags={python_flags}): '
            f'rc={done.returncode}\nSTDOUT:\n{done.stdout}\nSTDERR:\n{done.stderr}'
        )
    return json.loads(done.stdout)


class StartGateSeedInProcessTests(_SeedGateTestCase):
    def test_type_confusion_and_missing_flag_refuse(self):
        decision = _decision()
        encoded = SG.encode(decision)
        gate = decision['gate_bytes']
        bad_values = (1, None, False, 0.0, '0', -1)
        for bad in bad_values:
            flags = SimpleNamespace(hash_randomization=bad)
            with self.subTest(fn='admit', seed=bad), self.assertRaisesRegex(SG.StartGateRefused, 'seed 0'):
                SG.admit(decision, gate, flags=flags)
            with self.subTest(fn='child_admit', seed=bad), self.assertRaisesRegex(SG.StartGateRefused, 'seed 0'):
                SG.child_admit(encoded, gate, flags=flags)
        with self.subTest(fn='admit', seed='missing'), self.assertRaisesRegex(SG.StartGateRefused, 'seed 0'):
            SG.admit(decision, gate, flags=SimpleNamespace())
        with self.subTest(fn='child_admit', seed='missing'), self.assertRaisesRegex(SG.StartGateRefused, 'seed 0'):
            SG.child_admit(encoded, gate, flags=SimpleNamespace())

        ok = SG.admit(decision, gate, flags=SimpleNamespace(hash_randomization=0))
        self.assertEqual(ok['hash_randomization'], 0)
        self.assertIs(type(ok['hash_randomization']), int)
        ok_child = SG.child_admit(encoded, gate, flags=SimpleNamespace(hash_randomization=0))
        self.assertEqual(ok_child['hash_randomization'], 0)
        self.assertIs(type(ok_child['hash_randomization']), int)

    def test_limits_and_memory_gate_preserved_with_valid_seed(self):
        decision = _decision()
        pre_limits = _pre_limits(decision)
        gate = decision['gate_bytes']
        good_flags = SimpleNamespace(hash_randomization=0)

        with self.assertRaisesRegex(SG.StartGateRefused, 'start gate refused'):
            SG.admit(decision, gate - 1, flags=good_flags)
        with self.assertRaisesRegex(SG.StartGateRefused, 'start gate refused'):
            SG.admit(decision, False, flags=good_flags)

        admitted_pre = SG.admit(pre_limits, gate, flags=good_flags)
        self.assertEqual(admitted_pre['hash_randomization'], 0)
        self.assertIs(type(admitted_pre['hash_randomization']), int)
        with self.assertRaisesRegex(SG.StartGateRefused, 'start gate refused'):
            SG.admit(pre_limits, gate - 1, flags=good_flags)
        with self.assertRaisesRegex(SG.StartGateRefused, 'no memory limits'):
            SG.child_admit(SG.encode(pre_limits), gate, flags=good_flags)

        bad_limits = dict(decision, limits=dict(decision['limits'], rss_bytes=decision['limits']['rss_bytes'] + 1))
        with self.assertRaisesRegex(SG.StartGateRefused, 'memory limits differ'):
            SG.admit(bad_limits, gate, flags=good_flags)

    def test_malformed_decision_gate_bytes_and_available_bytes_refuse(self):
        decision = _decision()
        gate = decision['gate_bytes']
        good_flags = SimpleNamespace(hash_randomization=0)

        for bad_decision in (None, 'bad', [], 0):
            for available in (0, gate):
                with self.subTest(decision=bad_decision, available=available):
                    with self.assertRaisesRegex(SG.StartGateRefused, 'must be a dict'):
                        SG.admit(bad_decision, available, flags=good_flags)

        for available in (0, gate):
            with self.subTest(sparse={'hash_randomization': 0}, available=available):
                with self.assertRaisesRegex(SG.StartGateRefused, 'gate_bytes'):
                    SG.admit({'hash_randomization': 0}, available, flags=good_flags)

        for bad_gate in ('10', None, False, True, 0, -1, 10.0):
            bad_decision = dict(decision, gate_bytes=bad_gate)
            for available in (0, gate):
                with self.subTest(gate_bytes=bad_gate, available=available):
                    with self.assertRaisesRegex(SG.StartGateRefused, 'gate_bytes'):
                        SG.admit(bad_decision, available, flags=good_flags)

        for sparse in ({'gate_bytes': 10}, dict(decision, predicted_peak_bytes='bad', basis=None)):
            with self.subTest(sparse_below_gate=sparse):
                with self.assertRaisesRegex(SG.StartGateRefused, 'start gate refused'):
                    SG.admit(sparse, 0, flags=good_flags)

        for bad_available in (None, '10', False, True, 0.0, -1, 0):
            with self.subTest(available_bytes=bad_available):
                with self.assertRaisesRegex(SG.StartGateRefused, 'start gate refused'):
                    SG.admit(decision, bad_available, flags=good_flags)

        for bad_limits in (None, 'bad'):
            with self.subTest(limits=bad_limits):
                with self.assertRaisesRegex(SG.StartGateRefused, 'memory limits differ'):
                    SG.admit(dict(decision, limits=bad_limits), gate, flags=good_flags)

        for bad_text in ('null', 'not-json'):
            with self.subTest(child_text=bad_text):
                with self.assertRaisesRegex(SG.StartGateRefused, 'must be a dict'):
                    SG.child_admit(bad_text, gate, flags=good_flags)

    def test_overlap_reader_checks_supplied_json_pin(self):
        raw = b'{"interval": 1}\n'
        digest = hashlib.sha256(raw).hexdigest()
        expected = ({"interval": 1}, digest)
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory) / 'receipt.json'
            record.write_bytes(raw)
            self.assertEqual(OR.read_json(record), expected)
            self.assertEqual(OR.read_json(record, pin=digest), expected)
            with self.assertRaisesRegex(OG.GateRefused, 'SHA-256'):
                OR.read_json(record, pin='0' * 64)
            with self.assertRaisesRegex(OG.GateRefused, 'byte limit'):
                OR.read_json(record, limit=len(raw)-1)

    def test_adoption_requires_verdict_pin_before_read(self):
        from atlas_tectonics._private.integration import reopen_fresh_restart as reader
        with self.assertRaisesRegex(reader.ReaderRefused, 'verdict pin'):
            reader.adoption_inputs(Path('absent'), 1, None)

    def test_finalise_refuses_an_omitted_receipt_pin(self):
        from atlas_tectonics._private.integration import reopen_fresh_restart as reader
        pins = ('--reopen-receipt-sha256', '--guard-receipt-sha256', '--guard-control-sha256')
        for omitted in pins:
            words = [word for pin in pins if pin != omitted for word in (pin, '0' * 64)]
            with self.subTest(omitted=omitted), self.assertRaisesRegex(reader.ReaderRefused, 'receipt pins'):
                reader.main(['--profile', 'absent.json', '--profile-sha256', '0' * 64, '--mode', 'root',
                             '--finalise', *words])

    def test_overlap_reader_keeps_reader_overlap_gate_as_sole_atlas_import(self):
        overlap_path = Path(OR.__file__).resolve()
        tree = ast.parse(overlap_path.read_text(encoding='utf-8'))
        atlas_imports = []
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith('atlas_tectonics'):
                        atlas_imports.append(alias.name)
            elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith('atlas_tectonics'):
                for alias in node.names:
                    atlas_imports.append(f'{node.module}.{alias.name}')
        self.assertEqual(
            atlas_imports,
            ['atlas_tectonics._private.integration.geometry.reader_overlap_gate'],
        )

        # Mimic tools/runs/iv1_chain.py:3498-3512 isolated loader where start_gate is absent.
        saved = _atlas_modules_snapshot()
        try:
            _clear_atlas_modules()
            stubs = {name: types.ModuleType(name) for name in _ATLAS_SUBMODULE_PACKAGES}
            stubs[_ATLAS_SUBMODULE_PACKAGES[-1]].reader_overlap_gate = OG
            sys.modules.update(stubs)
            isolated = types.ModuleType('isolated_overlap_reader')
            isolated.__file__ = str(overlap_path)
            exec(compile(overlap_path.read_bytes(), str(overlap_path), 'exec'), isolated.__dict__)
        finally:
            _restore_atlas_modules(saved)

        with tempfile.TemporaryDirectory() as folder:
            fix = _overlap_fixture(folder)
            obs = _admitted_observation(_decision(), seed=0)
            record = {
                'overlap_gate': {'gate': fix['gate_payload'], 'gate_sha256': fix['gate_pin']},
                'start_gate': obs,
                'memory_before_open_pending': obs,
            }
            binding = isolated.validate_finalise(
                record,
                expected=fix['expected'],
                path=fix['gate_file'],
                pin=fix['gate_pin'],
                producer_pins=fix['producer_pins'],
                waiter=fix['waiter'],
                memory_validator=SG.admit,
            )
            self.assertEqual(binding['gate_sha256'], fix['gate_pin'])
            tampered = dict(record, memory_before_open_pending=_admitted_observation(_decision(), seed=1))
            with self.assertRaisesRegex(SG.StartGateRefused, 'seed 0'):
                isolated.validate_finalise(
                    tampered,
                    expected=fix['expected'],
                    path=fix['gate_file'],
                    pin=fix['gate_pin'],
                    producer_pins=fix['producer_pins'],
                    waiter=fix['waiter'],
                    memory_validator=SG.admit,
                )


class StartGateSeedSubprocessTests(_SeedGateTestCase):
    def test_dual_discovery_and_pythonpath_propagation(self):
        cmd = (
            [sys.executable, '-B', str(Path(__file__).resolve()), 'StartGateSeedInProcessTests']
            if __name__ == '__main__'
            else [sys.executable, '-B', '-m', 'unittest', f'{__name__}.StartGateSeedInProcessTests']
        )
        done = subprocess.run(
            cmd,
            env=_child_env(None),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr[-2000:])
        expected = len(unittest.defaultTestLoader.getTestCaseNames(StartGateSeedInProcessTests))
        self.assertIn(f'Ran {expected} tests', done.stderr)

        probe = (
            "import importlib.util, io, pathlib, sys, unittest\n"
            "def leaves(suite):\n"
            "    for item in suite:\n"
            "        if isinstance(item, unittest.TestSuite):\n"
            "            yield from leaves(item)\n"
            "        else:\n"
            "            yield item\n"
            f"path = pathlib.Path({str(Path(__file__).resolve())!r})\n"
            "suite = unittest.defaultTestLoader.discover(str(path.parent), pattern=path.name, "
            f"top_level_dir={str(REPO_ROOT)!r})\n"
            "assert not any(k == 'atlas_tectonics' or k.startswith('atlas_tectonics.') for k in sys.modules), "
            "'import mutated sys.modules'\n"
            "in_proc = unittest.TestSuite(t for t in leaves(suite) "
            "if type(t).__name__ == 'StartGateSeedInProcessTests')\n"
            "res = unittest.TextTestRunner(stream=io.StringIO(), verbosity=0).run(in_proc)\n"
            f"assert res.wasSuccessful() and res.testsRun == {expected}, (res.testsRun, res.errors, res.failures)\n"
            "atlas_mods = [k for k in sys.modules if k == 'atlas_tectonics' or k.startswith('atlas_tectonics.')]\n"
            "if importlib.util.find_spec('shapely') is None:\n"
            "    assert not atlas_mods, f'leaked synthetic modules: {atlas_mods}'\n"
            "else:\n"
            "    assert 'atlas_tectonics' in sys.modules\n"
        )
        isolated = subprocess.run(
            [sys.executable, '-B', '-c', probe],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(isolated.returncode, 0, isolated.stderr[-2000:])

    def test_live_admit_and_child_admit_seed_matrix(self):
        decision = _decision()
        passed = _run_child(
            'admit_matrix',
            {'decision': decision, 'check_extras': True},
            pythonhashseed='0',
        )
        self.assertEqual(passed['hash_randomization'], 0)
        self.assertTrue(passed['admit']['ok'], passed['admit'])
        self.assertEqual((passed['admit']['seed'], passed['admit']['seed_type']), (0, 'int'))
        self.assertTrue(passed['child']['ok'], passed['child'])
        self.assertEqual((passed['child']['seed'], passed['child']['seed_type']), (0, 'int'))
        self.assertTrue(passed['pre_limits']['ok'], passed['pre_limits'])
        self.assertEqual((passed['pre_limits']['seed'], passed['pre_limits']['seed_type']), (0, 'int'))
        self.assertFalse(passed['child_pre_limits']['ok'])
        self.assertEqual(passed['child_pre_limits']['type'], 'StartGateRefused')
        self.assertIn('no memory limits', passed['child_pre_limits']['message'])
        self.assertFalse(passed['mem_fail']['ok'])
        self.assertEqual(passed['mem_fail']['type'], 'StartGateRefused')
        self.assertIn('start gate refused', passed['mem_fail']['message'])
        self.assertFalse(passed['child_mem_fail']['ok'])
        self.assertEqual(passed['child_mem_fail']['type'], 'StartGateRefused')
        self.assertIn('start gate refused', passed['child_mem_fail']['message'])

        for seed, flags, mutate in (
            ('1', (), False),
            ('42', (), False),
            ('random', (), False),
            (None, (), False),
            (None, (), True),
            ('0', ('-E',), False),
            ('0', ('-I',), False),
        ):
            with self.subTest(seed=seed, flags=flags, mutate=mutate):
                res = _run_child(
                    'admit_matrix',
                    {'decision': decision, 'mutate_env': mutate},
                    pythonhashseed=seed,
                    python_flags=flags,
                )
                self.assertNotEqual(res['hash_randomization'], 0)
                for fn_name in ('admit', 'child'):
                    self.assertFalse(res[fn_name]['ok'], (fn_name, res[fn_name]))
                    self.assertEqual(res[fn_name]['type'], 'StartGateRefused')
                    self.assertIn('seed 0', res[fn_name]['message'])

    def test_overlap_path1_admitted_before_gate(self):
        decision = _decision()
        with tempfile.TemporaryDirectory() as folder:
            fix = _overlap_fixture(folder)
            ok = _run_child(
                'overlap_path1',
                {'decision': decision, 'spec': fix['spec'], 'waiter': fix['waiter']},
                pythonhashseed='0',
            )
            self.assertTrue(ok['res']['ok'], ok['res'])
            self.assertTrue(ok['entered'])
            self.assertTrue(ok['has_memory_before_open_pending'])
            self.assertEqual((ok['seed'], ok['seed_type']), (0, 'int'))
            self.assertEqual(ok['save_count'], 2)

            for seed in ('1', None):
                with self.subTest(seed=seed):
                    bad = _run_child(
                        'overlap_path1',
                        {'decision': decision, 'spec': fix['spec'], 'waiter': fix['waiter']},
                        pythonhashseed=seed,
                    )
                    self.assertFalse(bad['res']['ok'], bad)
                    self.assertEqual(bad['res']['type'], 'StartGateRefused')
                    self.assertIn('seed 0', bad['res']['message'])
                    self.assertFalse(bad['entered'])
                    self.assertFalse(bad['has_memory_before_open_pending'])
                    self.assertEqual(bad['save_count'], 1)

    def test_overlap_path2_and_route2_pass_under_unseeded_finalise(self):
        decision = _decision()
        pre_limits = _pre_limits(decision)
        with tempfile.TemporaryDirectory() as folder:
            fix = _overlap_fixture(folder)
            full_obs = _admitted_observation(decision, seed=0)
            pre_obs = _admitted_observation(pre_limits, seed=0)
            records = {
                'full': {
                    'overlap_gate': {'gate': fix['gate_payload'], 'gate_sha256': fix['gate_pin']},
                    'start_gate': full_obs,
                    'memory_before_open_pending': full_obs,
                },
                'pre_limits': {
                    'overlap_gate': {'gate': fix['gate_payload'], 'gate_sha256': fix['gate_pin']},
                    'start_gate': pre_obs,
                    'memory_before_open_pending': pre_obs,
                },
            }
            r2_key, r2_snaps = _route2_fixture(folder, full_obs)
            payload = {
                'records': records,
                'expected': fix['expected'],
                'gate_file': str(fix['gate_file']),
                'gate_pin': fix['gate_pin'],
                'producer_pins': fix['producer_pins'],
                'waiter': fix['waiter'],
                'route2_key': r2_key,
                'route2_snapshots': r2_snaps,
            }
            for seed, flags in (('1', ()), (None, ()), ('0', ('-E',))):
                with self.subTest(seed=seed, flags=flags):
                    res = _run_child('overlap_path2_pass', payload, pythonhashseed=seed, python_flags=flags)
                    self.assertTrue(res['full']['ok'], res['full'])
                    self.assertEqual(res['full']['value']['gate_sha256'], fix['gate_pin'])
                    self.assertTrue(res['pre_limits']['ok'], res['pre_limits'])
                    self.assertEqual(res['pre_limits']['value']['gate_sha256'], fix['gate_pin'])
                    self.assertTrue(res['route2']['ok'], res['route2'])
                    self.assertEqual(res['route2']['value'], 123456)

    def test_overlap_path2_and_route2_refuse_tampered_missing_and_memory_under_seeded_process(self):
        decision = _decision()
        with tempfile.TemporaryDirectory() as folder:
            fix = _overlap_fixture(folder)
            good = _admitted_observation(decision, seed=0)
            base_record = {
                'overlap_gate': {'gate': fix['gate_payload'], 'gate_sha256': fix['gate_pin']},
                'start_gate': good,
                'memory_before_open_pending': good,
            }
            cases = []
            for field in ('start_gate', 'memory_before_open_pending'):
                for label, bad_seed in (
                    ('one', 1),
                    ('omitted', _OMIT),
                    ('none', None),
                    ('bool_false', False),
                    ('float_zero', 0.0),
                    ('str_zero', '0'),
                    ('neg_one', -1),
                ):
                    rec = dict(base_record)
                    rec[field] = _admitted_observation(decision, seed=bad_seed)
                    cases.append({
                        'name': f'{field}:seed:{label}',
                        'record': rec,
                        'want_type': 'StartGateRefused',
                        'want_text': 'seed 0',
                    })
                for label, bad_obs in (('none', None), ('str', 'bad'), ('list', []), ('int', 0)):
                    rec = dict(base_record)
                    rec[field] = bad_obs
                    cases.append({
                        'name': f'{field}:nondict:{label}',
                        'record': rec,
                        'want_type': 'GateRefused',
                        'want_text': 'by-need observations required',
                    })
                mem_rec = dict(base_record)
                mem_rec[field] = _admitted_observation(decision, available=decision['gate_bytes'] - 1, seed=0)
                cases.append({
                    'name': f'{field}:memory_below_gate',
                    'record': mem_rec,
                    'want_type': 'StartGateRefused',
                    'want_text': 'start gate refused',
                })
                for label, bad_obs in (
                    ('sparse', {'hash_randomization': 0}),
                    ('gate_zero_avail_zero', dict(good, gate_bytes=0, available_bytes=0)),
                ):
                    bad_rec = dict(base_record)
                    bad_rec[field] = bad_obs
                    cases.append({
                        'name': f'{field}:malformed_gate:{label}',
                        'record': bad_rec,
                        'want_type': 'StartGateRefused',
                        'want_text': 'gate_bytes',
                    })

            r2_key, r2_snaps = _route2_fixture(folder, good)
            route2_cases = []
            for label, bad_seed in (('one', 1), ('omitted', _OMIT), ('none', None), ('bool_false', False),
                                    ('float_zero', 0.0), ('str_zero', '0')):
                bad_admitted = _admitted_observation(decision, seed=bad_seed)
                bad_run = dict(r2_snaps['run'][0], start_gate=bad_admitted)
                bad_snaps = dict(r2_snaps, run=(bad_run, r2_snaps['run'][1]))
                route2_cases.append({'name': f'route2:{label}', 'snapshots': bad_snaps})

            out = _run_child(
                'overlap_path2_refusals',
                {
                    'expected': fix['expected'],
                    'gate_file': str(fix['gate_file']),
                    'gate_pin': fix['gate_pin'],
                    'producer_pins': fix['producer_pins'],
                    'waiter': fix['waiter'],
                    'cases': [{'name': c['name'], 'record': c['record']} for c in cases],
                    'route2_key': r2_key,
                    'route2_cases': route2_cases,
                },
                pythonhashseed='0',
            )
            by_name = {row['name']: row for row in out['finalise']}
            for expected in cases:
                row = by_name[expected['name']]
                with self.subTest(case=expected['name']):
                    self.assertFalse(row['ok'], row)
                    self.assertEqual(row['type'], expected['want_type'])
                    self.assertIn(expected['want_text'], row['message'])
            for row in out['route2']:
                with self.subTest(case=row['name']):
                    self.assertFalse(row['ok'], row)
                    self.assertEqual(row['type'], 'StartGateRefused')
                    self.assertIn('seed 0', row['message'])


if __name__ == '__main__':
    unittest.main()
