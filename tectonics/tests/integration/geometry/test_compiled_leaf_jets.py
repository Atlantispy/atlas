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
from atlas_tectonics.integration.resources import WorkBudget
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
        for mode, req_literal in (
            ('wall', '{"kind": dispatch.WALL_KIND, "support_id": "s0"}'),
            ('volume', '{"schema": dispatch.VOLUME_SCHEMA, "support_id": "s0"}'),
        ):
            with self.subTest(mode=mode):
                gated = _run_child(
                    '''
import tempfile
from pathlib import Path
from atlas_tectonics.integration.geometry import moving_interface_moments as IM
from atlas_tectonics.integration.parallel import dispatch
with tempfile.TemporaryDirectory() as d:
    try:
        dispatch._complete(Path(d), b"{}", [%s], {}, None, {"body": 0.0, "peak": 0})
    except Exception:
        pass
print(json.dumps({
    'jets_loaded': %r in sys.modules,
    'limbs_loaded': %r in sys.modules,
    'factory_none': IM._compiled_leaf_factory is None,
    'attempted': dispatch._j3_route_attempted,
}))
''' % (req_literal, LEAF_MOD, LIMBS_MOD),
                    env_updates=env,
                )
                self.assertFalse(gated['jets_loaded'])
                self.assertFalse(gated['limbs_loaded'])
                self.assertTrue(gated['factory_none'])
                self.assertFalse(gated['attempted'])

        batch_probe = '''
from fractions import Fraction as Q
from atlas_tectonics.integration.geometry import differential_geometry as D, volume as V
from atlas_tectonics.integration.parallel import dispatch as P
from atlas_tectonics.integration.resources import WorkBudget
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

        partial_cache = Path(self._tmp.name) / 'partial-miss-root' / self._cache_key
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

    def test_lazy_cut_normals(self) -> None:
        got = _run_child(
            '''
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
from atlas_tectonics.integration.resources import (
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
                    marks.append((arena_holder[0].work_units, budget.peak_reserved_bytes))
        return orig_tn(c, bounds, J, arena, **kw)

    def spy_ln(be, c, bounds, J, arena, **kw):
        for k, v in cons.items():
            if c is v:
                seen.append(k)
                if k == mark_key and arena_holder[0] is not None:
                    marks.append((arena_holder[0].work_units, budget.peak_reserved_bytes))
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

def _run_abort(exc_cls, max_bytes, max_wu):
    D._ROTATION_TABLE.clear()
    budget = WorkBudget(max_bytes, max_predicate_work_units=max_wu)
    orig_tn = T._normal
    orig_ln = J3._limb_normal
    in_cut = []
    raised = False
    frames = []

    def spy_tn(c, bounds, J, arena, **kw):
        if c is c_boom:
            in_cut.append('c_boom')
        return orig_tn(c, bounds, J, arena, **kw)

    def spy_ln(be, c, bounds, J, arena, **kw):
        if c is c_boom:
            in_cut.append('c_boom')
        return orig_ln(be, c, bounds, J, arena, **kw)

    try:
        with mock.patch.object(T, '_normal', side_effect=spy_tn), \\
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
    im_wu_abort = _run_abort(PredicateWorkLimitError, 64 << 20, im_abort_base['marks'][0][0] + 500)
    im_mem_abort = _run_abort(MemoryLimitError, im_abort_base['marks'][0][1] + 5000, 1 << 28)

    J3.install(os.environ['TEST_J3_CACHE'])
    j3_early = _run_case(cell_early, first_early, second_early, cons_early, lits_early, 4)
    j3_red = _run_case(cell_red, first_red, second_red, cons_red, lits_red, 2)
    j3_abort_base = _run_case(cell_red, first_early, second_early, cons_abort, lits_abort, 2, mark_key='c_boom')
    j3_wu_abort = _run_abort(PredicateWorkLimitError, 64 << 20, j3_abort_base['marks'][0][0] + 500)
    j3_mem_abort = _run_abort(MemoryLimitError, j3_abort_base['marks'][0][1] + 5000, 1 << 28)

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


if __name__ == '__main__':
    unittest.main(verbosity=2)
