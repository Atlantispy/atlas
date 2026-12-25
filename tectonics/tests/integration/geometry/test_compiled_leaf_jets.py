"""Focused regression suite for the single-driver J-3 compiled leaf evaluator route."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
from atlas_tectonics.integration.parallel import worker_bootstrap as WB


LEAF_MOD = 'atlas_tectonics._private.integration.geometry.compiled_leaf_jets'
LIMBS_MOD = 'atlas_tectonics._private.integration.geometry.compiled_leaf_limbs'
PRELUDE = (
    'import json, os, sys\n'
    '_tp = [p for p in os.environ["ATLAS_TEST_PATH"].split(os.pathsep) if p]\n'
    'if os.environ.get("ATLAS_TEST_EXCLUSIVE") == "1":\n'
    '    sys.path[:] = _tp + [p for p in sys.path if not os.path.isdir(os.path.join(p, "atlas_tectonics")) and not os.path.isdir(os.path.join(p, "atlas_shared"))]\n'
    'else:\n'
    '    sys.path[:0] = _tp\n'
)


def _run_child(code: str, *, strict: bool = False, env_updates: dict[str, str] | None = None,
               remove_env: tuple[str, ...] = (), search_paths: list[str] | None = None) -> object:
    if strict:
        env = WB.clean_child_env()
        flags = ['-B', '-s', '-P']
    else:
        env = dict(os.environ)
        flags = ['-B', '-I']
    for key in remove_env:
        env.pop(key, None)
    if env_updates:
        env.update(env_updates)
    if search_paths is not None:
        env['ATLAS_TEST_PATH'] = os.pathsep.join(search_paths)
        env['ATLAS_TEST_EXCLUSIVE'] = '1'
    else:
        env['ATLAS_TEST_PATH'] = os.pathsep.join(filter(None, sys.path))
        env.pop('ATLAS_TEST_EXCLUSIVE', None)
    run = subprocess.run(
        [sys.executable, *flags, '-c', PRELUDE + code],
        capture_output=True,
        text=True,
        env=env,
        timeout=120,
    )
    if run.returncode:
        raise AssertionError(f'child exited {run.returncode}:\n{run.stderr[-2500:]}\nstdout:\n{run.stdout[-1000:]}')
    return json.loads(run.stdout.strip().splitlines()[-1])


class CompiledLeafJetsTests(unittest.TestCase):
    _tmp: tempfile.TemporaryDirectory[str]
    _cache_dir: str
    _cache_key: str

    @classmethod
    def setUpClass(cls) -> None:
        # These tests compare the Numba route with the Python one; the native kernel has its own file.
        pin = mock.patch.dict(os.environ, ATLAS_MI_NATIVE='off')
        pin.start()
        cls.addClassCleanup(pin.stop)
        cls._tmp = tempfile.TemporaryDirectory(prefix='atlas-j3-test-')
        cache_dir, cache_key = J3.ensure_warm_cache(cls._tmp.name)
        cls._cache_dir = cache_dir
        cls._cache_key = cache_key

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_plain_import_off_and_default_route_on_with_opt_out(self) -> None:
        plain = _run_child(
            '''
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics._private.integration import run_fresh_interval as RFI
from atlas_tectonics.integration.parallel import dispatch as P
print(json.dumps({
    'factory_none': IM._compiled_leaf_factory is None,
    'jets_loaded': %r in sys.modules,
    'limbs_loaded': %r in sys.modules,
    'dispatch_attempted': P._j3_route_attempted,
}))
''' % (LEAF_MOD, LIMBS_MOD),
            remove_env=('ATLAS_J3_COMPILED_CACHE', 'ATLAS_J3_CACHE_KEY', 'ATLAS_J3_CACHE_ROOT', 'NUMBA_CACHE_DIR'),
        )
        self.assertTrue(plain['factory_none'])
        self.assertFalse(plain['jets_loaded'])
        self.assertFalse(plain['limbs_loaded'])
        self.assertFalse(plain['dispatch_attempted'])

        on_default = _run_child(
            '''
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics._private.integration import run_fresh_interval as RFI
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3
route = RFI._compiled_leaf_jets_route()
print(json.dumps({
    'route': route,
    'factory_is_hook': IM._compiled_leaf_factory is J3.make_leaf_evaluator,
}))
''',
            env_updates={'ATLAS_J3_CACHE_ROOT': self._tmp.name},
            remove_env=('ATLAS_J3_COMPILED_CACHE', 'ATLAS_J3_CACHE_KEY', 'NUMBA_CACHE_DIR'),
        )
        self.assertEqual(on_default['route'], {'route': 'compiled:numba-leaf-limbs', 'generation': self._cache_key})
        self.assertEqual(len(on_default['route']['generation']), 64)
        self.assertNotIn('cache_dir', on_default['route'])
        self.assertTrue(on_default['factory_is_hook'])

        disabled = _run_child(
            '''
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics._private.integration import run_fresh_interval as RFI
route = RFI._compiled_leaf_jets_route()
print(json.dumps({
    'route': route,
    'factory_none': IM._compiled_leaf_factory is None,
    'jets_loaded': %r in sys.modules,
    'limbs_loaded': %r in sys.modules,
}))
''' % (LEAF_MOD, LIMBS_MOD),
            env_updates={'ATLAS_J3_COMPILED_CACHE': 'off'},
            remove_env=('ATLAS_J3_CACHE_KEY', 'NUMBA_CACHE_DIR'),
        )
        self.assertEqual(disabled['route'], {'route': 'disabled'})
        self.assertTrue(disabled['factory_none'])
        self.assertFalse(disabled['jets_loaded'])
        self.assertFalse(disabled['limbs_loaded'])

    def test_worker_bootstrap_strips_and_forwards_verified_cache(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                'NUMBA_CACHE_DIR': 'C:/ambient/numba',
                'NUMBA_DISABLE_JIT': '1',
                'ATLAS_J3_COMPILED_CACHE': 'C:/ambient/j3',
                'ATLAS_J3_CACHE_KEY': 'ambient-key',
            },
            clear=False,
        ):
            stripped = WB.clean_child_env()
            self.assertFalse(any(k.upper().startswith(('NUMBA_', 'ATLAS_J3_')) for k in stripped))
            forwarded = WB.clean_child_env(numba_cache_dir=self._cache_dir, j3_cache_key=self._cache_key)
            self.assertEqual(forwarded['NUMBA_CACHE_DIR'], self._cache_dir)
            self.assertEqual(forwarded['NUMBA_NUM_THREADS'], '1')
            self.assertEqual(forwarded['ATLAS_J3_COMPILED_CACHE'], self._cache_dir)
            self.assertEqual(forwarded['ATLAS_J3_CACHE_KEY'], self._cache_key)
            with self.assertRaises(ValueError):
                WB.clean_child_env(j3_cache_key=self._cache_key)
            with self.assertRaises(ValueError):
                WB.clean_child_env(numba_cache_dir=str(Path(self._cache_dir) / 'missing-subdir'))

    def test_cache_staging_race_zero_read_warm_and_driver_parity(self) -> None:
        self.assertEqual(list(Path(self._tmp.name).glob('.j3-*')), [])

        tamper_root = Path(self._tmp.name) / 'tamper-copy'
        tamper_dir = tamper_root / self._cache_key
        shutil.copytree(self._cache_dir, tamper_dir)
        nbc_files = sorted(tamper_dir.rglob('*.nbc'))
        self.assertTrue(nbc_files)
        raw = bytearray(nbc_files[0].read_bytes())
        raw[0] ^= 0x01
        nbc_files[0].write_bytes(bytes(raw))
        with self.assertRaisesRegex(ValueError, 'artifact SHA-256 mismatch'):
            J3.verify_cache_dir(tamper_dir)

        race_root = Path(self._tmp.name) / 'race-root'
        race_key = J3.cache_generation()
        race_dest = race_root / race_key
        shutil.copytree(self._cache_dir, race_dest)
        race_res = _run_child(
            '''
from unittest import mock
from pathlib import Path
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

race_root = Path(os.environ['TEST_RACE_ROOT'])
def _fail_replace(src, dst):
    raise PermissionError('simulated concurrent producer already published')

with mock.patch.object(J3, '_self_test', return_value=None), \\
     mock.patch.object(J3, '_validate_artifact_inventory', return_value=None), \\
     mock.patch.object(J3.os, 'replace', side_effect=_fail_replace):
    out_dir, out_prov = J3.prewarm_cache(race_root, lock=False)
print(json.dumps({
    'out_dir': out_dir,
    'self_test_passed': out_prov.get('self_test_passed'),
    'leftover_staging': [p.name for p in race_root.glob('.j3-*')],
}))
''',
            env_updates={'TEST_RACE_ROOT': str(race_root)},
        )
        self.assertEqual(race_res['out_dir'], str(race_dest.resolve()))
        self.assertTrue(race_res['self_test_passed'])
        self.assertEqual(race_res['leftover_staging'], [])

        fail_root = Path(self._tmp.name) / 'verify-fail-root'
        fail_res = _run_child(
            '''
from unittest import mock
from pathlib import Path
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

fail_root = Path(os.environ['TEST_FAIL_ROOT'])
key = J3.cache_generation()
raised = False
with mock.patch.object(J3, '_self_test', return_value=None):
    try:
        J3.prewarm_cache(fail_root, lock=False)
    except (FileNotFoundError, ValueError):
        raised = True
print(json.dumps({
    'raised': raised,
    'dest_exists': (fail_root / key).exists(),
    'prov_exists': (fail_root / key / J3._PROVENANCE_FILENAME).exists(),
    'leftover_staging': [p.name for p in fail_root.glob('.j3-*')],
}))
''',
            env_updates={'TEST_FAIL_ROOT': str(fail_root)},
        )
        self.assertTrue(fail_res['raised'])
        self.assertFalse(fail_res['dest_exists'])
        self.assertFalse(fail_res['prov_exists'])
        self.assertEqual(fail_res['leftover_staging'], [])

        src_id = 'a' * 64
        zero_read_root = Path(self._tmp.name) / 'zero-read-root'
        zero_read_key = J3.cache_generation(source_identity=src_id)
        zero_read_dir = zero_read_root / zero_read_key
        zero_read_dir.mkdir(parents=True)
        (zero_read_dir / J3._PROVENANCE_FILENAME).write_text('{}', encoding='utf-8')
        zero_read = _run_child(
            '''
import subprocess
from unittest import mock
from pathlib import Path
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

with mock.patch.object(Path, 'read_bytes', side_effect=AssertionError('must not read .py bytes')), \\
     mock.patch.object(Path, 'read_text', side_effect=AssertionError('must not read provenance text')), \\
     mock.patch.object(subprocess, 'run', side_effect=AssertionError('must reuse warm cache')):
    got_dir, got_key = J3.ensure_warm_cache(os.environ['TEST_ZR_ROOT'], source_identity=%r)
print(json.dumps({'dir': got_dir, 'key': got_key}))
''' % src_id,
            env_updates={'TEST_ZR_ROOT': str(zero_read_root)},
        )
        self.assertEqual(zero_read['dir'], str(zero_read_dir.resolve()))
        self.assertEqual(zero_read['key'], zero_read_key)

        with mock.patch.object(subprocess, 'run', side_effect=AssertionError('ensure_warm_cache must reuse cache')):
            reused_dir, reused_key = J3.ensure_warm_cache(self._tmp.name)
        self.assertEqual(reused_dir, self._cache_dir)
        self.assertEqual(reused_key, self._cache_key)

        got = _run_child(
            '''
from fractions import Fraction as Q
from types import SimpleNamespace
from unittest import mock
import numpy as np
from atlas_tectonics.integration.geometry import (
    differential_geometry as D,
    moving_interface_moments as IM,
    volume_bounds as B,
)
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

def _dvec(v):
    return D._store_vec(tuple(Q(x) for x in v))

layer = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
cell = SimpleNamespace(
    basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    origin_m=(Q(0), Q(0), Q(0)),
    lower_m=(Q(-3), Q(-3), Q(7)),
    upper_m=(Q(3), Q(3), Q(11)),
)
first = {'direction': _dvec((1, 0, 3)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 20))), 'prior_rotations': ()}
second = {'direction': _dvec((0, 1, 3)), 'angular_velocity_rad_s': _dvec((0, Q(1, 30), 0)), 'prior_rotations': ()}
constraints = {'c0': {'kind': 'rotated-normal', 'normal': _dvec((1, 0, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 25)))}}
literals = (('c0', 1),)
omega_i = (Q(1, 15), 0, Q(1, 20))
widths = (Q(1, 10000), Q(1, 10000))

def _snap(value):
    if isinstance(value, tuple):
        return [_snap(v) for v in value]
    if hasattr(value, 'is_signed'):
        return [str(value), bool(value.is_signed())]
    return [value.numerator, value.denominator] if hasattr(value, 'numerator') and hasattr(value, 'denominator') else str(value)

def _eval():
    budget = WorkBudget(16 << 20, max_predicate_work_units=1 << 28)
    with B._Arena(budget) as arena:
        res = IM.integrate(
            layer=layer, cell=cell, first=first, second=second, outward_sign=1,
            omega=omega_i, constraints=constraints, literals=literals,
            duration=Q(1, 100), widths=widths, max_leaves=4,
            fallback=lambda t0, t1, level: ((Q(-10), Q(10)), (Q(-10), Q(10))), arena=arena,
        )
        return {'res': _snap(res), 'wu': arena.work_units, 'peak': budget.peak_reserved_bytes}

D._ROTATION_TABLE.clear()
with mock.patch.object(D, 'ROTATION_TABLE_CAP_BYTES', 16 << 20):
    IM._compiled_leaf_factory = None
    ref = _eval()
    D._ROTATION_TABLE.clear()
    with mock.patch.object(J3, 'verify_cache_dir', side_effect=AssertionError('install must not hash')), \\
         mock.patch.object(J3, '_self_test', side_effect=AssertionError('install must not self-test')):
        route = J3.install(os.environ['TEST_J3_CACHE'])
    orig_ikey = J3._limb_interval_key
    ikey_calls = []
    def _spy_ikey(J):
        ikey_calls.append(1)
        return orig_ikey(J)
    with mock.patch.object(J3, '_limb_interval_key', side_effect=_spy_ikey):
        got = _eval()
    rot_table = D._ROTATION_TABLE.tables['b']
    owning_ok = (
        len(rot_table) > 0 and
        all(isinstance(v, tuple) and len(v) == 3 and
            all(isinstance(arr, np.ndarray) and arr.shape == (13, 2, 11) and arr.dtype == np.int64 and arr.flags.owndata
                for arr in v)
            for v in rot_table.values())
    )
    print(json.dumps({
        'route': route,
        'factory_set': IM._compiled_leaf_factory is J3.make_leaf_evaluator,
        'ref': ref,
        'got': got,
        'ikey_calls': len(ikey_calls),
        'owning_ok': owning_ok,
    }))
''',
            env_updates={
                'TEST_J3_CACHE': self._cache_dir,
                'ATLAS_J3_CACHE_KEY': self._cache_key,
                'NUMBA_CACHE_DIR': self._cache_dir,
            },
        )
        self.assertEqual(got['route'], 'compiled:numba-leaf-limbs')
        self.assertTrue(got['factory_set'])
        self.assertEqual(got['got'], got['ref'])
        self.assertLessEqual(got['ikey_calls'], 1)
        self.assertTrue(got['owning_ok'])

    def test_worker_wall_volume_gating_default_on_and_fallback_visibility(self) -> None:
        env = {
            'ATLAS_J3_COMPILED_CACHE': self._cache_dir,
            'ATLAS_J3_CACHE_KEY': self._cache_key,
            'NUMBA_CACHE_DIR': self._cache_dir,
        }
        volume_gated = _run_child(
            '''
import tempfile
from pathlib import Path
from atlas_tectonics.integration.geometry import (
    moving_face_moments as T,
    moving_interface_moments as IM,
)
from atlas_tectonics.integration.parallel import dispatch
with tempfile.TemporaryDirectory() as d:
    reached_input = False
    try:
        dispatch._complete(
            Path(d),
            b"{}",
            [{"schema": dispatch.VOLUME_SCHEMA, "support_id": "s0"}],
            {},
            {"child_budget": {"max_bytes": 1 << 20, "max_predicate_work_units": 1 << 20}},
            {"body": 0.0, "peak": 0},
        )
    except KeyError as exc:
        if exc.args != ("s0",):
            raise
        reached_input = True
print(json.dumps({
    'reached_input': reached_input,
    'jets_loaded': %r in sys.modules,
    'limbs_loaded': %r in sys.modules,
    'im_factory_none': IM._compiled_leaf_factory is None,
    't_factory_none': T._compiled_leaf_factory is None,
    'attempted': dispatch._j3_route_attempted,
}))
''' % (LEAF_MOD, LIMBS_MOD),
            env_updates=env,
        )
        self.assertTrue(volume_gated['reached_input'])
        self.assertFalse(volume_gated['jets_loaded'])
        self.assertFalse(volume_gated['limbs_loaded'])
        self.assertTrue(volume_gated['im_factory_none'])
        self.assertTrue(volume_gated['t_factory_none'])
        self.assertFalse(volume_gated['attempted'])

        wall_installed = _run_child(
            '''
import tempfile
from pathlib import Path
from atlas_tectonics.integration.geometry import (
    moving_face_moments as T,
    moving_interface_moments as IM,
)
from atlas_tectonics.integration.parallel import dispatch
with tempfile.TemporaryDirectory() as d:
    reached_input = False
    try:
        dispatch._complete(
            Path(d),
            b"{}",
            [{"kind": dispatch.WALL_KIND, "support_id": "s0"}],
            {},
            {"child_budget": {"max_bytes": 1 << 20, "max_predicate_work_units": 1 << 20}},
            {"body": 0.0, "peak": 0},
        )
    except KeyError as exc:
        if exc.args != ("s0",):
            raise
        reached_input = True
J3 = sys.modules.get(%r)
print(json.dumps({
    'reached_input': reached_input,
    'jets_loaded': J3 is not None,
    'limbs_loaded': %r in sys.modules,
    'im_factory_set': J3 is not None and IM._compiled_leaf_factory is J3.make_leaf_evaluator,
    't_factory_set': J3 is not None and T._compiled_leaf_factory is J3.make_face_leaf_evaluator,
    'attempted': dispatch._j3_route_attempted,
    'route': dispatch._j3_route_result,
}))
''' % (LEAF_MOD, LIMBS_MOD),
            env_updates=env,
        )
        self.assertTrue(wall_installed['reached_input'])
        self.assertTrue(wall_installed['jets_loaded'])
        self.assertTrue(wall_installed['limbs_loaded'])
        self.assertTrue(wall_installed['im_factory_set'])
        self.assertTrue(wall_installed['t_factory_set'])
        self.assertTrue(wall_installed['attempted'])
        self.assertEqual(wall_installed['route'], 'compiled:numba-leaf-limbs')

        batch_probe = '''
from fractions import Fraction as Q
from atlas_tectonics.integration.geometry import differential_geometry as D, volume as V
from atlas_tectonics.integration.parallel import dispatch as P
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.reuse import ExecutionContext

budget = WorkBudget(1 << 30, max_predicate_work_units=1 << 34)
layer = V.RadialLayer(Q(10), Q(0), Q(2))
voxel = V.CartesianCell((Q(-3), Q(-3), Q(7)), (Q(3), Q(3), Q(11)))
record = {
    'schema': 'atlas.differential-physical-support.v1',
    'interval_id': 'iv-test',
    'kind': 'persistent',
    'plate_id': 'p0',
    'source_key': 's0',
    'radial_layer': layer.record(),
    'voxel': voxel.record(),
    'exclusion_ids': [],
    'exclusion_cells': [],
    'material_angular_velocity_rad_s': D._store_vec((Q(1, 15), Q(0), Q(1, 20))),
    'constraints': {
        'iface': {
            'kind': 'moving-ray-edge',
            'rays': [
                {'direction': D._store_vec((1, 0, 3)), 'angular_velocity_rad_s': D._store_vec((0, 0, Q(1, 20))), 'prior_rotations': ()},
                {'direction': D._store_vec((0, 1, 3)), 'angular_velocity_rad_s': D._store_vec((0, Q(1, 30), 0)), 'prior_rotations': ()},
            ],
        },
        'c0': {'kind': 'fixed-plane', 'normal': D._store_vec((1, 0, 0)), 'offset': D._qtext(Q(-1))},
    },
    'components': [
        {'logical_cell_id': 'cell-0', 'partition_path': [0, 0], 'owner_ray_ids': ['r0'], 'constraints': [['iface', 1], ['c0', 1]]}
    ],
    'max_components': 1,
    'work_units': 1,
    'start_time_s': D._qtext(Q(0)),
    'end_time_s': D._qtext(Q(1, 100)),
    'duration_s': D._qtext(Q(1, 100)),
    'coverage': 'exact ordered Boolean partition; only zero all-time outer volumes pruned',
}
support = D._issue(D.DifferentialSupport, record, budget)
with ExecutionContext('reference') as ctx:
    session = P.BatchParallelSession(budget=budget, max_width_m3=Q(1, 10000), max_leaves=4, wall=False, workers=1, keep_workers=False)
    try:
        assert session.open(lambda: ctx), session.plan
        batch = session.launch([(support, 'cell-0', 'iface', {})], timeout=60)
        assert batch is not None, session.last_error
        req = session.member_request(support, 'cell-0', 'iface', {})
        claimed = session.claim(req, budget)
        rows = list(session.log)
        stats = dict(session.stats)
    finally:
        session.close()
print(json.dumps({
    'claimed_ok': claimed is not None,
    'stats': stats,
    'rows': rows,
}))
'''
        default_on = _run_child(batch_probe, strict=True, env_updates={'ATLAS_J3_CACHE_ROOT': self._tmp.name})
        self.assertTrue(default_on['claimed_ok'])
        self.assertEqual(default_on['stats']['adopted'], 1)
        self.assertEqual(default_on['stats']['leaf_route_fallback'], 0)
        self.assertEqual(default_on['rows'][0]['leaf_route'], 'compiled:numba-leaf-limbs')

        # Shorter than the key it replaces, so the copy fits wherever the warm cache fitted (Windows stops at 260).
        partial_cache = Path(self._tmp.name) / 'partial-miss'
        shutil.copytree(self._cache_dir, partial_cache)
        deleted_nbc = next(p for p in sorted(partial_cache.rglob('*.nbc')) if '.jet_mul-' in p.name)
        deleted_nbc.unlink()
        before_files = sorted(p.relative_to(partial_cache).as_posix() for p in partial_cache.rglob('*') if p.is_file())

        rfi_miss = _run_child(
            '''
from atlas_tectonics._private.integration import run_fresh_interval as RFI
print(json.dumps(RFI._compiled_leaf_jets_route()))
''',
            env_updates={'ATLAS_J3_COMPILED_CACHE': str(partial_cache)},
        )
        self.assertEqual(rfi_miss, {'route': 'unavailable:cache_miss', 'generation': None})

        fallback = _run_child(batch_probe, strict=True, env_updates={'ATLAS_J3_COMPILED_CACHE': str(partial_cache)})
        after_files = sorted(p.relative_to(partial_cache).as_posix() for p in partial_cache.rglob('*') if p.is_file())
        self.assertEqual(after_files, before_files)
        self.assertTrue(fallback['claimed_ok'])
        self.assertEqual(fallback['stats']['adopted'], 1)
        self.assertEqual(fallback['stats']['leaf_route_fallback'], 1)
        self.assertEqual(len(fallback['rows']), 1)
        self.assertEqual(fallback['rows'][0]['leaf_route'], 'unavailable:cache_miss')

        wall_probe = '''
from fractions import Fraction as Q
from pathlib import Path
from atlas_tectonics.integration.geometry import differential_geometry as D, volume as V
from atlas_tectonics.integration.parallel import dispatch as P
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.reuse import ExecutionContext

budget = WorkBudget(1 << 30, max_predicate_work_units=1 << 34)
layer = V.RadialLayer(Q(10), Q(0), Q(2))
voxel = V.CartesianCell((Q(-3), Q(-3), Q(7)), (Q(3), Q(3), Q(11)))
record = {
    'schema': 'atlas.differential-physical-support.v1',
    'interval_id': 'iv-test',
    'kind': 'persistent',
    'plate_id': 'p0',
    'source_key': 's0',
    'radial_layer': layer.record(),
    'voxel': voxel.record(),
    'exclusion_ids': [],
    'exclusion_cells': [],
    'material_angular_velocity_rad_s': D._store_vec((Q(1, 15), Q(0), Q(1, 20))),
    'constraints': {
        'iface': {
            'kind': 'moving-ray-edge',
            'rays': [
                {'direction': D._store_vec((1, 0, 3)), 'angular_velocity_rad_s': D._store_vec((0, 0, Q(1, 20))), 'prior_rotations': ()},
                {'direction': D._store_vec((0, 1, 3)), 'angular_velocity_rad_s': D._store_vec((0, Q(1, 30), 0)), 'prior_rotations': ()},
            ],
        },
        'c0': {'kind': 'fixed-plane', 'normal': D._store_vec((1, 0, 0)), 'offset': D._qtext(Q(-1))},
    },
    'components': [
        {'logical_cell_id': 'cell-0', 'partition_path': [0, 0], 'owner_ray_ids': ['r0'], 'constraints': [['iface', 1], ['c0', 1]]}
    ],
    'max_components': 1,
    'work_units': 1,
    'start_time_s': D._qtext(Q(0)),
    'end_time_s': D._qtext(Q(1, 100)),
    'duration_s': D._qtext(Q(1, 100)),
    'coverage': 'exact ordered Boolean partition; only zero all-time outer volumes pruned',
}
support = D._issue(D.DifferentialSupport, record, budget)
with ExecutionContext('reference') as ctx:
    session = P.BatchParallelSession(budget=budget, max_width_m3=Q(1, 10000), max_leaves=4, wall=True, workers=1, keep_workers=False)
    try:
        assert session.open(lambda: ctx), session.plan
        leaf_cache = list(session._leaf_cache)
        batch = session.launch([(support, 'cell-0', 0, {'end': 1})], timeout=60)
        assert batch is not None, session.last_error
        req = session.member_request(support, 'cell-0', 0, {'end': 1})
        claimed = session.claim(req, budget)
        rows = list(session.log)
        stats = dict(session.stats)
    finally:
        session.close()
print(json.dumps({
    'claimed_ok': claimed is not None,
    'claimed': None if claimed is None else claimed.encoded.decode('utf-8'),
    'leaf_cache': leaf_cache,
    'stats': stats,
    'rows': rows,
}))
'''
        empty_root = Path(self._tmp.name) / 'wall-unset-root'
        empty_root.mkdir()
        wall_unset = _run_child(wall_probe, strict=True, env_updates={'ATLAS_J3_CACHE_ROOT': str(empty_root)})
        self.assertTrue(wall_unset['claimed_ok'])
        self.assertEqual(wall_unset['leaf_cache'], [None, None])
        self.assertEqual(list(empty_root.iterdir()), [])
        self.assertNotIn('leaf_route', wall_unset['rows'][0])

        wall_on = _run_child(wall_probe, strict=True, env_updates=env)
        self.assertTrue(wall_on['claimed_ok'])
        self.assertEqual(wall_on['claimed'], wall_unset['claimed'])
        self.assertEqual(wall_on['stats']['adopted'], 1)
        self.assertEqual(wall_on['stats']['leaf_route_fallback'], 0)
        self.assertEqual(wall_on['stats'].get('leaf_route_missing_adopted', 0), 0)
        self.assertEqual(wall_on['rows'][0]['leaf_route'], 'compiled:numba-leaf-limbs')

        wall_miss = _run_child(wall_probe, strict=True, env_updates={'ATLAS_J3_COMPILED_CACHE': str(partial_cache)})
        self.assertEqual(sorted(p.relative_to(partial_cache).as_posix() for p in partial_cache.rglob('*') if p.is_file()), before_files)
        self.assertTrue(wall_miss['claimed_ok'])
        self.assertEqual(wall_miss['claimed'], wall_unset['claimed'])
        self.assertEqual(wall_miss['stats']['adopted'], 1)
        self.assertEqual(wall_miss['stats']['leaf_route_fallback'], 1)
        self.assertEqual(wall_miss['stats'].get('leaf_route_missing_adopted', 0), 0)
        self.assertEqual(wall_miss['rows'][0]['leaf_route'], 'unavailable:cache_miss')

    def test_lazy_cut_normals(self) -> None:
        got = _run_child(
            '''
from contextlib import ExitStack
from fractions import Fraction as Q
from types import SimpleNamespace
import traceback
from unittest import mock
from atlas_tectonics.integration.geometry import (
    differential_geometry as D,
    moving_face_moments as T,
    moving_interface_moments as IM,
    volume_bounds as B,
)
from atlas_shared.execution.budgets import (
    MemoryLimitError,
    PredicateWorkLimitError,
    WorkBudget,
)
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

def _dvec(v):
    return D._store_vec(tuple(Q(x) for x in v))

def _snap(value):
    if isinstance(value, tuple):
        return [_snap(v) for v in value]
    if hasattr(value, 'is_signed'):
        return [str(value), bool(value.is_signed())]
    return [value.numerator, value.denominator] if hasattr(value, 'numerator') and hasattr(value, 'denominator') else str(value)

layer = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
omega_i = (Q(1, 15), 0, Q(1, 20))
widths = (Q(1, 10000), Q(1, 10000))
_fb = lambda t0, t1, level: ((Q(-10), Q(10)), (Q(-10), Q(10)))

# (b) Early exit on c_early skips unused cut normal c_skip
cell_early = SimpleNamespace(
    basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    origin_m=(Q(0), Q(0), Q(0)),
    lower_m=(Q(-3), Q(-3), Q(7)),
    upper_m=(Q(3), Q(3), Q(11)),
)
first_early = {'direction': _dvec((1, 0, 3)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 20))), 'prior_rotations': ()}
second_early = {'direction': _dvec((0, 1, 3)), 'angular_velocity_rad_s': _dvec((0, Q(1, 30), 0)), 'prior_rotations': ()}
c_early = {'kind': 'rotated-normal', 'normal': _dvec((-10, 0, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 25)))}
c_skip = {'kind': 'rotated-normal', 'normal': _dvec((0, 1, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 17)))}
cons_early = {'c_early': c_early, 'c_skip': c_skip}
lits_early = (('c_early', 1), ('c_skip', 1))

# (c) reduced_line cut c_red entering active populates world_normals for later rearrange() on c_lat
cell_red = SimpleNamespace(
    basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)),
    origin_m=(Q(0), Q(0), Q(0)),
    lower_m=(Q(1), Q(1), Q(7)),
    upper_m=(Q(3), Q(3), Q(11)),
)
first_red = {'direction': _dvec((1, 0, 3)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 10))), 'prior_rotations': ()}
second_red = {'direction': _dvec((0, 1, 3)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 10))), 'prior_rotations': ()}
c_red = {'kind': 'rotated-normal', 'normal': _dvec((-3, -3, 1)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 20)))}
c_lat = {'kind': 'rotated-normal', 'normal': _dvec((1, -1, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 20)))}
cons_red = {'c_red': c_red, 'c_lat': c_lat}
lits_red = (('c_red', 1), ('c_lat', -1))

# (d) Mid-clip PredicateWorkLimitError / MemoryLimitError inside line_for -> _normal / _limb_normal
c_ok = {'kind': 'rotated-normal', 'normal': _dvec((1, 0, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 25)))}
c_boom = {
    'kind': 'snapshot-rotated',
    'snapshot_offset_s': D._qtext(Q(1, 100)),
    'angular_velocity_rad_s': _dvec((Q(1, 30), 0, Q(1, 17))),
    'constraint': {'kind': 'rotated-normal', 'normal': _dvec((0, 1, 0)), 'angular_velocity_rad_s': _dvec((0, Q(1, 19), Q(1, 23)))},
}
cons_abort = {'c_ok': c_ok, 'c_boom': c_boom}
lits_abort = (('c_ok', 1), ('c_boom', 1))

def _run_case(cell, first, second, cons, lits, max_leaves, *, mark_key=None):
    D._ROTATION_TABLE.clear()
    seen = []
    cpf_hits = []
    red_hits = []
    marks = []
    orig_tn = T._normal
    orig_ln = J3._limb_normal
    orig_cpf = IM._common_plane_factor
    orig_red = IM._reduced_normal_admitted
    budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)
    arena_holder = [None]

    def spy_tn(c, bounds, J, arena, **kw):
        for k, v in cons.items():
            if c is v:
                seen.append(k)
                if k == mark_key and arena_holder[0] is not None:
                    marks.append(arena_holder[0].work_units)
        return orig_tn(c, bounds, J, arena, **kw)

    def spy_ln(be, c, bounds, J, arena, **kw):
        for k, v in cons.items():
            if c is v:
                seen.append(k)
                if k == mark_key and arena_holder[0] is not None:
                    marks.append(arena_holder[0].work_units)
        return orig_ln(be, c, bounds, J, arena, **kw)

    def spy_cpf(*args):
        res = orig_cpf(*args)
        if res is not None:
            cpf_hits.append(True)
        return res

    def spy_red(*args):
        red_hits.append(True)
        return orig_red(*args)

    with mock.patch.object(T, '_normal', side_effect=spy_tn), \\
         mock.patch.object(J3, '_limb_normal', side_effect=spy_ln), \\
         mock.patch.object(IM, '_common_plane_factor', side_effect=spy_cpf), \\
         mock.patch.object(IM, '_reduced_normal_admitted', side_effect=spy_red):
        with B._Arena(budget) as arena:
            arena_holder[0] = arena
            res = IM.integrate(
                layer=layer, cell=cell, first=first, second=second, outward_sign=1,
                omega=omega_i, constraints=cons, literals=lits, duration=Q(1, 100),
                widths=widths, max_leaves=max_leaves, fallback=_fb, arena=arena,
            )
    return {
        'res': _snap(res),
        'wu': arena.work_units,
        'peak': budget.peak_reserved_bytes,
        'seen': seen,
        'cpf_hits': len(cpf_hits),
        'red_hits': len(red_hits),
        'marks': marks,
    }

def _run_abort(exc_cls, max_wu, *, room=None):
    # room: bytes left once c_boom is reached, so an earlier, higher peak cannot hide the refusal.
    D._ROTATION_TABLE.clear()
    budget = WorkBudget(64 << 20, max_predicate_work_units=max_wu)
    held = ExitStack()
    orig_tn = T._normal
    orig_ln = J3._limb_normal
    in_cut = []
    raised = False
    frames = []

    def reached():
        in_cut.append('c_boom')
        if room is not None:
            held.enter_context(budget.reserve(budget.available_bytes-room, category='test-squeeze'))

    def spy_tn(c, bounds, J, arena, **kw):
        if c is c_boom:
            reached()
        return orig_tn(c, bounds, J, arena, **kw)

    def spy_ln(be, c, bounds, J, arena, **kw):
        if c is c_boom:
            reached()
        return orig_ln(be, c, bounds, J, arena, **kw)

    try:
        with held, mock.patch.object(T, '_normal', side_effect=spy_tn), \\
             mock.patch.object(J3, '_limb_normal', side_effect=spy_ln):
            with B._Arena(budget) as arena:
                IM.integrate(
                    layer=layer, cell=cell_red, first=first_early, second=second_early, outward_sign=1,
                    omega=omega_i, constraints=cons_abort, literals=lits_abort, duration=Q(1, 100),
                    widths=widths, max_leaves=2, fallback=_fb, arena=arena,
                )
    except exc_cls as exc:
        raised = True
        frames = [f.name for f in traceback.extract_tb(exc.__traceback__)]
    return {
        'raised': raised,
        'reserved_bytes': budget.reserved_bytes,
        'in_cut': in_cut,
        'frames': frames,
    }

with mock.patch.object(D, 'ROTATION_TABLE_CAP_BYTES', 16 << 20):
    IM._compiled_leaf_factory = None
    im_early = _run_case(cell_early, first_early, second_early, cons_early, lits_early, 4)
    im_red = _run_case(cell_red, first_red, second_red, cons_red, lits_red, 2)
    im_abort_base = _run_case(cell_red, first_early, second_early, cons_abort, lits_abort, 2, mark_key='c_boom')
    im_wu_abort = _run_abort(PredicateWorkLimitError, im_abort_base['marks'][0] + 500)
    im_mem_abort = _run_abort(MemoryLimitError, 1 << 28, room=5000)

    J3.install(os.environ['TEST_J3_CACHE'])
    j3_early = _run_case(cell_early, first_early, second_early, cons_early, lits_early, 4)
    j3_red = _run_case(cell_red, first_red, second_red, cons_red, lits_red, 2)
    j3_abort_base = _run_case(cell_red, first_early, second_early, cons_abort, lits_abort, 2, mark_key='c_boom')
    j3_wu_abort = _run_abort(PredicateWorkLimitError, j3_abort_base['marks'][0] + 500)
    j3_mem_abort = _run_abort(MemoryLimitError, 1 << 28, room=5000)

print(json.dumps({
    'im_early': im_early,
    'j3_early': j3_early,
    'im_red': im_red,
    'j3_red': j3_red,
    'im_abort_base': im_abort_base,
    'j3_abort_base': j3_abort_base,
    'im_wu_abort': im_wu_abort,
    'im_mem_abort': im_mem_abort,
    'j3_wu_abort': j3_wu_abort,
    'j3_mem_abort': j3_mem_abort,
}))
''',
            env_updates={
                'TEST_J3_CACHE': self._cache_dir,
                'ATLAS_J3_CACHE_KEY': self._cache_key,
                'NUMBA_CACHE_DIR': self._cache_dir,
            },
        )
        for key in ('res', 'wu', 'peak'):
            self.assertEqual(got['j3_early'][key], got['im_early'][key])
            self.assertEqual(got['j3_red'][key], got['im_red'][key])
            self.assertEqual(got['j3_abort_base'][key], got['im_abort_base'][key])
        self.assertIn('c_early', got['im_early']['seen'])
        self.assertIn('c_early', got['j3_early']['seen'])
        self.assertNotIn('c_skip', got['im_early']['seen'])
        self.assertNotIn('c_skip', got['j3_early']['seen'])
        self.assertIn('c_red', got['im_red']['seen'])
        self.assertIn('c_red', got['j3_red']['seen'])
        self.assertGreaterEqual(got['im_red']['red_hits'], 1)
        self.assertGreaterEqual(got['im_red']['cpf_hits'], 1)
        self.assertGreaterEqual(got['j3_red']['cpf_hits'], 1)
        for abort_key, expected_site in (
            ('im_wu_abort', ('clip', 'line_for', '_normal')),
            ('im_mem_abort', ('clip', 'line_for', '_normal')),
            ('j3_wu_abort', ('clip', 'line_for', '_limb_normal')),
            ('j3_mem_abort', ('clip', 'line_for', '_limb_normal')),
        ):
            self.assertTrue(got[abort_key]['raised'], abort_key)
            self.assertEqual(got[abort_key]['reserved_bytes'], 0, abort_key)
            self.assertEqual(got[abort_key]['in_cut'], ['c_boom'], abort_key)
            frames = [f for f in got[abort_key]['frames'] if f not in ('__call__', '_mock_call', '_execute_mock_call', 'spy_tn', 'spy_ln')]
            self.assertTrue(
                any(tuple(frames[i:i + 3]) == expected_site for i in range(len(frames) - 2)),
                (abort_key, expected_site, got[abort_key]['frames']),
            )

    def test_moving_face_limb_evaluator_parity(self) -> None:
        got = _run_child(
            '''
from fractions import Fraction as Q
from unittest import mock
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics.integration.geometry import (
    differential_geometry as D,
    moving_face_moments as T,
    volume as V,
    volume_bounds as B,
    volume_overlap as O,
    wall_measures as W,
)
from atlas_tectonics._private.integration.geometry import compiled_leaf_jets as J3

def _fallback(record, component, layer, face, omega, arena):
    velocity = tuple(O._dot(face[3], O._cross(omega, p)) for p in (face[1], face[2], face[0]))
    def fallback(bounds, start, end, level):
        with W._chain(arena) as chain:
            rectangle = W._rectangle(bounds)
            posed = {n: G._constraint_boxes(record['constraints'][n], start, end, level, arena)
                     for n, _ in component['constraints']}
            extrema = G._face_coordinate_extrema(face, bounds)
            radial = W._radial_planes_pair(face, bounds, layer, W._face_dots(face),
                                           (layer.bottom_radius_m**2, layer.top_radius_m**2))
            shapes = []
            for inner in (True, False):
                polygon = rectangle
                for name, sign in component['constraints']:
                    normal, offset = posed[name]
                    polygon = chain.clip(polygon, G._boxed_constraint_lines(face, extrema, normal, offset, sign, inner))
                    if not polygon:
                        break
                for line in radial[0 if inner else 1]:
                    polygon = chain.clip(polygon, line)
                shapes.append(polygon)
            return tuple(tuple(chain.integral(chain.clip(p, tuple(s*q for q in velocity)), tuple(s*q for q in velocity))
                               *(end-start) for p in shapes) for s in (-1, 1))
    return fallback

G = D
SPIN = (Q(0), Q(1, 10), Q(1, 10))
TILT = (Q(0), Q(1, 50), Q(1, 50))
UP = ((Q(10), Q(10), Q(70)), (Q(20), Q(20), Q(80)), 1)
ORIGIN_CELL = ((Q(-10), Q(-10), Q(0)), (Q(10), Q(10), Q(10)), 0)
START_CELL = ((Q(0), Q(0), Q(0)), (Q(10), Q(10), Q(10)), 0)

def _plane(normal, omega, theta=(Q(0),)*3):
    if any(theta):
        return {
            'kind': 'snapshot-rotated', 'snapshot_offset_s': G._qtext(Q(1)),
            'angular_velocity_rad_s': G._store_vec(omega),
            'constraint': {'kind': 'rotated-normal', 'normal': G._store_vec(normal),
                           'angular_velocity_rad_s': G._store_vec(theta)},
        }
    return {'kind': 'rotated-normal', 'normal': G._store_vec(normal), 'angular_velocity_rad_s': G._store_vec(omega)}

def _make_cases():
    cases = {}
    # (a) Ordinary offset rotating wall
    eps = Q(1, 10**16)
    v0 = (Q(13), Q(13), Q(80))
    m1, m2 = O._cross(v0, (Q(1), Q(0), Q(0))), O._cross(v0, (Q(0), Q(1), Q(0)))
    cases['ordinary'] = (UP, (Q(100), Q(0), Q(100)), SPIN, Q(1, 100), 8, {
        'a_m1': _plane(m1, SPIN),
        'b_m2': _plane(m2, SPIN),
        'c_cut': _plane(tuple(a + b + eps * x for a, b, x in zip(m1, m2, v0, strict=True)), SPIN),
    }, [('a_m1', 1), ('b_m2', 1), ('c_cut', 1)])
    # (b) Annular wall: outer r=84 (r^2=7056) and inner r=83 (r^2=6889) both cut [15,20]^2 at z=80 (r^2 in [6850, 7200])
    cases['annular'] = (UP, (Q(84), Q(0), Q(1)), SPIN, Q(1, 100), 8, {
        'a_m1': _plane((Q(1), Q(0), Q(-3, 16)), (Q(0), Q(1, 10), Q(1, 10))),
        'b_m2': _plane((Q(0), Q(1), Q(-3, 16)), (Q(1, 10), Q(0), Q(1, 10))),
    }, [('a_m1', 1), ('b_m2', 1)])
    # (c) Homogeneous-origin crossing: strict lo < 0 <= hi on a homogeneous edge away from _PHYSICAL_ORIGIN
    cases['origin_crossing'] = (ORIGIN_CELL, (Q(100), Q(0), Q(100)), SPIN, Q(1, 100), 4, {
        'a_m1': _plane((Q(1), Q(0), Q(0)), (Q(0), Q(0), Q(1, 5))),
        'b_cut': _plane((Q(0), Q(1), Q(0)), (Q(0), Q(0), Q(-1, 5))),
    }, [('a_m1', 1), ('b_cut', 1)])
    # (d) Offset/shared_rotation (with theta tilt) + at_start==0 departure/event wall
    v1 = (Q(20), Q(15), Q(80))
    n1 = O._cross(v1, (Q(1), Q(0), Q(0)))
    cases['offset_tilt'] = (UP, (Q(100), Q(0), Q(100)), SPIN, Q(1, 100), 8, {
        'm1': _plane(n1, SPIN, theta=TILT),
        'c': _plane(tuple(a + eps * x for a, x in zip(n1, v1, strict=True)), SPIN, theta=TILT),
    }, [('m1', 1), ('c', 1)])
    cases['start_event'] = (START_CELL, (Q(100), Q(0), Q(100)), SPIN, Q(1, 50), 8, {
        'p0': _plane((Q(1), Q(-1), Q(0)), (Q(0), Q(0), Q(1, 2))),
        'p1': {'kind': 'fixed-plane', 'normal': G._store_vec((Q(1), Q(1), Q(0))), 'offset': G._qtext(Q(10))},
    }, [('p0', 1), ('p1', 1)])
    return cases

def _snap_bounds(bounds):
    return [[q.numerator, q.denominator] for pair in bounds for q in pair]

def _run(spec, *, compiled, spy=None):
    G._ROTATION_TABLE.clear()
    cell_spec, layer_spec, omega, duration, max_leaves, constraints, literals = spec
    budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)
    lo, hi, end = cell_spec
    face = W._face(V.CartesianCell(lo, hi, budget=budget), 2, end)
    layer = V.RadialLayer(*layer_spec, budget=budget)
    record, component = {'constraints': constraints}, {'constraints': literals}
    saved = T._compiled_leaf_factory
    if compiled:
        def wrapped_factory(**kw):
            pair = J3.make_face_leaf_evaluator(**kw)
            if spy is not None:
                spy['factory_calls'] += 1
            if pair is None:
                return None
            ev, en = pair
            def spy_ev(bounds, reference, radius=None, event_hint=None):
                if spy is not None:
                    spy['eval_calls'] += 1
                return ev(bounds, reference, radius, event_hint)
            def spy_en(*args):
                if spy is not None:
                    spy['enclose_calls'] += 1
                return en(*args)
            return spy_ev, spy_en
        T._compiled_leaf_factory = wrapped_factory
    else:
        T._compiled_leaf_factory = None
    try:
        with B._Arena(budget) as arena:
            bounds, leaves, met = T.integrate(
                record, component, layer, face, omega, (), (Q(1, 10**12), Q(1, 10**12)), duration,
                fallback=_fallback(record, component, layer, face, omega, arena), max_leaves=max_leaves, arena=arena,
            )
            wu = arena.work_units
        peak = budget.peak_reserved_bytes
        left = budget.reserved_bytes
    finally:
        T._compiled_leaf_factory = saved
    return {'bounds': _snap_bounds(bounds), 'leaves': leaves, 'met': met, 'wu': wu, 'peak': peak, 'left': left}

J3.install(os.environ['TEST_J3_CACHE'])
out = {}
orig_clip = J3._fast_clip
for name, spec in _make_cases().items():
    ref = _run(spec, compiled=False)
    spy = {'factory_calls': 0, 'eval_calls': 0, 'enclose_calls': 0, 'origin_hits': 0}
    def spy_clip(*args, **kw):
        oc = kw.get('origin_crossing')
        if oc is not None:
            def wrapped_oc(*oa, **okw):
                res = oc(*oa, **okw)
                if res is not None:
                    spy['origin_hits'] += 1
                return res
            kw['origin_crossing'] = wrapped_oc
        return orig_clip(*args, **kw)
    with mock.patch.object(J3, '_fast_clip', side_effect=spy_clip):
        got = _run(spec, compiled=True, spy=spy)
    out[name] = {'ref': ref, 'got': got, 'spy': spy}

# Bypass checks: moments_only, polynomials, passive, and _RationalIntervals
bypass_calls = []
def count_factory(**kw):
    bypass_calls.append(1)
    return J3.make_face_leaf_evaluator(**kw)
saved_f = T._compiled_leaf_factory
T._compiled_leaf_factory = count_factory
try:
    budget = WorkBudget(64 << 20, max_predicate_work_units=1 << 28)
    lo, hi, end = UP
    face = W._face(V.CartesianCell(lo, hi, budget=budget), 2, end)
    layer = V.RadialLayer(Q(100), Q(0), Q(100), budget=budget)
    rec = {'constraints': {'p': _plane((Q(1), Q(0), Q(0)), SPIN)}}
    comp = {'constraints': [('p', 1)]}
    with B._Arena(budget) as arena:
        def _bypass_fb(polys, *, only=False):
            flux_fb = None if only else _fallback(rec, comp, layer, face, SPIN, arena)
            def fb(bounds, start, end, level):
                area_dt = (bounds[0][1] - bounds[0][0]) * (bounds[1][1] - bounds[1][0]) * (end - start)
                um = max(abs(bounds[0][0]), abs(bounds[0][1]))
                vm = max(abs(bounds[1][0]), abs(bounds[1][1]))
                moms = tuple(
                    (Q(0), sum(abs(c) * um**i * vm**j for (i, j), c in p.items()) * area_dt)
                    for p in polys
                )
                return moms if only else (*flux_fb(bounds, start, end, level), *moms)
            return fb
        m_polys = ({(0, 0): Q(1)},)
        p_polys = ({(1, 0): Q(1)},)
        b_m = T.integrate(rec, comp, layer, face, None, m_polys, (Q(1, 10**6),), Q(1, 100),
                          fallback=_bypass_fb(m_polys, only=True), max_leaves=2, arena=arena, moments_only=True)
        b_p = T.integrate(rec, comp, layer, face, SPIN, p_polys, (Q(1, 10**6),)*3, Q(1, 100),
                          fallback=_bypass_fb(p_polys), max_leaves=2, arena=arena)
        b_x = T.integrate(rec, comp, layer, face, SPIN, (), (Q(1, 10**6),)*2, Q(1, 100),
                          fallback=_bypass_fb(()), max_leaves=2, arena=arena, passive=(0,))
        bypass_lens = [len(b_m[0]), len(b_p[0]), len(b_x[0])]
    rat_res = J3.make_face_leaf_evaluator(
        J=T._Jets(T._RationalIntervals()), face=face, proof_record=rec, signs={}, sorted_literals=(),
        ordered_edges=(), order=lambda x: x, velocity=(Q(0), Q(0), Q(0)), velocity_lines=(),
        radial_cut=False, face_offset=Q(0), shift=(Q(0), Q(0)), disk_radii_squared=(Q(0), Q(0)),
        rectangle_lines={}, initial_polygon=(), origin_proof=None, rigid_path=lambda c: None,
        incidence=None, shared_rays=None, start_predicate=None, shared_rotation=None, fixed_corner=None, arena=None,
    )
finally:
    T._compiled_leaf_factory = saved_f

print(json.dumps({
    'cases': out,
    'bypass_calls': len(bypass_calls),
    'bypass_lens': bypass_lens,
    'rat_is_none': rat_res is None,
}))
''',
            env_updates={
                'TEST_J3_CACHE': self._cache_dir,
                'ATLAS_J3_CACHE_KEY': self._cache_key,
                'NUMBA_CACHE_DIR': self._cache_dir,
            },
        )
        for name, entry in got['cases'].items():
            with self.subTest(case=name):
                self.assertEqual(entry['got'], entry['ref'])
                self.assertEqual(entry['got']['left'], 0)
                self.assertGreaterEqual(entry['spy']['factory_calls'], 1)
                self.assertGreaterEqual(entry['spy']['eval_calls'], 2)
                self.assertGreaterEqual(entry['spy']['enclose_calls'], 1)
        self.assertGreaterEqual(got['cases']['origin_crossing']['spy']['origin_hits'], 1)
        self.assertEqual(got['bypass_calls'], 0)
        self.assertEqual(got['bypass_lens'], [1, 3, 2])
        self.assertTrue(got['rat_is_none'])


if __name__ == '__main__':
    unittest.main(verbosity=2)
