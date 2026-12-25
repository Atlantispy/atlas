"""Fast stdlib regression tests for diagnostic chain restart, rollback, S-3/S-4, and WriteCost."""
from __future__ import annotations

import ast
import contextlib
import copy
import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parents[1]
TOOLS_DIR = REPO_ROOT / 'tools'
SHARED_SRC = REPO_ROOT / 'shared' / 'src'
TECTONICS_SRC = REPO_ROOT / 'tectonics' / 'src'
CHAIN_RESTART = TOOLS_DIR / 'runs' / 'chain_restart.py'

for _p in (str(TOOLS_DIR), str(SHARED_SRC)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:
    import psutil  # noqa: F401
except ImportError:
    import types as _types
    _psutil = _types.ModuleType('psutil')
    _psutil.cpu_count = lambda logical=True: 4 if logical else 2
    _psutil.cpu_percent = lambda interval=0.0: 10.0
    _psutil.virtual_memory = lambda: _types.SimpleNamespace(available=8 << 30, total=16 << 30)
    sys.modules['psutil'] = _psutil

from atlas_shared.execution import save_points as SP  # noqa: E402
from runs import chain_restart, iv1_chain  # noqa: E402


def _with_interval_catalog(fn):
    saved = dict(sys.modules)
    try:
        for pkg in ('atlas_tectonics', 'atlas_tectonics.integration', 'atlas_tectonics._private',
                    'atlas_tectonics._private.codecs'):
            sys.modules.setdefault(pkg, types.ModuleType(pkg))
        base = TECTONICS_SRC / 'atlas_tectonics'
        iv1_chain.load_module('atlas_tectonics.integration.resources', base / 'integration' / 'resources.py')
        iv1_chain.load_module('atlas_tectonics._private.codecs.compact_contracts',
                              base / '_private' / 'codecs' / 'compact_contracts.py')
        return fn(iv1_chain.load_module('atlas_tectonics._private.codecs.interval_catalog',
                                        base / '_private' / 'codecs' / 'interval_catalog.py'))
    finally:
        for name in list(sys.modules):
            if name.startswith('atlas_tectonics') and name not in saved:
                del sys.modules[name]


def _read_real_catalog(path: Path):
    return _with_interval_catalog(lambda ic: ic.read_catalog(path))


def _write_prefix_catalog(path: Path, count: int) -> None:
    def prefix(ic):
        catalog, _ = ic.read_catalog(path)
        return ic.Catalog(catalog.workflow_id, count, catalog.entries[:count], catalog.schema).to_bytes()
    path.write_bytes(_with_interval_catalog(prefix))


def _sha_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _sha_file(path: Path) -> str:
    return _sha_bytes(path.read_bytes())


def _write_lf(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.replace('\r\n', '\n').encode('utf-8'))
    return path


def _write_json(path: Path, value) -> dict:
    raw = (json.dumps(value, indent=1, sort_keys=True, allow_nan=False) + '\n').encode('utf-8')
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return {'path': str(path), 'sha256': _sha_bytes(raw)}


def _clear_readonly(path: Path) -> None:
    if path.exists():
        for root, dirs, files in os.walk(path):
            for name in (*dirs, *files):
                p = Path(root) / name
                try:
                    os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
                except OSError:
                    pass


def _make_standin_package(pkg_root: Path, *, version: str = '0.1.0', runtime_tag: str = 'rt-v1',
                          logic_tag: str = 'logic-v1', grid_sha: str = 'a' * 64) -> dict:
    """Create a fast stdlib-only stand-in atlas_tectonics package in pkg_root."""
    at = pkg_root / 'atlas_tectonics'
    (at / 'integration').mkdir(parents=True, exist_ok=True)
    (at / '_private' / 'codecs').mkdir(parents=True, exist_ok=True)
    (at / '_private' / 'integration').mkdir(parents=True, exist_ok=True)

    # Copy pure-stdlib real codecs & admission from the repo (zero duplicated catalog parsing).
    for rel in (
        'integration/resources.py',
        '_private/numba_cache.py',
        '_private/codecs/compact_contracts.py',
        '_private/codecs/interval_catalog.py',
        '_private/integration/interval_admission.py',
    ):
        shutil.copyfile(TECTONICS_SRC / 'atlas_tectonics' / rel, at / rel)

    # as the real package: the version of the pyproject.toml beside a checkout's src, when there is one
    _write_lf(at / '__init__.py', 'from pathlib import Path\nimport tomllib\n'
              '_manifest = Path(__file__).resolve().parents[2] / "pyproject.toml"\n'
              '__version__ = (tomllib.loads(_manifest.read_text(encoding="utf-8"))["project"]["version"]\n'
              f'               if _manifest.is_file() else {version!r})\n')
    _write_lf(at / 'integration' / '__init__.py', '')
    _write_lf(at / '_private' / '__init__.py', '')
    _write_lf(at / '_private' / 'codecs' / '__init__.py', '')
    _write_lf(at / '_private' / 'integration' / '__init__.py', '')

    _write_lf(at / 'integration' / 'reuse.py', f"""import hashlib, json

RUNTIME_TAG = {runtime_tag!r}

def _canonical(v):
    return json.dumps(v, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')

class ExecutionContext:
    def __init__(self, backend='reference'):
        from atlas_tectonics import __version__
        self.backend = backend
        self._runtime = {{'versions': {{'tag': RUNTIME_TAG}}, 'binaries': {{}}}}
        self._identity = hashlib.sha256(_canonical({{
            'schema': 'atlas.kernel-execution.v7',
            'backend': backend,
            'runtime': self._runtime,
            'version': __version__,
        }})).hexdigest()

    @property
    def identity(self):
        return self._identity

    @property
    def provenance(self):
        return {{'execution_identity': self._identity}}

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False
""")

    _write_lf(at / '_private' / 'integration' / 'run_prepared_restart.py',
              "COMPACT_STORE_LIMITS = {'max_store_bytes': 1 << 20, 'max_staging_bytes': 1 << 20}\n")

    pool_path = _write_lf(at / '_private' / 'pool.py', 'POOL = True\n')
    _write_lf(at / '_private' / 'integration' / 'fresh_interval_driver.py',
              f"LOGIC_TAG = {logic_tag!r}\nclass P:\n    def configure(self, workers=None):\n        pass\n"
              f"PARALLEL = P()\nPARALLEL.configure(workers=heat_workers)\n")
    _write_lf(at / '_private' / 'grid_pin.py', f"GRID_SHA = '{grid_sha}'\nGRAPH_ID = '{'b' * 64}'\n")
    _write_lf(at / '_private' / 'codecs' / 'content_cache.py', """from dataclasses import dataclass

@dataclass
class _Scope:
    run_budget: object
    def close(self):
        pass

def create_retained_scope(budget, process_epoch=None):
    return _Scope(run_budget=budget)
""")

    _write_lf(at / '_private' / 'integration' / 'reopen_fresh_restart.py', """import hashlib, json, os, stat
from pathlib import Path
from atlas_shared.execution.save_points import durable_replace, flush_file
from atlas_tectonics._private.codecs import interval_catalog as IC

class _Monitor:
    @staticmethod
    def machine_memory():
        return 64 << 20

MONITOR = _Monitor()
ADOPTED_SCHEMA = 'atlas.fresh-interval-adopted.v1'
ADOPTED_STATUS = 'ADOPTED_AFTER_INDEPENDENT_READER'

def park_retained_interval(store_directory, aside, interval, *, pins, parent_adopted_pin,
                           scope, assert_exclusive, save_disposition):
    directory = IC.safe_path(store_directory)
    archive = IC.safe_path(aside)
    assert_exclusive()
    live = IC.safe_path(directory / 'interval-catalog.json')
    saved_catalog = IC.safe_path(archive / 'interval-catalog.json')
    adopted_path = directory / f'adopted-interval-{interval:04d}.json'
    verdict_path = directory / f'reader-verdict-interval-{interval:04d}.json'
    runner_path = directory / f'runner-record-interval-{interval:04d}.json'
    sealed_path = directory / f'sealed-awaiting-reader-interval-{interval:04d}.json'
    adopted = json.loads((adopted_path if adopted_path.exists() else archive / adopted_path.name).read_bytes())
    entry = adopted['entry']
    segment = directory / entry['filename']
    with IC.publication_lock(live):
        raw, previous = IC._read_catalog_image(saved_catalog if saved_catalog.exists() else live)
        catalog = IC.Catalog.from_bytes(raw)
        prefix = None
        prefix_raw = None
        if interval:
            prefix_raw = IC.Catalog(catalog.workflow_id, interval, catalog.entries[:-1], catalog.schema).to_bytes()
            prefix = IC.digest(prefix_raw)
        save_disposition({
            'interval': interval, 'before': previous, 'after': prefix,
            'archive': str(archive), 'records': dict(pins), 'parent_adopted_sha256': parent_adopted_pin,
            'interval_sha256': entry['file_sha256'], 'filename': entry['filename'],
        })
        if not saved_catalog.exists():
            tmp = saved_catalog.with_suffix('.tmp')
            with tmp.open('wb') as s:
                s.write(raw)
                flush_file(s)
            durable_replace(tmp, saved_catalog)
        if prefix_raw is None:
            if live.exists():
                live.unlink()
        else:
            IC._publish_checked_image(live, prefix_raw)
        for p in (verdict_path, runner_path, sealed_path, adopted_path, segment):
            if p.exists():
                durable_replace(p, archive / p.name)
    return prefix

def restore_retained_interval(store_directory, disposition, *, scope, assert_exclusive,
                              save_disposition, check_adoption=None):
    raise RuntimeError('restore_retained_interval unused in rollback-to-rerun tests')
""")

    _write_lf(pkg_root / 'atlas_runtime.py', """import importlib, json
from pathlib import Path

def _load_engine(name, profile_path, profile_pin):
    return importlib.import_module('atlas_tectonics._private.integration.' + name)
""")

    _write_lf(at / 'entry_producer.py', f"""import argparse, hashlib, json, os, sqlite3, sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parents[1]
SHARED_SRC = Path({str(SHARED_SRC)!r})
for p in (str(PKG_ROOT), str(SHARED_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from atlas_shared.execution import save_points as SP
from atlas_tectonics.integration.reuse import ExecutionContext
from atlas_tectonics._private.codecs import interval_catalog as IC
from atlas_tectonics._private.codecs.compact_contracts import (
    BINDING_INDEX_SCHEMA, SEGMENT_REF_SCHEMA, BindingIndexRef, LogicalIdentity, SegmentRef, SnapshotLocator,
)

QUERY_LOG = dict(magic=b'ATEQR01\\n', commit_magic=b'ATEQCMT\\n', max_binding=32768, max_payload=1 << 20)
IF_LOG = dict(magic=b'ATEIF01\\n', commit_magic=b'ATEICMT\\n', max_binding=32768, max_payload=1 << 20)

def _sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()

def _canonical(val):
    return json.dumps(val, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')

def _write_json(path, val):
    raw = _canonical(val)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return _sha_bytes(raw)

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('subcommand', nargs='?')
    p.add_argument('--profile', required=True)
    p.add_argument('--save-root')
    p.add_argument('--profile-sha256', required=True)
    p.add_argument('--mode', required=True, choices=('root', 'interval'))
    p.add_argument('--interval', type=int)
    p.add_argument('--launch', action='store_true')
    p.add_argument('--booking-bytes', type=int)
    p.add_argument('--booking-basis')
    p.add_argument('--seed-receipt-sha256')
    p.add_argument('--seed-store-sha256')
    p.add_argument('--parent-adopted-sha256')
    p.add_argument('--reuse-previous-run')
    p.add_argument('--reuse-previous-run-sha256')
    p.add_argument('--resume-measurements')
    p.add_argument('--prior-execution-identity', action='append', default=[])
    p.add_argument('--prior-legacy-family', action='append', default=[])
    p.add_argument('--diagnostic-captures', action='store_true')
    args, _ = p.parse_known_args()
    if not args.launch:
        print(json.dumps({{'status': 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION'}}), flush=True)
        return 0
    profile = json.loads(Path(args.profile).read_bytes())
    if args.save_root:      # #126, as atlas_runtime: the profile where the save now is, the workspace this checkout
        from atlas_shared.execution import save_points as places
        profile = places.relocate_profile(profile, places.save_root(profile), args.save_root, str(PKG_ROOT))
    n = 0 if args.mode == 'root' else (args.interval or 1)
    attempt = Path(profile['output_directory'])
    store = Path(profile['store_directory'])
    queries = Path(profile['workspace']) / profile['completed_query_directory']
    run_dir = attempt / ('run-' + args.mode + ('' if n <= 1 else f'-{{n:04d}}'))
    run_dir.mkdir(parents=True)                            # as the engine: a step's folder must be new
    store.mkdir(parents=True, exist_ok=True)
    queries.mkdir(parents=True, exist_ok=True)

    with ExecutionContext('scipy') as ctx:
        exec_id = ctx.identity
        rt_compat = SP.runtime_compat_digest(ctx._runtime, {{'seed': 0}})

    fail_step = os.environ.get('TEST_CHAIN_FAIL_STEP')
    step_mode = 'root' if n == 0 else ('interval' if n == 1 else f'interval{{n}}')
    if fail_step == f'{{n*4+1}}-{{step_mode}}-producer':
        _write_json(run_dir / 'run.json', {{
            'schema': 'atlas.fresh-interval-result.v1',
            'mode': args.mode, 'interval': n, 'status': 'STARTED',
            'errors': [], 'profile_sha256': args.profile_sha256,
        }})
        return 2

    parent_seal = None
    expected_cat = None
    parent_runner_sha = None
    parent_adopted_sha = None
    refs = []
    if n >= 1:
        cat_path = store / 'interval-catalog.json'
        cat, cat_sha = IC.read_catalog(cat_path)
        wf_id = cat.workflow_id
        parent_seal = cat.entries[n - 1].logical_seal
        expected_cat = cat_sha
        refs = [[i, cat.entries[i].logical_seal] for i in range(n)]
        parent_runner_sha = _sha_bytes((store / f'runner-record-interval-{{n-1:04d}}.json').read_bytes())
        parent_adopted_sha = _sha_bytes((store / f'adopted-interval-{{n-1:04d}}.json').read_bytes())
        if n >= 2 and args.parent_adopted_sha256 != parent_adopted_sha:
            raise SystemExit(
                f'parent_adopted_sha256 mismatch for interval {{n}}: '
                f'got {{args.parent_adopted_sha256}}, expected {{parent_adopted_sha}}'
            )
    else:
        wf_id = _sha_bytes(b'test-workflow')

    seg_name = f'interval-{{n:04d}}.sqlite'
    seg_path = store / seg_name
    seg_raw = f'segment-interval-{{n}}-{{exec_id}}'.encode('utf-8')
    seg_path.write_bytes(seg_raw)
    seg_sha = _sha_bytes(seg_raw)
    lseal = _sha_bytes(f'logical-seal-{{n}}-{{seg_sha}}'.encode('utf-8'))
    loc = SnapshotLocator(wf_id, n, _sha_bytes(f'root-key-{{n}}'.encode('utf-8')))
    head = SegmentRef(
        SEGMENT_REF_SCHEMA, loc,
        LogicalIdentity('test.state.v1', _sha_bytes(b'id'), 16), 16,
        BindingIndexRef(BINDING_INDEX_SCHEMA, loc, _sha_bytes(b'bind'), 0),
        _sha_bytes(b'merkle'),
    ).to_wire()

    runner_doc = {{
        'schema': 'atlas.fresh-interval-runner-record.v1',
        'interval': n,
        'workflow_id': wf_id,
        'head': head,
        'producer_identity': args.profile_sha256,
        'runtime_identity': exec_id,
    }}
    if n >= 2:
        runner_doc['parent_runner_record_sha256'] = parent_runner_sha
        runner_doc['parent_adopted_sha256'] = parent_adopted_sha
    runner_sha = _write_json(store / f'runner-record-interval-{{n:04d}}.json', runner_doc)

    entry_wire = {{
        'interval': n, 'filename': seg_name, 'file_sha256': seg_sha,
        'logical_seal': lseal,
        'parent_interval': (n - 1 if n > 0 else None),
        'parent_seal': parent_seal,
        'head': head,
        'producer_identity': args.profile_sha256,
        'runtime_identity': exec_id,
        'references': refs,
    }}
    sealed_doc = {{
        'schema': 'atlas.fresh-interval-sealed-awaiting-reader.v1',
        'interval': n, 'entry': entry_wire,
        'expected_catalog_digest': expected_cat,
        'runner_record_sha256': runner_sha,
    }}
    sealed_sha = _write_json(store / f'sealed-awaiting-reader-interval-{{n:04d}}.json', sealed_doc)

    receipt = {{
        'schema': 'atlas.fresh-interval-result.v1',
        'mode': args.mode,
        'interval': n,
        'status': 'SEALED_ROOT_AWAITING_READER' if args.mode == 'root' else 'SEALED_INTERVAL_AWAITING_READER',
        'errors': [],
        'final_reserved_bytes': 0,
        'production_acceptance': False,
        'profile_sha256': args.profile_sha256,
        'identities': {{'producer_identity': args.profile_sha256, 'runtime_identity': exec_id}},
        'runner_record': {{'path': str(store / f'runner-record-interval-{{n:04d}}.json'), 'sha256': runner_sha}},
        'sealed_awaiting_reader': {{'path': str(store / f'sealed-awaiting-reader-interval-{{n:04d}}.json'), 'sha256': sealed_sha}},
    }}

    if args.mode == 'root':
        db_path = run_dir / 'initial-measurements.sqlite'
        hits = misses = 0
        if args.resume_measurements:
            src_db = Path(args.resume_measurements) / 'initial-measurements.sqlite'
            if src_db.is_file():
                conn_src = sqlite3.connect(src_db)
                rows = conn_src.execute('SELECT key, execution_identity, val FROM measurements').fetchall()
                conn_src.close()
                conn = sqlite3.connect(db_path)
                conn.execute('CREATE TABLE IF NOT EXISTS measurements (key TEXT PRIMARY KEY, execution_identity TEXT, val TEXT)')
                for k, eid, v in rows:
                    conn.execute('INSERT OR REPLACE INTO measurements VALUES (?,?,?)', (k, eid, v))
                hit_row = conn.execute('SELECT val FROM measurements WHERE key=? AND execution_identity=?', ('cell-0', exec_id)).fetchone()
                if hit_row:
                    hits += 1
                else:
                    misses += 1
                    conn.execute('INSERT OR REPLACE INTO measurements VALUES (?,?,?)', ('cell-0', exec_id, 'v'))
                conn.commit()
                conn.close()
        if not db_path.exists():
            conn = sqlite3.connect(db_path)
            conn.execute('CREATE TABLE measurements (key TEXT PRIMARY KEY, execution_identity TEXT, val TEXT)')
            conn.execute('INSERT INTO measurements VALUES (?,?,?)', ('cell-0', exec_id, 'v'))
            conn.commit()
            conn.close()
            misses = 1
        db_sha = _sha_bytes(db_path.read_bytes())
        receipt['initial_measurement_store'] = {{
            'filename': 'initial-measurements.sqlite',
            'bytes': db_path.stat().st_size,
            'sha256': db_sha,
            'composition': {{
                'profile_sha256': args.profile_sha256,
                'execution_identity': exec_id,
                'advance_driver_sha256': '0' * 64,
                'interpreter_seed': {{'seed': 0}},
            }},
            'hits': hits,
            'misses': misses,
        }}
    else:
        q_hits = if_hits = heat_hits = 0
        q_log_path = queries / 'shared.queries.log'
        if_log_path = queries / 'shared.interfaces.log'
        with SP.DirectoryLock(queries):
            q_bind, q_key = SP.producer_save_key(schema='q.v1', contract='c.v1', runtime_sha256=rt_compat,
                                                 ledger_ancestry=[], request={{'cell': 0}})
            q_log = SP.FramedLog(q_log_path, **QUERY_LOG).open()
            try:
                if q_log.read(q_bind, bytes.fromhex(q_key)) is not None:
                    q_hits += 1
                else:
                    q_log.append(q_bind, _canonical({{'ans': 42, 'by': exec_id}}))
                    q_log.flush()
            finally:
                q_log.close()

            i_bind, i_key = SP.producer_save_key(schema='if.v1', contract='c.v1', runtime_sha256=rt_compat,
                                                 ledger_ancestry=[], request={{'edge': 0}})
            i_log = SP.FramedLog(if_log_path, **IF_LOG).open()
            try:
                if i_log.read(i_bind, bytes.fromhex(i_key)) is not None:
                    if_hits += 1
                else:
                    i_log.append(i_bind, _canonical({{'edge': 1, 'by': exec_id}}))
                    i_log.flush()
            finally:
                i_log.close()

        heat_dir = attempt.parent / 'completed-heat'
        heat_dir.mkdir(parents=True, exist_ok=True)
        faces_file = heat_dir / 'saved.faces'
        face_key_line = f'{{rt_compat}}:face-0\\n'
        if faces_file.exists() and face_key_line in faces_file.read_text(encoding='utf-8'):
            heat_hits += 1
        else:
            faces_file.write_text(face_key_line, encoding='utf-8')

        prod_j = run_dir / 'run.check3-producer.jsonl'
        samp_j = run_dir / 'run.check3-samples.jsonl'
        prod_j.write_bytes(b'{{"phase":"endpoint-store-publish"}}\\n')
        samp_j.write_bytes(b'{{"sample":0}}\\n')
        guard_path = run_dir / 'run.guard.json'
        nonce = 'a' * 32
        parent_id = {{'pid': os.getppid(), 'created_ticks': 100}}
        guard_doc = {{
            'schema': 'atlas.private.continuation-guard.r3',
            'nonce': nonce,
            'parent': parent_id,
            'sample_interval': 0.25,
            'guardian': {{'pid': os.getpid()}},
            'limits': {{'rss_bytes': 1 << 30, 'free_floor_bytes': 1 << 30}},
            'ownership': 'test',
            'check3_samples': {{
                'path': str(samp_j), 'sha256': _sha_bytes(samp_j.read_bytes()),
                'records': 1, 'complete': True, 'schema': 's.v1',
            }},
        }}
        _write_json(guard_path, guard_doc)
        receipt.update({{
            'heat_workers_strict': True,
            'observed_stages': ['heat-worker-fallback'],
            'reused_initial_cache': {{'status': 'FULL_REUSE', 'counts_agree_with_bytes': True}},
            'guard_limits': {{'rss_bytes': 1 << 30}},
            'supervisor': {{
                'receipt': str(guard_path), 'pid': os.getpid(),
                'limits': {{'rss_bytes': 1 << 30, 'free_floor_bytes': 1 << 30}},
                'ownership': 'test',
            }},
            'check3_producer': {{
                'path': str(prod_j), 'sha256': _sha_bytes(prod_j.read_bytes()),
                'records': 1, 'complete': True, 'schema': 'p.v1',
            }},
            'saved_hits': {{
                'queries': q_hits, 'interfaces': if_hits, 'heat_faces': heat_hits,
                'prior_ids': args.prior_execution_identity,
                'prior_families': sorted(args.prior_legacy_family),
            }},
            'heat_first_pass': {{
                'workers': 2,
                'worker_problems': 0,
                'worker_events': [],
                'fallbacks': [],
                'totals': {{'calls': 1, 'faces': 2, 'collected': 2, 'in_caller': 0, 'fallbacks': 0, 'restarts': 0}},
                'calls': [{{
                    'fallback': None, 'second_fallback': None, 'worker_traceback': None, 'restarted': False,
                    'strict': True, 'configured': 2, 'workers': 2, 'in_caller': 0, 'collected': 2,
                    'faces': 2, 'to_reconstruct': 2,
                    'processes': [
                        {{'faces': 1, 'exit_code': 0, 'candidate_heat_route': {{'route': 'compiled', 'assembly_observation': {{'status': 'NOT_BOUND'}}}}}},
                        {{'faces': 1, 'exit_code': 0, 'candidate_heat_route': {{'route': 'compiled', 'assembly_observation': {{'status': 'NOT_BOUND'}}}}}},
                    ],
                }}],
            }},
        }})
    _write_json(run_dir / 'run.json', receipt)
    return 0

if __name__ == '__main__':
    raise SystemExit(main())
""")

    _write_lf(at / 'entry_reader.py', f"""import argparse, hashlib, json, os, sys
from pathlib import Path

PKG_ROOT = Path(__file__).resolve().parents[1]
SHARED_SRC = Path({str(SHARED_SRC)!r})
for p in (str(PKG_ROOT), str(SHARED_SRC)):
    if p not in sys.path:
        sys.path.insert(0, p)

from atlas_shared.execution.save_points import durable_replace, flush_file
from atlas_tectonics.integration.reuse import ExecutionContext
from atlas_tectonics._private.codecs import interval_catalog as IC
from atlas_tectonics._private.codecs.compact_contracts import (
    BINDING_INDEX_SCHEMA, SEGMENT_REF_SCHEMA, BindingIndexRef, LogicalIdentity, SegmentRef, SnapshotLocator,
)

def _sha_bytes(raw):
    return hashlib.sha256(raw).hexdigest()

def _canonical(val):
    return json.dumps(val, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')

def _write_json(path, val):
    raw = _canonical(val)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(raw)
    return _sha_bytes(raw)

def main():
    p = argparse.ArgumentParser(allow_abbrev=False)
    p.add_argument('--profile', required=True)
    p.add_argument('--save-root')
    p.add_argument('--profile-sha256', required=True)
    p.add_argument('--mode', required=True, choices=('root', 'interval'))
    p.add_argument('--interval', type=int)
    p.add_argument('--launch', action='store_true')
    p.add_argument('--finalise', action='store_true')
    p.add_argument('--adopt', action='store_true')
    p.add_argument('--producer-receipt-sha256')
    p.add_argument('--reopen-receipt-sha256')
    p.add_argument('--guard-receipt-sha256')
    p.add_argument('--guard-control-sha256')
    p.add_argument('--verdict-sha256')
    p.add_argument('--booking-bytes', type=int)
    p.add_argument('--booking-basis')
    p.add_argument('--reuse-previous-run')
    p.add_argument('--reuse-previous-run-sha256')
    p.add_argument('--record-failed-prior', action='store_true')
    args, _ = p.parse_known_args()
    profile = json.loads(Path(args.profile).read_bytes())
    if args.save_root:      # #126, as atlas_runtime: the profile where the save now is, the workspace this checkout
        from atlas_shared.execution import save_points as places
        profile = places.relocate_profile(profile, places.save_root(profile), args.save_root, str(PKG_ROOT))
    n = 0 if args.mode == 'root' else (args.interval or 1)
    attempt = Path(profile['output_directory'])
    store = Path(profile['store_directory'])
    reader_dir = attempt / ('reader-' + args.mode + ('' if n <= 1 else f'-{{n:04d}}'))
    reader_dir.mkdir(parents=True, exist_ok=True)
    with ExecutionContext('scipy') as ctx:
        exec_id = ctx.identity

    fail_step = os.environ.get('TEST_CHAIN_FAIL_STEP')
    step_mode = 'root' if n == 0 else ('interval' if n == 1 else f'interval{{n}}')
    step_kind = 'reader' if args.launch else ('finalise' if args.finalise else 'adopt')
    step_offset = 2 if args.launch else (3 if args.finalise else 4)
    if fail_step == f'{{n*4+step_offset}}-{{step_mode}}-{{step_kind}}':
        return 2

    if args.launch:
        status = 'PASS_ROOT_REOPENED_PENDING_FINALISE' if args.mode == 'root' else 'PASS_INTERVAL_REOPENED_PENDING_FINALISE'
        _write_json(reader_dir / 'reopen.json', {{
            'schema': 'atlas.fresh-interval-reopen-result.v1',
            'status': status, 'errors': [], 'final_reserved_bytes': 0, 'production_acceptance': False,
            'identities': {{'producer_identity': args.profile_sha256, 'runtime_identity': exec_id}},
            'view_digest': _sha_bytes(f'view-{{n}}'.encode('utf-8')),
            'accepted_catalog_digest': _sha_bytes(b'cat'),
            'pid': os.getpid(), 'widths': {{}}, 'width_gate': {{'passed': True}},
        }})
        _write_json(reader_dir / 'reopen.guard.json', {{'status': 'STOPPED'}})
        _write_json(reader_dir / 'reopen.guard-control.json', {{'ok': True}})
        return 0

    if args.finalise:
        sealed = json.loads((store / f'sealed-awaiting-reader-interval-{{n:04d}}.json').read_bytes())
        runner_sha = _sha_bytes((store / f'runner-record-interval-{{n:04d}}.json').read_bytes())
        reopen = json.loads((reader_dir / 'reopen.json').read_bytes())
        verdict = {{
            'schema': 'atlas.fresh-interval-reader-verdict.v1',
            'status': 'PASS_ROOT_INDEPENDENT_REOPEN' if args.mode == 'root' else 'PASS_INTERVAL_INDEPENDENT_REOPEN',
            'interval': n, 'entry': sealed['entry'], 'runner_record_sha256': runner_sha,
            'view_digest': reopen['view_digest'], 'accepted_catalog_digest': reopen['accepted_catalog_digest'],
            'producer_receipt_sha256': args.producer_receipt_sha256,
            'reopen_receipt_sha256': args.reopen_receipt_sha256,
            'reader_pid': reopen['pid'], 'widths': reopen['widths'], 'width_gate': reopen['width_gate'],
        }}
        verdict_file = store / f'reader-verdict-interval-{{n:04d}}.json'
        verdict_raw = _canonical(verdict)
        if os.path.lexists(verdict_file) and verdict_file.read_bytes() == verdict_raw:
            verdict_sha = _sha_bytes(verdict_raw)
        else:
            with verdict_file.open('xb') as s:
                s.write(verdict_raw)
                flush_file(s)
            verdict_sha = _sha_bytes(verdict_raw)
        _write_json(reader_dir / 'reopen-final.json', {{
            'schema': 'atlas.fresh-interval-reopen-final.v1',
            'status': verdict['status'], 'mode': args.mode, 'errors': [],
            'verdict_sha256': verdict_sha, 'width_gate_passed': True,
        }})
        return 0

    if args.adopt:
        verdict = json.loads((store / f'reader-verdict-interval-{{n:04d}}.json').read_bytes())
        runner = json.loads((store / f'runner-record-interval-{{n:04d}}.json').read_bytes())
        sealed = json.loads((store / f'sealed-awaiting-reader-interval-{{n:04d}}.json').read_bytes())
        entry = sealed['entry']
        cat_path = store / 'interval-catalog.json'
        expected = sealed['expected_catalog_digest']
        promoted = False
        if cat_path.exists():
            cat, cat_sha = IC.read_catalog(cat_path)
            if cat.entries and cat.entries[-1].to_wire() == entry and cat_sha != expected:
                promoted = True
                catalog_digest = cat_sha
        if not promoted:
            if cat_path.exists():
                prev_cat, prev_sha = IC.read_catalog(cat_path)
                entries = (*prev_cat.entries, IC.CatalogEntry.from_wire(entry))
                new_cat = IC.Catalog(prev_cat.workflow_id, len(entries), entries, prev_cat.schema)
                catalog_digest = IC.publish_catalog(cat_path, new_cat, expected_digest=prev_sha)
            else:
                new_cat = IC.Catalog(runner['workflow_id'], 1, (IC.CatalogEntry.from_wire(entry),), IC.CATALOG_SCHEMA)
                catalog_digest = IC.publish_catalog(cat_path, new_cat, expected_digest=None)
        adopted_path = store / f'adopted-interval-{{n:04d}}.json'
        value = {{
            'schema': 'atlas.fresh-interval-adopted.v1',
            'status': 'ADOPTED_AFTER_INDEPENDENT_READER',
            'interval': n, 'entry': entry,
            'catalog_digest': catalog_digest, 'catalog_sha256': _sha_bytes(cat_path.read_bytes()),
            'verdict_sha256': args.verdict_sha256,
            'runner_record_sha256': verdict['runner_record_sha256'],
            'adopter_pid': os.getpid(),
        }}
        if adopted_path.exists():
            earlier = json.loads(adopted_path.read_bytes())
            if not (earlier.keys() == value.keys() and all(earlier[k] == value[k] for k in value if k != 'adopter_pid')):
                raise SystemExit('S-4: adoption record mismatch')
            pin = _sha_bytes(_canonical(earlier))
        else:
            raw = _canonical(value)
            with adopted_path.open('xb') as s:
                s.write(raw)
                flush_file(s)
            pin = _sha_bytes(raw)
        print(json.dumps({{'status': 'ADOPTED_AFTER_INDEPENDENT_READER', 'adopted': str(adopted_path), 'sha256': pin}}), flush=True)
        return 0
    return 1

if __name__ == '__main__':
    raise SystemExit(main())
""")

    return {
        'root': pkg_root,
        'pool': pool_path,
        'producer': at / 'entry_producer.py',
        'reader': at / 'entry_reader.py',
        'grid_pin': at / '_private' / 'grid_pin.py',
    }


def _build_home(tmp_root: Path, *, version='0.1.0', runtime_tag='rt-v1', intervals=1,
                diagnostic=True, capture=False, open_proofs=False, save: Path | None = None,
                native_root='tectonics/src') -> dict:
    """``save``: a save folder outside the workspace ``tmp_root`` that holds its own records (profile, issue record,
    pinned scripts) and its configuration beside the journal folder, as a staged restart leaves them: the layout a
    journal alone names. ``native_root``: the package folder inside the workspace (a checkout's, or an installed
    one that holds atlas_shared itself)."""
    pkg_dir = tmp_root.joinpath(*native_root.split('/'))
    checkout = native_root == 'tectonics/src'
    shared_dest = (tmp_root / 'shared' / 'src' if checkout else pkg_dir) / 'atlas_shared'
    shutil.copytree(SHARED_SRC / 'atlas_shared', shared_dest, ignore=shutil.ignore_patterns('__pycache__'))
    home = tmp_root / 'home' if save is None else save
    kept = tmp_root if save is None else save      # where the run's own records are
    home.mkdir(parents=True, exist_ok=True)
    grid_data = {'graph_id': 'b' * 64, 'partition_id': 'c' * 64}
    grid_ref = _write_json(kept / 'grid.json', grid_data)
    pkg = _make_standin_package(pkg_dir, version=version, runtime_tag=runtime_tag, grid_sha=grid_ref['sha256'])

    mat_path = _write_lf(kept / 'materialiser.py',
                         'from pathlib import Path\n'
                         'def delivery_inventory(root, *, members=None):\n'
                         '    if members is not None:\n'
                         '        return sorted(members)\n'
                         '    root = Path(root)\n'
                         '    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())\n')
    mat_sha = _sha_file(mat_path)
    _, _, _, members = iv1_chain.tree_digest(pkg_dir)
    deliv_sha = _sha_bytes(json.dumps(sorted(members), sort_keys=True, separators=(',', ':')).encode('utf-8'))

    check3_reader = _write_lf(kept / 'check3_reader.py', """def evaluate(*args, **kwargs):
    return {
        'schema': 'atlas.check3.sampled-result.r2', 'status': 'RECORDED', 'entries': 1,
        'sampled_only': True, 'continuous_peak_guarantee': False, 'scientific_acceptance': False,
        'measured': {
            'heat_peak_tree_rss_bytes': 1024, 'heat_samples': 2,
            'reread_peak_tree_rss_bytes': 2048, 'reread_samples': 2,
            'reread_bracket_ns': 100, 'sample_interval_ns': 50,
            'comparison_decidable': True, 'heat_peak_below_reread_peak': True,
        },
    }
""")
    check3_sha = _sha_file(check3_reader)

    interp_dir = tmp_root / 'interp'
    interp_dir.mkdir(parents=True, exist_ok=True)
    _write_lf(interp_dir / 'marker.txt', 'interp\n')

    profile = {
        'schema': 'atlas.fresh-interval-profile.v2',
        'workspace': str(tmp_root),
        'native_root': native_root,
        'output_directory': str(home / 'outputs'),
        'store_directory': str(home / 'store'),
        'completed_query_directory': 'home/queries' if save is None else str(home / 'queries'),
        'completed_query_limits': {'max_store_bytes': 1 << 20, 'max_entries': 1000},
        'qualification_status': (iv1_chain.DIAGNOSTIC if diagnostic else 'QUALIFIED_PROOF_CANDIDATE'),
    }
    profile_ref = _write_json(kept / 'profile.json', profile)

    red_sha = 'd' * 64
    issue = {
        'status': 'REVIEWED',
        'readers': ['reviewer'],
        'grid': {'sha256': grid_ref['sha256'], 'graph_id': 'b' * 64, 'partition_id': 'c' * 64,
                 'pinned_as': 'grid_pin.py:1 GRID_SHA'},
        'content': {
            'reduction': {'sha256': red_sha},
            'graph': {'id': 'b' * 64, 'digest': 'e' * 64, 'receipt_sha256': 'f' * 64,
                      'reference_id': 'b' * 64, 'reference_digest': 'e' * 64, 'reference_receipt_sha256': 'f' * 64},
            'partition': {'id': 'c' * 64, 'digest': '1' * 64, 'receipt_sha256': '2' * 64,
                          'reference_id': 'c' * 64, 'reference_digest': '1' * 64, 'reference_receipt_sha256': '2' * 64},
        },
        'pins': [{
            'file': 'atlas_tectonics/_private/grid_pin.py', 'line': 2, 'name': 'GRAPH_ID',
            'value': 'b' * 64, 'live_route': True,
            'issue': {'identity': '3' * 64, 'inputs': {'grid_sha256': grid_ref['sha256']}},
        }],
    }
    issue_ref = _write_json(kept / 'issue.json', issue)

    bookings = {
        stage: {'bytes': 1024, 'basis': 'test'}
        for stage in iv1_chain.booking_stages(intervals)
    }
    config = {
        'schema': iv1_chain.CONFIG_SCHEMA,
        'python': sys.executable,
        'interpreter': {'root': str(interp_dir)},
        'package': {'root': str(pkg_dir), 'top_level': ['atlas_tectonics'] + ([] if checkout else ['atlas_shared'])},
        'pth': None,
        'delivery': {'materialiser': {'path': str(mat_path), 'sha256': mat_sha},
                     'inventory_root': str(pkg_dir), 'sha256': deliv_sha},
        'entries': {
            'producer': {'path': str(pkg['producer']), 'sha256': _sha_file(pkg['producer'])},
            'reader': {'path': str(pkg['reader']), 'sha256': _sha_file(pkg['reader'])},
        },
        'routes': {
            'producer': {'entry': 'producer', 'words': ['fresh']},
            'reader': {'entry': 'reader', 'words': []},
        },
        'layout_check': None,
        'environment': {'ATLAS_HEAT_WORKERS_STRICT': '1'},
        'profile': profile_ref,
        'journal_directory': str(home / 'attempts' / 'initial' / 'journal'),
        'bookings': bookings,
        'heat_workers': 2,
        'heat_pool': {'member': 'atlas_tectonics/_private/pool.py', 'sha256': _sha_file(pkg['pool'])},
        'ram_wait_seconds': 2,
        'ram_poll_seconds': 0.05,
        'cores_sample_seconds': 0.01,
        'check3': {'reader': {'path': str(check3_reader), 'sha256': check3_sha},
                   'heat_phases': list(iv1_chain.CHECK3_PHASES), 'clock': iv1_chain.CHECK3_CLOCK},
        'resume_from': None,
        'issue_record': {**issue_ref, 'grid_path': grid_ref['path']},
        'continuation': False,
        'resume_release': None,
        'capture': capture,
        'record_failed_steps': False,
        **({'intervals': intervals} if intervals != 1 else {}),
        **({'open_proofs': True} if open_proofs else {}),
    }
    config_ref = _write_json(tmp_root / 'config.json' if save is None else
                             home / 'attempts' / 'initial' / 'CHAIN-CONFIG.json', config)
    return {
        'tmp': tmp_root, 'pkg': pkg_dir, 'home': home, 'profile': profile,
        'profile_ref': profile_ref, 'issue_ref': issue_ref, 'config': config,
        'config_ref': config_ref, 'check3_sha': check3_sha, 'interp_dir': interp_dir,
    }


_EXITED_DRIVER = None


def _dead_driver_identity() -> dict:
    global _EXITED_DRIVER
    if _EXITED_DRIVER is None:
        with subprocess.Popen([sys.executable, '-B', '-c', 'pass']) as proc:
            ident = iv1_chain.process_identity(proc.pid)
            proc.wait()
        _EXITED_DRIVER = ident
    return dict(_EXITED_DRIVER)


def _exec_probe_or_script(argv, *, env=None, stdout_stream=None, stderr_stream=None):
    """Execute -B -c PROBE or stand-in step script in-process while preserving sys state."""
    saved_argv = sys.argv[:]
    saved_path = sys.path[:]
    saved_env = os.environ.copy()
    saved_mods = {k: v for k, v in sys.modules.items() if k.startswith('atlas_tectonics')}
    for k in list(saved_mods):
        sys.modules.pop(k, None)
    out_buf = io.StringIO() if stdout_stream is None else None
    err_buf = io.StringIO() if stderr_stream is None else None
    rc = 0
    try:
        if env is not None:
            os.environ.clear()
            os.environ.update(env)
        with contextlib.redirect_stdout(out_buf or stdout_stream), contextlib.redirect_stderr(err_buf or stderr_stream):
            try:
                if len(argv) >= 3 and argv[1:3] == ['-B', '-c']:
                    code = argv[3]
                    sys.argv = ['-c', *argv[4:]]        # as python -c: a probe's words are its package roots
                    pkg_dir = env.get('_TEST_PKG_DIR') if env else None
                    if pkg_dir:
                        sys.path.insert(0, pkg_dir)
                    exec(compile(code, '<probe>', 'exec'), {'__name__': '__main__'})
                else:
                    script_idx = next(i for i, a in enumerate(argv[1:], 1) if not a.startswith('-') and not a.startswith('pycache_prefix='))
                    script_path = argv[script_idx]
                    sys.argv = [script_path, *argv[script_idx + 1:]]
                    runpy.run_path(script_path, run_name='__main__')
            except SystemExit as exc:
                if isinstance(exc.code, int):
                    rc = exc.code
                elif exc.code is None:
                    rc = 0
                else:
                    print(exc.code, file=sys.stderr)
                    rc = 1
    finally:
        sys.argv[:] = saved_argv
        sys.path[:] = saved_path
        os.environ.clear()
        os.environ.update(saved_env)
        for k in [m for m in sys.modules if m.startswith('atlas_tectonics')]:
            sys.modules.pop(k, None)
        sys.modules.update(saved_mods)
    return rc, (out_buf.getvalue() if out_buf is not None else ''), (err_buf.getvalue() if err_buf is not None else '')


class _FakePopen:
    def __init__(self, argv, *, env=None, cwd=None, stdout=None, stderr=None, text=False, **_kwargs):
        self.argv = list(argv)
        self.env = env
        self.pid = _dead_driver_identity()['pid']
        self._stdout = stdout
        self._stderr = stderr
        self._text = text
        self._rc = None
        self._out_text = ''
        self._err_text = ''

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def _run(self):
        if self._rc is not None:
            return
        if self._stdout in (None, subprocess.PIPE) or self._stderr in (None, subprocess.PIPE):
            self._rc, self._out_text, self._err_text = _exec_probe_or_script(self.argv, env=self.env)
        else:
            out_s = io.TextIOWrapper(self._stdout, encoding='utf-8', write_through=True)
            err_s = io.TextIOWrapper(self._stderr, encoding='utf-8', write_through=True)
            try:
                self._rc, _, _ = _exec_probe_or_script(self.argv, env=self.env, stdout_stream=out_s, stderr_stream=err_s)
            finally:
                out_s.detach()
                err_s.detach()

    def communicate(self, timeout=None):
        self._run()
        if self._text:
            return self._out_text, self._err_text
        return self._out_text.encode('utf-8'), self._err_text.encode('utf-8')

    def wait(self, timeout=None):
        self._run()
        return self._rc

    def poll(self):
        return self._rc

    def kill(self):
        pass


@contextlib.contextmanager
def _fast_chain_patches(env_data: dict, *, live_procs=None):
    interp_root = str(env_data['interp_dir'])
    FakeProbe = {
        'executable': sys.executable, 'prefix': interp_root, 'base_prefix': interp_root,
        'path': [str(env_data['pkg'])], 'hash_randomization': 0, 'dont_write_bytecode': 1,
        'enable_user_site': False, 'user_site': '', 'user_site_exists': False,
    }

    def fake_interp(config):
        return {'tree_sha256': iv1_chain.tree_digest(config['interpreter']['root'])[0],
                'files': 1, 'bytes': 7, 'pth_files': []}

    orig_run_child = iv1_chain.run_child
    orig_proc_id = iv1_chain.process_identity
    dead_pid = _dead_driver_identity()['pid']

    def routed_run_child(argv, *, timeout, capture_output=False, text=False, **kwargs):
        env = dict(kwargs.get('env') or os.environ)
        env['_TEST_PKG_DIR'] = str(env_data['pkg'])
        if Path(argv[0]).resolve() == Path(sys.executable).resolve():
            rc, out_s, err_s = _exec_probe_or_script(argv, env=env)
            return subprocess.CompletedProcess(
                argv, rc,
                out_s if text else out_s.encode('utf-8'),
                err_s if text else err_s.encode('utf-8'),
            )
        kwargs['env'] = env
        return orig_run_child(argv, timeout=timeout, capture_output=capture_output, text=text, **kwargs)

    def routed_popen(argv, **kwargs):
        env = dict(kwargs.get('env') or os.environ)
        env['_TEST_PKG_DIR'] = str(env_data['pkg'])
        kwargs['env'] = env
        return _FakePopen(argv, **kwargs)

    def routed_proc_id(pid):
        if pid in (os.getpid(), dead_pid):
            return _dead_driver_identity()
        return orig_proc_id(pid)

    patches = [
        mock.patch.object(iv1_chain, 'interpreter_checks', side_effect=fake_interp),
        mock.patch.object(iv1_chain, 'probe_check', return_value=FakeProbe),
        mock.patch.object(iv1_chain, 'run_child', side_effect=routed_run_child),
        mock.patch.object(iv1_chain.subprocess, 'Popen', side_effect=routed_popen),
        mock.patch.object(iv1_chain, 'process_identity', side_effect=routed_proc_id),
        mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env_data['check3_sha']),
    ]
    if live_procs is not None:
        patches.append(mock.patch.object(iv1_chain, 'live_processes', return_value=live_procs))
    with contextlib.ExitStack() as stack:
        for p in patches:
            stack.enter_context(p)
        saved_path = sys.path[:]
        saved_mods = {k: v for k, v in sys.modules.items() if k.startswith('atlas_tectonics')}
        for k in list(saved_mods):
            sys.modules.pop(k, None)
        sys.path.insert(0, str(env_data['pkg']))
        try:
            yield
        finally:
            sys.path[:] = saved_path
            for k in [m for m in sys.modules if m.startswith('atlas_tectonics')]:
                sys.modules.pop(k, None)
            sys.modules.update(saved_mods)


def _run_chain_inprocess(config_ref: dict, env_data: dict, *, env_override=None, live_procs=None) -> tuple[int, dict]:
    buf = io.StringIO()
    with _fast_chain_patches(env_data, live_procs=live_procs):
        old_env = os.environ.copy()
        try:
            if env_override:
                os.environ.update(env_override)
            with contextlib.redirect_stdout(buf):
                rc = iv1_chain.main(['--config', config_ref['path'], '--config-sha256', config_ref['sha256']])
        finally:
            os.environ.clear()
            os.environ.update(old_env)
    lines = [l for l in buf.getvalue().strip().splitlines() if l]
    last = lines[-1]
    if last.startswith('[NOT SCIENTIFICALLY PERMISSIBLE] '):
        last = last[len('[NOT SCIENTIFICALLY PERMISSIBLE] '):]
    return rc, json.loads(last)


def _refresh_delivery_and_config(env_data: dict, *, version=None, runtime_tag=None, logic_tag=None,
                                 extra_config=None) -> dict:
    """Recompute delivery digest & entry hashes after editing package source files."""
    pkg = env_data['pkg']
    if version is not None:
        _write_lf(pkg / 'atlas_tectonics' / '__init__.py', f'__version__ = {version!r}\n')
    if runtime_tag is not None:
        reuse_p = pkg / 'atlas_tectonics' / 'integration' / 'reuse.py'
        text = reuse_p.read_text(encoding='utf-8')
        old_line = next(l for l in text.splitlines() if l.startswith('RUNTIME_TAG = '))
        _write_lf(reuse_p, text.replace(old_line, f'RUNTIME_TAG = {runtime_tag!r}'))
    if logic_tag is not None:
        drv_p = pkg / 'atlas_tectonics' / '_private' / 'integration' / 'fresh_interval_driver.py'
        text = drv_p.read_text(encoding='utf-8')
        old_line = next(l for l in text.splitlines() if l.startswith('LOGIC_TAG = '))
        _write_lf(drv_p, text.replace(old_line, f'LOGIC_TAG = {logic_tag!r}'))
    _, _, _, members = iv1_chain.tree_digest(pkg)
    deliv_sha = _sha_bytes(json.dumps(sorted(members), sort_keys=True, separators=(',', ':')).encode('utf-8'))
    cfg = copy.deepcopy(env_data['config'])
    cfg['delivery']['sha256'] = deliv_sha
    cfg['entries']['producer']['sha256'] = _sha_file(pkg / 'atlas_tectonics' / 'entry_producer.py')
    cfg['entries']['reader']['sha256'] = _sha_file(pkg / 'atlas_tectonics' / 'entry_reader.py')
    cfg['heat_pool']['sha256'] = _sha_file(pkg / 'atlas_tectonics' / '_private' / 'pool.py')
    if extra_config:
        cfg.update(extra_config)
    return _write_json(env_data['tmp'] / 'config_updated.json', cfg)


def _stage_and_run_inprocess(env_data: dict, *, journal_path: Path, config_ref: dict, earlier_pkg: Path,
                             earliest_step: str, keeps=None, release_record=None, release_sha=None,
                             reader_files_only=False, live_procs=None) -> tuple[dict, int, dict]:
    with _fast_chain_patches(env_data, live_procs=live_procs):
        staged = chain_restart.stage_restart(
            source_journal=journal_path,
            config_template=config_ref['path'],
            config_template_sha256=config_ref['sha256'],
            package_root=env_data['pkg'],
            earlier_package_root=earlier_pkg,
            earliest_affected_step=earliest_step,
            keeps=keeps,
            release_record=release_record,
            release_sha256=release_sha,
            reader_files_only=reader_files_only,
            launch=False,
        )
    if not staged['ok']:
        return staged, 1, {}
    rc, out = _run_chain_inprocess(staged['config'], env_data, live_procs=live_procs)
    return staged, rc, out


class ChainRestartTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(lambda: (_clear_readonly(Path(self.temp.name)), self.temp.cleanup()))
        self.root = Path(self.temp.name)

    def _run_cli(self, *args: str, check3_sha: str | None = None, inprocess: bool = False) -> tuple[int, dict]:
        if inprocess:
            buf = io.StringIO()
            with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', check3_sha or iv1_chain.CHECK3_READER_SHA):
                with contextlib.redirect_stdout(buf):
                    code = chain_restart.main(list(args))
            return code, json.loads(buf.getvalue().strip().splitlines()[-1])
        if check3_sha is None:
            cmd = [sys.executable, '-B', '-I', str(CHAIN_RESTART), *args]
        else:
            shim = (
                'import sys; '
                f'sys.path[:0] = [{str(TOOLS_DIR)!r}, {str(SHARED_SRC)!r}]; '
                'from runs import iv1_chain, chain_restart; '
                f'iv1_chain.CHECK3_READER_SHA = {check3_sha!r}; '
                'raise SystemExit(chain_restart.main(sys.argv[1:]))'
            )
            cmd = [sys.executable, '-B', '-I', '-c', shim, *args]
        proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
        return proc.returncode, json.loads(proc.stdout.strip().splitlines()[-1])

    def test_checkpoints_list_only_what_changed(self):
        roots = {label: self.root/'cp'/label for label in ('attempt', 'store', 'queries')}
        folder = self.root/'cp'/'journal'
        folder.mkdir(parents=True)

        def put(name, text):
            path = self.root/'cp'/name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

        turns = (lambda: put('attempt/a.txt', 'one'),
                 lambda: roots['queries'].mkdir(),                                      # appears empty
                 lambda: (put('attempt/run/b.txt', 'two'), put('queries/q', 'x')),
                 lambda: (put('attempt/a.txt', 'longer'), (roots['attempt']/'run'/'b.txt').unlink()),
                 lambda: None,
                 lambda: (put('store/s', 'y'), shutil.rmtree(roots['queries'])),        # appears full, disappears
                 lambda: put('queries/r', 'z'))
        written, refs, lists = {}, [], []
        for turn, act in enumerate(turns):
            act()
            refs.append(iv1_chain.live_checkpoint(roots, folder/f'{turn}.checkpoint.json', since=written))
            lists.append({label: iv1_chain.tree_inventory(root, hashed=False)[2] if root.exists() else None
                          for label, root in roots.items()})
        self.assertEqual(json.loads(Path(refs[0]['path']).read_bytes()), lists[0])      # the first stays a full list
        self.assertEqual(json.loads(Path(refs[4]['path']).read_bytes()),
                         {'changed': {}, 'gone': {}, 'since': {'name': '3.checkpoint.json', 'sha256': refs[3]['sha256']}})
        for ref, full in zip(refs, lists, strict=True):
            self.assertEqual(iv1_chain.read_checkpoint(ref), full)
        moved = shutil.copytree(folder, self.root/'cp'/'moved')
        self.assertEqual(iv1_chain.read_checkpoint(dict(refs[6], path=str(moved/'6.checkpoint.json'))), lists[6])

        # As a mixed restart reads them: the last, the one before the first step undone, then each step undone.
        seen, reader = {}, iv1_chain.read_json
        with mock.patch.object(iv1_chain, 'read_json', side_effect=reader) as reads:
            for turn in (6, 2, 3, 4, 5, 6):
                self.assertEqual(iv1_chain.read_checkpoint(refs[turn], seen), lists[turn])
        self.assertEqual(reads.call_count, 7+3+4)

        with open(moved/'2.checkpoint.json', 'ab') as stream:
            stream.write(b' ')
        with self.assertRaisesRegex(iv1_chain.ChainStop, '2.checkpoint.json'):
            iv1_chain.read_checkpoint(dict(refs[6], path=str(moved/'6.checkpoint.json')))

        # A copied save's file can't send the reader to another folder or leave out a hash.
        def link(name, sha):
            raw = json.dumps({'since': {'name': name, 'sha256': sha}, 'changed': {}, 'gone': {}}).encode()
            (folder/'link').write_bytes(raw)
            return {'path': str(folder/'link'), 'sha256': hashlib.sha256(raw).hexdigest()}

        first = Path(refs[0]['path'])
        (folder.parent/'other.json').write_bytes(first.read_bytes())
        for name in ('../other.json', str(folder.parent/'other.json')):
            with self.assertRaises(FileNotFoundError):
                iv1_chain.read_checkpoint(link(name, refs[0]['sha256']))
        for ref in (link(first.name, None), dict(refs[0], sha256=None)):
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'differs from its pin'):
                iv1_chain.read_checkpoint(ref)

        # In a moved save the first file may be in an earlier journal's folder, but nothing is opened outside the save.
        save, away = self.root/'cp', shutil.copytree(folder, self.root/'away')
        earlier = shutil.copytree(folder, save/'attempts'/'one'/'journal')
        def at(where):
            return dict(refs[6], path=str(where/'6.checkpoint.json'))
        self.assertEqual(iv1_chain.read_checkpoint(at(earlier), save=save), lists[6])
        with mock.patch.object(iv1_chain, 'read_json', side_effect=reader) as reads:
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'not inside'):
                iv1_chain.read_checkpoint(at(away), save=save)
            self.assertEqual(reads.call_count, 0)
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(away), str(save/'linked'))
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'reparse point'):
                    iv1_chain.read_checkpoint(at(save/'linked'), save=save)
                self.assertEqual(reads.call_count, 0)
                (earlier/'5.checkpoint.json').unlink()              # a linked file beside the first
                _winapi.CreateJunction(str(away), str(earlier/'5.checkpoint.json'))
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'reparse point'):
                    iv1_chain.read_checkpoint(at(earlier), save=save)
                self.assertEqual(reads.call_count, 1)

        # Longer than Python lets a function call itself.
        name, sha = Path(refs[0]['path']).name, refs[0]['sha256']
        for turn in range(1100):
            raw = json.dumps({'since': {'name': name, 'sha256': sha}, 'changed': {'store': {'s': turn}}, 'gone': {}}).encode()
            name, sha = f'long-{turn}', hashlib.sha256(raw).hexdigest()
            (folder/name).write_bytes(raw)
        self.assertEqual(iv1_chain.read_checkpoint({'path': str(folder/name), 'sha256': sha}),
                         dict(lists[0], store={'s': 1099}))

    def test_chain_switch_names_and_capture_arguments(self):
        from atlas_shared.execution.run_settings import SUPPORTED_VARIABLES

        env = _build_home(self.root / 'switches')
        cfg = env['config']

        def load():
            ref = _write_json(self.root / 'switches.json', cfg)
            with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env['check3_sha']):
                return iv1_chain.load_config(ref['path'], ref['sha256'])

        roots = {'ATLAS_J3_CACHE_ROOT', 'ATLAS_WIDTH_SCAN_CACHE_ROOT',
                 'ATLAS_RECORD_CODEC_CACHE_ROOT', 'ATLAS_HEAT_SUPPORT_CACHE_ROOT'}
        cfg['environment'] = dict.fromkeys(roots.union(SUPPORTED_VARIABLES), '1')
        iv1_chain.check_switches(cfg)
        cfg['environment'].update(ATLAS_MI_NATVE='off', atlas_mi_native='off',
                                  ATLAS_RUN_SETTINGS_SHA256='0', NUMBA_NUM_THREADS='2')
        with self.assertRaises(iv1_chain.ChainStop) as error:
            iv1_chain.install_checks(load()[0], 'pre')
        for key in ('ATLAS_MI_NATVE', 'atlas_mi_native', 'ATLAS_RUN_SETTINGS_SHA256', 'NUMBA_NUM_THREADS'):
            self.assertIn(key, str(error.exception))
        cfg['environment'] = {iv1_chain.STRICT: '1'}
        cfg['diagnostic_captures'] = 1
        with self.assertRaisesRegex(iv1_chain.ChainStop, 'diagnostic_captures must be true or false'):
            load()
        for enabled in (None, False):
            if enabled is None:
                del cfg['diagnostic_captures']
            else:
                cfg['diagnostic_captures'] = enabled
            config, digest = load()
            chain = iv1_chain.Chain(config, digest, str(self.root / 'switches.json'))
            self.assertNotIn('--diagnostic-captures', chain.producer_argv('root', None))
            self.assertNotIn('--diagnostic-captures', chain.command('reader', 'root'))

        cfg['diagnostic_captures'] = True
        cfg['environment'].update(NUMBA_DISABLE_JIT='1', NUMBA_CACHE_DIR='selected')
        rc, out = _run_chain_inprocess(_write_json(self.root / 'capture.json', cfg), env,
                                       env_override={'NUMBA_CACHE_DIR': 'host', 'NUMBA_NUM_THREADS': '2'})
        self.assertEqual(rc, 0, out)
        journal = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual([s['step'] for s in journal['steps'] if '--diagnostic-captures' in s['argv']],
                         ['1-root-producer', '5-interval-producer'])
        self.assertEqual(journal['environment']['NUMBA_DISABLE_JIT'], '1')
        self.assertEqual(journal['environment']['NUMBA_CACHE_DIR'], 'selected')
        self.assertNotIn('NUMBA_NUM_THREADS', journal['environment'])

    def test_copied_driver_uses_legacy_target_switch_names(self):
        driver = shutil.copy(iv1_chain.__file__, self.root)
        target = self.root / 'native'
        shared = target / 'atlas_shared'
        (shared / 'execution').mkdir(parents=True)
        (shared / '__init__.py').touch()
        (shared / 'execution' / 'run_settings.py').write_text('_VARIABLES = ()\n', encoding='utf-8')
        probe = (
            'import runpy, sys; '
            'driver = runpy.run_path(sys.argv[1]); '
            'driver["check_switches"]({"package": {"root": sys.argv[2]}, '
            '"environment": {"ATLAS_LEGACY": "1", "NUMBA_CACHE_DIR": "cache"}})'
        )
        subprocess.run([sys.executable, '-B', '-I', '-c', probe, driver, target], check=True)

    def test_same_package_keeps_set_the_config_only_when_asked(self):
        # #91 Slice 2c: an asked-for discard is written as false; omitted keeps leave the template's own settings
        env = _build_home(self.root)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        template = dict(json.loads(Path(env['config_ref']['path']).read_bytes()), keep_query_leftovers=False,
                        takes_resumed_measurements=True)
        template_ref = _write_json(self.root / 'same_pkg_template.json', template)
        discard = {family: (False, None) for family in chain_restart.KEEPS_FAMILIES}
        both = {'queries': (False, None), 'enclosure': (False, None), 'heat_faces': (False, None)}
        for keeps, expected in ((discard, (False, False)), (None, (False, True)), ({}, (False, True)),
                                ({'measurements': (False, None)}, (False, False)), (both, (False, True)),
                                ({'queries': (True, 'q'), 'enclosure': (True, 'e')}, (True, True))):
            with _fast_chain_patches(env):
                staged = chain_restart.stage_restart(
                    source_journal=j_path, config_template=template_ref['path'], package_root=env['pkg'],
                    earliest_affected_step='5-interval-producer', keeps=keeps, launch=False)
            self.assertTrue(staged['ok'], staged)
            config = json.loads(Path(staged['config']['path']).read_bytes())
            self.assertEqual((config['keep_query_leftovers'], config['takes_resumed_measurements']), expected)
            shutil.rmtree(Path(staged['config']['path']).parent)
        # one config key covers the query leftovers and the completed heat here: naming them apart is refused
        for keeps in ({'heat_faces': (False, None)}, {'queries': (False, None), 'enclosure': (False, None)}):
            with _fast_chain_patches(env):
                staged = chain_restart.stage_restart(
                    source_journal=j_path, config_template=template_ref['path'], package_root=env['pkg'],
                    earliest_affected_step='5-interval-producer', keeps=keeps, launch=False)
            self.assertFalse(staged['ok'])
            self.assertIn('share', staged['reason'])

    def test_cli_boundary_and_refusals(self):
        env = _build_home(self.root)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        self.assertTrue(j_path.is_file())

        earlier_pkg = self.root / 'pkg_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2')

        # Missing --earliest-affected-step -> exit 1, nullable fields
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
        )
        self.assertEqual(code, 1)
        self.assertEqual(out['status'], 'REFUSED')
        self.assertFalse(out['ok'])
        self.assertIsNone(out['config'])
        self.assertIsNone(out['profile'])
        self.assertIsNone(out['issue_record'])
        self.assertIsNone(out['predicted_first_step'])
        self.assertIsNone(out['actual_rerun_from'])
        self.assertIsNone(out['rerun_from_mismatch'])
        self.assertIn('earliest_affected_step', out['reason'])

        # Target home != source home -> Slice 1 in-place only refusal (exit 1)
        other_home = self.root / 'other_home'
        other_home.mkdir()
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            '--target-home', str(other_home),
            inprocess=True,
        )
        self.assertEqual(code, 1)
        self.assertEqual(out['status'], 'REFUSED')
        self.assertIsNone(out['config'])
        self.assertIn('does not hold the selected save', out['reason'])        # #126: another home must hold this save

        # Missing keeps reason -> exit 1
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            '--keeps-json', json.dumps({'queries': [True, '   ']}),
            inprocess=True,
        )
        self.assertEqual(code, 1)
        self.assertIsNone(out['config'])

        # Non-diagnostic profile -> exit 1
        proof_prof = copy.deepcopy(env['profile'])
        proof_prof['qualification_status'] = 'PROOF'
        proof_ref = _write_json(self.root / 'proof_profile.json', proof_prof)
        j_proof = json.loads(j_path.read_bytes())
        j_proof['profile_sha256'] = proof_ref['sha256']
        j_proof_path = _write_json(self.root / 'proof_journal.json', j_proof)['path']
        proof_cfg = copy.deepcopy(json.loads(Path(new_cfg['path']).read_bytes()))
        proof_cfg['profile'] = proof_ref
        proof_cfg_ref = _write_json(self.root / 'proof_cfg.json', proof_cfg)
        code, out = self._run_cli(
            '--source-journal', j_proof_path,
            '--config-template', proof_cfg_ref['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            inprocess=True,
        )
        self.assertEqual(code, 1)
        self.assertEqual(out['status'], 'REFUSED')
        self.assertIsNone(out['config'])

        # Release record without sha -> exit 1
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            '--release-record', str(self.root / 'rel.json'),
            inprocess=True,
        )
        self.assertEqual(code, 1)
        self.assertIsNone(out['config'])

        # Valid CLI staging (--no-launch default) -> exit 0, STAGED with predicted_first_step
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            '--keeps-json', json.dumps({'queries': [True, 'geometry unchanged']}),
            check3_sha=env['check3_sha'],
        )
        self.assertEqual(code, 0)
        self.assertEqual(out['status'], 'STAGED')
        self.assertTrue(out['ok'])
        self.assertTrue(out['in_place'])
        self.assertEqual(out['predicted_first_step'], '5-interval-producer')
        self.assertIsNone(out['actual_rerun_from'])
        self.assertIsNone(out['rerun_from_mismatch'])
        self.assertEqual(out['earliest_affected_step'], '5-interval-producer')
        self.assertEqual(out['kept_saves'], ['queries', 'enclosure', 'heat_faces', 'measurements'])   # #91 Slice 2c: unnamed families are kept
        self.assertIsNone(out['chain_exit'])
        self.assertTrue(Path(out['config']['path']).is_file())
        self.assertTrue(Path(out['issue_record']['path']).is_file())
        self.assertFalse(Path(out['journal']).exists())

        # reader_files_only refusal on producer + launch=True contract (actual_rerun_from, rerun_from_mismatch, exit 0/75/1)
        with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env['check3_sha']):
            refused_rfo = chain_restart.stage_restart(
                source_journal=j_path,
                config_template=new_cfg['path'],
                package_root=env['pkg'],
                earlier_package_root=earlier_pkg,
                earliest_affected_step='5-interval-producer',
                reader_files_only=True,
            )
            self.assertFalse(refused_rfo['ok'])
            self.assertIn('reader_files_only', refused_rfo['reason'])

            def _mock_launch_journal(journal_json_obj, returncode, stdout_text):
                def fake_run(cmd, **_kw):
                    cfg_arg = cmd[cmd.index('--config') + 1]
                    j_target = Path(json.loads(Path(cfg_arg).read_bytes())['journal_directory']) / 'CHAIN-JOURNAL.json'
                    j_target.parent.mkdir(parents=True, exist_ok=True)
                    j_target.write_bytes(json.dumps(journal_json_obj).encode('utf-8'))
                    return subprocess.CompletedProcess(cmd, returncode, stdout=stdout_text, stderr='')
                return fake_run

            with mock.patch.object(chain_restart.subprocess, 'run',
                                   side_effect=_mock_launch_journal(
                                       {'status': 'PASS', 'resume': {'rerun_from': '5-interval-producer'}},
                                       0, '[NOT SCIENTIFICALLY PERMISSIBLE] {"status":"PASS"}\n')):
                launched_ok = chain_restart.stage_restart(
                    source_journal=j_path,
                    config_template=new_cfg['path'],
                    package_root=env['pkg'],
                    earlier_package_root=earlier_pkg,
                    earliest_affected_step='5-interval-producer',
                    launch=True,
                )
            self.assertTrue(launched_ok['ok'])
            self.assertEqual(launched_ok['status'], 'PASS')
            self.assertEqual(launched_ok['chain_exit'], 0)
            self.assertEqual(launched_ok['actual_rerun_from'], '5-interval-producer')
            self.assertIs(launched_ok['rerun_from_mismatch'], False)

            with mock.patch.object(chain_restart.subprocess, 'run',
                                   side_effect=_mock_launch_journal(
                                       {'status': 'PAUSED', 'resume': {'rerun_from': '6-interval-reader'}},
                                       iv1_chain.PAUSED_EXIT, '{"status":"PAUSED","stop":"paused"}\n')):
                code_p, out_p = self._run_cli(
                    '--source-journal', str(j_path),
                    '--config-template', new_cfg['path'],
                    '--package-root', str(env['pkg']),
                    '--earlier-package-root', str(earlier_pkg),
                    '--earliest-affected-step', '5-interval-producer',
                    '--launch',
                    check3_sha=env['check3_sha'],
                    inprocess=True,
                )
            self.assertEqual(code_p, iv1_chain.PAUSED_EXIT)
            self.assertEqual(out_p['status'], 'PAUSED')
            self.assertEqual(out_p['actual_rerun_from'], '6-interval-reader')
            self.assertIs(out_p['rerun_from_mismatch'], True)

            fake_stop = subprocess.CompletedProcess(
                ['py'], 1, stdout='{"status":"STOPPED","stop":"simulated stop"}\n', stderr='')
            with mock.patch.object(chain_restart.subprocess, 'run', return_value=fake_stop):
                launched_fail = chain_restart.stage_restart(
                    source_journal=j_path,
                    config_template=new_cfg['path'],
                    package_root=env['pkg'],
                    earlier_package_root=earlier_pkg,
                    earliest_affected_step='5-interval-producer',
                    launch=True,
                )
            self.assertFalse(launched_fail['ok'])
            self.assertEqual(launched_fail['status'], 'STOPPED')
            self.assertEqual(launched_fail['chain_exit'], 1)
            self.assertIsNone(launched_fail['actual_rerun_from'])
            self.assertIsNone(launched_fail['rerun_from_mismatch'])
            self.assertEqual(launched_fail['reason'], 'simulated stop')

        # HomeBusy refusal when driver_claim is held -> exit 1
        ia = iv1_chain.load_module(
            '_test_ia',
            TECTONICS_SRC / 'atlas_tectonics' / '_private' / 'integration' / 'interval_admission.py',
        )
        with ia.driver_claim(env['home'] / 'store'):
            code, out = self._run_cli(
                '--source-journal', str(j_path),
                '--config-template', new_cfg['path'],
                '--package-root', str(env['pkg']),
                '--earlier-package-root', str(earlier_pkg),
                '--earliest-affected-step', '5-interval-producer',
                inprocess=True,
            )
        self.assertEqual(code, 1)
        self.assertEqual(out['status'], 'REFUSED')
        self.assertIsNone(out['config'])

        # ---- An older save continued on an updated build, named by its journal alone (cross_version_upgrade) ----
        four = ['1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt']
        two = json.dumps({stage: {'bytes': 1024, 'basis': 'test'} for stage in iv1_chain.booking_stages(2)})

        def first_run(name, *, fail='5-interval-producer', before=None, **layout):
            made = _build_home(self.root / f'ws_{name}', save=self.root / 'saves' / name, **layout)
            if before is not None:
                before(made)
            _run_chain_inprocess(made['config_ref'], made, env_override={'TEST_CHAIN_FAIL_STEP': fail} if fail else None)
            return made, Path(made['config']['journal_directory']) / 'CHAIN-JOURNAL.json'

        def checkpoints_outside(journal, made):
            """A journal that names its checkpoints in a folder outside the save is not continued."""
            doc = json.loads(journal.read_bytes())
            for step in doc['steps']:
                if step.get('checkpoint'):
                    at = Path(step['checkpoint']['path'])
                    there = self.root / 'outside' / made['home'].name / at.parent.parent.name
                    if not there.exists():
                        shutil.copytree(at.parent, there)
                    step['checkpoint']['path'] = str(there / at.name)
            twin = journal.with_name('twin.json')
            twin.write_bytes(json.dumps(doc).encode('utf-8'))
            _, code, stopped = restart(twin, made)
            self.assertEqual(code, 1)
            self.assertRegex(stopped['stop'], 'not inside.*outside')
            return stopped

        this_reader = self.root / 'this_atlas' / 'check3_reader.py'      # this Atlas's own reader (the fixtures' stand-in)
        this_reader.parent.mkdir()
        shutil.copyfile(env['config']['check3']['reader']['path'], this_reader)

        def restart(journal, made, *more, fail=None, checkout=None, run=True, patches=(), prefix=None):
            """The save named by its journal alone, continued as data on this machine's Atlas (``checkout`` or the
            fixture's package: what this Python would import) and Python (its stand-in folder)."""
            printed = io.StringIO()
            with contextlib.ExitStack() as stack:
                found = mock.Mock(origin=str(Path(checkout or made['pkg']) / 'atlas_tectonics' / '__init__.py'))
                stack.enter_context(mock.patch.object(chain_restart.importlib.util, 'find_spec', return_value=found))
                stack.enter_context(mock.patch.object(chain_restart.sys, 'prefix', str(prefix or made['interp_dir'])))
                stack.enter_context(mock.patch.object(iv1_chain, 'CHECK3_READER', this_reader))
                for patch in patches:
                    stack.enter_context(patch)
                stack.enter_context(_fast_chain_patches(made, live_procs=[]))
                stack.enter_context(contextlib.redirect_stdout(printed))
                chain_restart.main(['--source-journal', str(journal), *more])
            staged = json.loads(printed.getvalue().strip().splitlines()[-1])
            if not staged['ok'] or not run:
                return staged, None, None
            code, _ = _run_chain_inprocess(staged['config'], made, live_procs=[],
                                           env_override={'TEST_CHAIN_FAIL_STEP': fail} if fail else None)
            return staged, code, json.loads(Path(staged['journal']).read_bytes())

        def manifest(workspace, version):
            _write_lf(workspace / 'tectonics' / 'pyproject.toml',
                      f'[project]\nname = "atlas-tectonics"\nversion = "{version}"\n')

        def leftovers(home, text):
            for path in (home / 'completed-heat' / 'face.bin', home / 'queries' / 'q_collide' / 'unit.bin'):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text, encoding='utf-8')

        def moved_to(made, journal, name):
            there = self.root / 'saves' / name
            shutil.move(str(made['home']), str(there))
            return dict(made, home=there), there / journal.relative_to(made['home'])

        # 1) The identity probe, run for real with no .pth: it imports the selected package (and a checkout's shared/src)
        with mock.patch.dict(os.environ, dict.fromkeys(iv1_chain.THREADS, '3')):
            pull, j_pull = first_run('pull')
        self.assertEqual(iv1_chain.selected_pythonpath_roots(pull['pkg']),
                         [str(pull['pkg'].resolve()), str((pull['tmp'] / 'shared' / 'src').resolve())])
        probed = iv1_chain.identity_check(pull['config'], iv1_chain.child_environment(pull['config']['environment']))
        self.assertEqual(probed['version'], '0.1.0')
        self.assertEqual(probed['execution_identity'],
                         json.loads(j_pull.read_bytes())['pre_checks']['execution_identity']['execution_identity'])

        # 2) The checkout updated in place (source, version and runtime): completed work stays, step 5 runs on the new build
        leftovers(pull['home'], 'old build')
        _refresh_delivery_and_config(pull, logic_tag='logic-v2', runtime_tag='rt-v2')
        manifest(pull['tmp'], '0.2.0')
        with mock.patch.dict(os.environ):       # this launch names no thread counts: the save keeps its own
            for name in iv1_chain.THREADS:
                os.environ.pop(name, None)
            staged, code, doc = restart(j_pull, pull)
        self.assertEqual((code, doc['status']), (0, 'PASS'), doc.get('stop'))
        self.assertEqual([doc['environment'].get(name) for name in iv1_chain.THREADS], ['3']*len(iv1_chain.THREADS))
        self.assertEqual((doc['resume']['reused'], doc['resume']['rerun_from']), (four, '5-interval-producer'))
        change = doc['resume']['package_change']
        self.assertEqual((change['mode'], change['upgrade']['changed'], change['upgrade']['admission_dependencies']),
                         ('cross_version_upgrade', ['package', 'version', 'runtime'], 'not_compared'))
        self.assertEqual([change[f'keeps_{family}'] for family in chain_restart.KEEPS_FAMILIES], [False] * 4)
        self.assertEqual((staged['kept_saves'], change['files']), ([], []))
        leftovers_manifest = json.loads(Path(doc['resume']['leftovers']['manifest']).read_bytes())
        self.assertEqual(leftovers_manifest['units']['completed-heat'], {'': {'face.bin': len('old build')}})
        self.assertFalse((pull['home'] / 'a1' / 'completed-heat').exists())
        self.assertTrue((pull['home'] / iv1_chain.BRAND_FILE).is_file())
        self.assertEqual(doc['not_scientifically_permissible']['upgrade'], change['upgrade'])
        # ... and with nothing changed since, a finished save has nothing to continue
        again, _, _ = restart(Path(staged['journal']), pull, run=False)
        self.assertIn('nothing is left to continue', again['reason'])

        # 3) Another checkout with an equal tree and a newer version; the first checkout is still on disk and is not used
        v1, v2 = self.root / 'ws_v1', self.root / 'ws_v2'
        bump = _build_home(v1, save=self.root / 'saves' / 'bump')
        manifest(v1, '0.1.0')
        _run_chain_inprocess(bump['config_ref'], bump, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        j1 = Path(bump['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        shutil.copytree(v1, v2)
        manifest(v2, '0.2.0')
        new = dict(bump, pkg=v2 / 'tectonics' / 'src', interp_dir=v2 / 'interp', tmp=v2)
        s2, code, d2 = restart(j1, new, fail='6-interval-reader')            # J2: stopped at the reader
        self.assertEqual((code, d2['resume']['reused'], d2['resume']['package_change']['upgrade']['changed']),
                         (1, four, ['version']))
        self.assertEqual(d2['pre_checks']['execution_identity']['version'], '0.2.0')
        ran = next(step for step in d2['steps'] if step['step'] == '5-interval-producer')
        self.assertTrue(iv1_chain.inside(ran['argv'][3], v2) and not iv1_chain.inside(ran['argv'][3], v1), ran['argv'])
        self.assertFalse(json.loads(Path(s2['config']['path']).read_bytes()).get('copied', False))
        # ... the save still in the same folder, continued on a third installation (its checkout and its Python both
        # other folders), and back on the first: step 5, which the second one ran, is reused under either
        v3 = self.root / 'ws_v3'
        shutil.copytree(v2, v3)
        manifest(v3, '0.3.0')
        for made, label in ((dict(bump, pkg=v3 / 'tectonics' / 'src', interp_dir=v3 / 'interp', tmp=v3), 'third'), (bump, 'first')):
            s3, code, d3 = restart(Path(s2['journal']), made, fail='6-interval-reader')
            self.assertEqual((code, d3['resume']['reused'], d3['resume']['rerun_from']),
                             (1, four + ['5-interval-producer'], '6-interval-reader'), (label, d3.get('stop')))
            self.assertEqual(d3['resume']['package_change']['upgrade']['changed'], ['version'], label)
            if label == 'third':                 # ... and on from there on the first again (three installations, one folder)
                # each installation the folder held is kept in order; a word under any of them is taken to the one here,
                # its Python too (an interpreter-only change), and no other word is touched
                here_keys = [k for k in d3['written_with'] if iv1_chain.same_path(k, bump['home'])]
                self.assertEqual(len(here_keys), 1)
                here_key = here_keys[0]
                held, here_names = d3['written_before'], d3['written_with'][here_key]
                self.assertEqual(len(held), 2)
                for names, expected_pkg in zip(held, (v1 / 'tectonics' / 'src', v2 / 'tectonics' / 'src'), strict=True):
                    self.assertTrue(iv1_chain.same_path(names['package'], expected_pkg))
                v1_names, v2_names = held
                move = (__import__('atlas_shared.execution.save_points', fromlist=['x']), here_key, here_key,
                        here_names['package'], {here_key: here_names, None: held})
                mapped = iv1_chain.moved(move, [
                    str(Path(v2_names['interpreter']) / 'python.exe'),
                    str(Path(v1_names['interpreter']) / 'python.exe'),
                    str(Path(v2_names['package']) / 'a.py'),
                    str(self.root / 'ws_v4' / 'a.py'),
                ])
                for actual, expected in zip(mapped[:3], (
                        Path(here_names['interpreter']) / 'python.exe',
                        Path(here_names['interpreter']) / 'python.exe',
                        v3 / 'tectonics' / 'src' / 'a.py'), strict=True):
                    self.assertTrue(iv1_chain.same_path(actual, expected), (actual, expected))
                self.assertEqual(mapped[3], str(self.root / 'ws_v4' / 'a.py'))
                s3b, code, d3b = restart(Path(s3['journal']), bump, fail='6-interval-reader')
                self.assertEqual((code, d3b['resume']['reused']), (1, four + ['5-interval-producer']), d3b.get('stop'))
                # negative twin: one word of step 1's journaled command changed: nothing is reused, nothing launched
                doc = json.loads(Path(s3['journal']).read_bytes())
                doc['steps'][0]['argv'][-1] += 'x'
                twin = Path(s3['journal']).with_name('twin.json')
                twin.write_bytes(json.dumps(doc).encode('utf-8'))
                _, code, d3c = restart(twin, bump, fail='6-interval-reader')
                self.assertEqual(d3c['resume']['reused'], [], d3c.get('stop'))
                self.assertIn('journaled as passed', d3c['stop'])
        s3, code, d3 = restart(Path(s2['journal']), new, fail='7-interval-finalise')   # J3: same build, unmoved
        self.assertEqual((code, s3['package_change'], d3['resume']['reused']), (1, False, four + ['5-interval-producer']))
        self.assertNotIn('package_change', json.loads(Path(s3['issue_record']['path']).read_bytes()))
        self.assertNotIn('package_change', d3['resume'])
        checkpoints_outside(Path(s3['journal']), new)                       # moved here
        shutil.rmtree(v1)                                                    # the first checkout gone altogether
        s4, code, d4 = restart(Path(s3['journal']), new)
        self.assertEqual((code, d4['status'], d4['resume']['rerun_from']), (0, 'PASS', '7-interval-finalise'), d4.get('stop'))
        self.assertEqual(d4['save_roots'], [str(bump['home'])])              # rebased for its checkout, never copied

        # 3a) A killed run (RUNNING journal) whose interpreter was updated in place. The layout tool the save names is
        # never run (it would write its --out file), nor its delivery materialiser: both are recorded as not checked
        tool = _write_lf(self.root / 'layout_tool.py', 'import json, sys\n'
                         'open(sys.argv[sys.argv.index("--out") + 1], "w").write(json.dumps(sys.argv[1:]))\n'
                         'print(json.dumps({"status": "PASS"}))\n')

        def with_layout(*args):
            def change(made):
                made['config'] = dict(made['config'], layout_check={
                    'python': sys.executable, 'script': {'path': str(tool), 'sha256': _sha_file(tool)}, 'args': list(args)})
                made['config_ref'] = _write_json(Path(made['config_ref']['path']), made['config'])
            return change

        def killed(journal):
            doc = json.loads(journal.read_bytes())
            doc.pop('stop', None)
            journal.write_bytes(json.dumps(dict(doc, status='RUNNING')).encode('utf-8'))

        live, j_live = first_run('live', before=with_layout('--pi1-tree-sha256', '0' * 64))
        killed(j_live)
        self.assertNotIn('save_roots', checkpoints_outside(j_live, live))    # neither moved nor rebased
        _write_lf(live['interp_dir'] / 'new_library.txt', 'newer\n')
        staged, code, doc = restart(j_live, live)
        self.assertEqual((code, doc['resume']['reused'], doc['resume']['package_change']['upgrade']['changed']),
                         (0, four, ['interpreter']), doc.get('stop'))
        self.assertEqual(doc['resume']['release']['newest_file_utc']['interpreter'], 'replaced_under_cross_version_upgrade')
        self.assertNotIn('save_roots', doc)
        self.assertEqual(list(Path(staged['journal']).parent.glob('layout-*.json')), [])
        config = json.loads(Path(staged['config']['path']).read_bytes())
        self.assertEqual((config['layout_check'], config['delivery'], config['data_only']), (None, None, True))
        self.assertFalse((live['home'] / 'attempts' / Path(staged['config']['path']).parent.name / 'carried-scripts').exists())
        brand = doc['not_scientifically_permissible']
        self.assertEqual((doc['data_only'], brand['delivery'], brand['layout_check'], doc['pre_checks']['package']['delivery_sha256']),
                         (True, 'not_checked', 'not_checked', None))
        pins = config['interpreter']
        self.assertEqual(pins['tree_sha256'], doc['pre_checks']['interpreter']['tree_sha256'])
        self.assertTrue(iv1_chain.is_sha(pins['listing_sha256']))
        # 3b) The interpreter folder gone: the Python running the restart takes its place (here a small stand-in)
        gone, j_gone = first_run('gone', before=with_layout('--pth-sha256', '0' * 64))
        shutil.rmtree(gone['interp_dir'])
        fresh = self.root / 'py_new'
        _write_lf(fresh / 'marker.txt', 'another interpreter\n')
        staged, code, doc = restart(j_gone, dict(gone, interp_dir=fresh))
        self.assertEqual(json.loads(Path(staged['config']['path']).read_bytes())['interpreter']['root'], str(fresh))
        self.assertEqual((code, doc['resume']['reused'], doc['resume']['package_change']['upgrade']['changed']),
                         (0, four, ['interpreter']), doc.get('stop'))
        # 3c) Its one .pth: kept when it names this package; refused when it names another or is not alone
        def pth_case(lines, extra=()):
            home = Path(tempfile.mkdtemp(dir=self.root))
            for name, content in (('atlas.pth', lines), *extra):
                _write_lf(home / name, content)
            config = {'python': sys.executable, 'interpreter': {'root': str(home)}, 'pth': None}
            with mock.patch.object(chain_restart.sys, 'prefix', str(home)):
                changed = chain_restart._refresh_interpreter(
                    config, {'pre_checks': {'interpreter': {'tree_sha256': '0' * 64}}}, pull['pkg'], {'write_pth': None})
            return changed, config
        changed, config = pth_case(f'{pull["pkg"]}\n')
        self.assertTrue(changed)
        self.assertEqual(config['pth'], {'path': str(Path(config['interpreter']['root']) / 'atlas.pth'),
                                         'sha256': _sha_file(Path(config['interpreter']['root']) / 'atlas.pth')})
        for lines, extra in ((f'{earlier_pkg}\n', ()), (f'{pull["pkg"]}\n', (('other.pth', 'x\n'),))):
            with self.assertRaises(chain_restart.RestartRefused):
                pth_case(lines, extra)

        # 4) A real pause, then the update: resumed (its pause record is its own start); a changed pause record is not
        paused = _build_home(self.root / 'ws_paused', save=self.root / 'saves' / 'paused')
        pause_point = iv1_chain.Chain.pause_point

        def request_pause(chain_self, name):
            if name == '5-interval-producer':
                _write_json(chain_self.journal_dir / iv1_chain.PAUSE_REQUEST, {
                    'schema': iv1_chain.PAUSE_SCHEMA, 'reason': 'before the update', 'utc': iv1_chain.utc()})
            return pause_point(chain_self, name)
        with mock.patch.object(iv1_chain.Chain, 'pause_point', request_pause):
            code, _ = _run_chain_inprocess(paused['config_ref'], paused)
        self.assertEqual(code, iv1_chain.PAUSED_EXIT)
        j_paused = Path(paused['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        _refresh_delivery_and_config(paused, logic_tag='logic-v2')
        kept = j_paused.read_bytes()
        doc = json.loads(kept)
        doc['pause']['package_tree_sha256'] = 'f' * 64
        j_paused.write_bytes(json.dumps(doc).encode('utf-8'))
        _, code, doc = restart(j_paused, paused)
        self.assertEqual(code, 1)
        self.assertIn('B-2', doc['stop'])
        j_paused.write_bytes(kept)
        _, code, doc = restart(j_paused, paused)
        self.assertEqual((code, doc['resume']['reused'], doc['resume']['pause']['equal']), (0, four, False), doc.get('stop'))
        # 4a) A spent step limit is not carried into the continued run
        def limited(made):
            made['config'] = dict(made['config'], stop_after='1-root-producer')
            made['config_ref'] = _write_json(Path(made['config_ref']['path']), made['config'])
        limit, j_limit = first_run('limit', fail=None, before=limited)
        self.assertEqual(json.loads(j_limit.read_bytes())['status'], 'STEP_LIMIT_REACHED')
        _refresh_delivery_and_config(limit, logic_tag='logic-v2')
        staged, code, doc = restart(j_limit, limit)
        self.assertEqual((code, doc['resume']['reused'], doc['status']), (0, ['1-root-producer'], 'PASS'), doc.get('stop'))
        self.assertNotIn('stop_after', json.loads(Path(staged['config']['path']).read_bytes()))
        # 4b) A moved save: continued on the updated build. A finished one is extended on a
        # checkout too
        gone_far, j_far = moved_to(*first_run('far'), 'far_moved')
        _refresh_delivery_and_config(gone_far, logic_tag='logic-v2')
        _, code, doc = restart(j_far, gone_far)
        self.assertEqual((code, doc['resume']['reused'], doc['resume']['package_change']['upgrade']['admission_dependencies']),
                         (0, four, 'not_compared'), doc.get('stop'))
        done, j_done = moved_to(*first_run('done', fail=None), 'done_moved')
        _, code, doc = restart(j_done, done, '--extend-to', '2', '--bookings-json', two)
        self.assertEqual((code, doc['resume']['rerun_from']), (0, '9-interval2-producer'), doc.get('stop'))
        # 4c) Extending a finished save across an update: the new intervals run on the new build, which the journal
        # records, with whether the resource admission modules could be compared
        flat, j_flat = first_run('flat', fail=None)
        _refresh_delivery_and_config(flat, logic_tag='logic-v2')
        _, code, doc = restart(j_flat, flat, '--extend-to', '2', '--bookings-json', two)
        change = doc['resume']['package_change']
        self.assertEqual((code, doc['status'], doc['resume']['rerun_from'], change['mode'], change['upgrade']['changed'],
                          change['upgrade']['admission_dependencies'], change['earliest_affected_step']),
                         (0, 'PASS', '9-interval2-producer', 'cross_version_upgrade', ['package'], 'not_compared',
                          '9-interval2-producer'), doc.get('stop'))
        self.assertEqual(doc['not_scientifically_permissible']['upgrade'], change['upgrade'])
        packed, j_packed = first_run('packed', fail=None, native_root='installed_site')
        _write_lf(packed['interp_dir'] / 'new_library.txt', 'newer\n')
        _, code, doc = restart(j_packed, packed, '--extend-to', '2', '--bookings-json', two)
        change = doc['resume']['package_change']
        self.assertEqual((code, change['upgrade']['changed'], change['upgrade']['admission_dependencies'],
                          change['keeps_measurements']), (0, ['interpreter'], 'matched', False), doc.get('stop'))
        # ... that update with an issue record that is not REVIEWED: refused before any packet is written; a
        # configuration beside the journal that is not the one
        # the journal was written with supplies nothing
        unrev, j_unrev = first_run('unrev', fail=None, native_root='installed_site')
        _write_lf(unrev['interp_dir'] / 'new_library.txt', 'newer\n')
        record = json.loads(Path(unrev['config']['issue_record']['path']).read_bytes())
        draft = _write_json(self.root / 'unreviewed-record.json', dict(record, status='DRAFT'))
        plain, j_plain = first_run('unchanged', fail=None)
        packets = sorted(path.name for path in (unrev['home'] / 'attempts').iterdir())
        refused, _, _ = restart(j_unrev, unrev, '--extend-to', '2', '--bookings-json', two, '--issue-record', draft['path'])
        self.assertIn('requires a REVIEWED issue record', refused['reason'])
        self.assertEqual(sorted(path.name for path in (unrev['home'] / 'attempts').iterdir()), packets)
        beside = j_plain.parent.parent / 'CHAIN-CONFIG.json'
        beside.write_bytes(beside.read_bytes() + b'\n')
        refused, _, _ = restart(j_plain, plain, run=False)
        self.assertIn('not the one the journal was written with', refused['reason'])
        beside.write_bytes(b'{"python": "a", "python": "b"}')       # ... and one with a key given twice is not read
        refused, _, _ = restart(j_plain, plain, run=False)
        self.assertIn('duplicate JSON member names', refused['reason'])
        # ... the same packaged tree and the same Python: extended with no package change; that tree changed: recorded
        same, j_same = first_run('same', fail=None, native_root='installed_site')
        staged, code, doc = restart(j_same, same, '--extend-to', '2', '--bookings-json', two)
        self.assertEqual((code, staged['package_change'], doc['resume']['rerun_from'], doc['data_only']),
                         (0, False, '9-interval2-producer', True), doc.get('stop'))
        self.assertEqual(doc['not_scientifically_permissible']['reason'], 'data-only-import')
        # (a data-only journal with its brand taken off is no ancestor, whatever its parent)
        bare = {key: value for key, value in doc.items() if key != 'not_scientifically_permissible'}
        with self.assertRaisesRegex(iv1_chain.ChainStop, 'unbranded lineage'):
            iv1_chain._journal_node(Path(staged['journal']), '0' * 64, bare)
        cross, j_cross = first_run('cross', fail=None, native_root='installed_site')
        _refresh_delivery_and_config(cross, logic_tag='logic-v2')
        _, code, doc = restart(j_cross, cross, '--extend-to', '2', '--bookings-json', two)
        self.assertEqual((code, doc['resume']['package_change']['upgrade']['changed']), (0, ['package']), doc.get('stop'))
        # 4d) A rollback across adopted intervals under an update, interrupted, then reopened on the same build: what
        # the new build's step left behind goes to a fresh folder and the first parking stays as it was
        mixed, j_mixed = first_run('mixed', fail='11-interval2-finalise', intervals=2)
        leftovers(mixed['home'], 'old build')
        sole_fail = mixed['home'] / 'outputs' / 'run-interval-0002' / 'joint-advance-failure-02.json.gz'
        sole_fail.write_bytes(b'sole-trailing-failure')
        _refresh_delivery_and_config(mixed, logic_tag='logic-v2')
        s2, code, d2 = restart(j_mixed, mixed, '--earliest-affected-step', '5-interval-producer', fail='5-interval-producer')
        self.assertEqual(code, 1)
        self.assertEqual((mixed['home'] / 'a1' / 'queries' / 'q_collide' / 'unit.bin').read_text(encoding='utf-8'), 'old build')
        self.assertEqual((mixed['home'] / 'a1' / 'completed-heat' / 'face.bin').read_text(encoding='utf-8'), 'old build')
        leftovers(mixed['home'], 'new build')
        s3, code, d3 = restart(Path(s2['journal']), mixed)
        self.assertEqual((code, d3['status']), (0, 'PASS'), d3.get('stop'))
        self.assertEqual(d3['resume']['mixed']['reopen_asides'], [str(mixed['home'] / 'a2')])
        self.assertIn('trailing_archived', d3['resume']['mixed'])
        self.assertIn('reopen_archived', d3['resume']['mixed'])
        for name in ('a1', 'a2'):
            self.assertFalse((mixed['home'] / name / 'completed-heat').exists())
            self.assertFalse((mixed['home'] / name / 'queries').exists())
        self.assertEqual(
            (mixed['home'] / 'a1' / 'trailing' / 'attempt' / 'run-interval-0002'
             / 'joint-advance-failure-02.json.gz').read_bytes(),
            b'sole-trailing-failure',
        )
        self.assertFalse((mixed['home'] / 'completed-heat' / 'face.bin').exists())   # (the rerun step wrote its own)
        # ... and a finished later interval reruns although it made the interface log longer, since every interval adds to
        # that one log: the log goes back to its size before the interval, also when the restart is reopened
        grown, j_grown = first_run('grown', fail=None, intervals=2)
        log = grown['home'] / 'queries' / 'shared.interfaces.log'
        first = log.read_bytes()
        log.write_bytes(first + b'old build')
        _refresh_delivery_and_config(grown, logic_tag='logic-v2')
        s4, code, _ = restart(j_grown, grown, '--earliest-affected-step', '9-interval2-producer', fail='9-interval2-producer')
        self.assertEqual((code, log.read_bytes()), (1, first))
        self.assertEqual((grown['home'] / 'a1' / 'queries' / 'shared.interfaces.log.tail').read_bytes(), b'old build')
        log.write_bytes(first + b'new build')
        _, code, d5 = restart(Path(s4['journal']), grown)
        self.assertEqual((code, d5['status'], log.read_bytes()), (0, 'PASS', first), d5.get('stop'))
        self.assertIn('shared.interfaces.log.tail', d5['resume']['mixed']['reopen_archived']['queries'])
        for name in ('a1', 'a2'):
            self.assertFalse((grown['home'] / name / 'queries').exists())
        # ... and a reopened restart keeps the saved query results of an interval it had already recalculated
        redone, j_redone = first_run('redone', fail=None, intervals=2)
        _refresh_delivery_and_config(redone, logic_tag='logic-v2')
        unit, checkpoint = redone['home'] / 'queries' / 'q_new' / 'unit.bin', iv1_chain.Chain.write_checkpoint

        def with_results(chain, entry):
            if entry['step'] in cut_off:
                raise iv1_chain.ChainStop(f'cut off after {cut_off.pop(0)}')
            if entry['step'] == '8-interval-adopt':
                unit.parent.mkdir(exist_ok=True)
                unit.write_bytes(b'new build')
            return checkpoint(chain, entry)
        with mock.patch.object(iv1_chain.Chain, 'write_checkpoint', with_results):
            # (it first stops twice between a step's own store file and its journal entry; that same step takes the file up again)
            cut_off = ['7-interval-finalise', '8-interval-adopt']
            at, more = j_redone, ('--earliest-affected-step', '5-interval-producer')
            for step in tuple(cut_off):
                cut, code, doc = restart(at, redone, *more)
                self.assertEqual((code, doc['stop']), (1, f'cut off after {step}'))
                at, more = Path(cut['journal']), ()
                self.assertEqual(doc['steps'].pop()['step'], step)
                at.write_bytes(json.dumps(doc).encode('utf-8'))
            s6, code, doc = restart(at, redone, fail='9-interval2-producer')
            self.assertEqual((doc['resume']['rerun_from'], doc['stop']), ('8-interval-adopt', '9-interval2-producer exited 2'))
        self.assertEqual((code, unit.read_bytes()), (1, b'new build'))
        s7, code, d7 = restart(Path(s6['journal']), redone)
        self.assertEqual((code, d7['status'], d7['resume']['rerun_from']), (0, 'PASS', '9-interval2-producer'), d7.get('stop'))
        self.assertTrue(unit.is_file())
        # ... and one more update can take over a restart that was interrupted, here also going an interval further back
        keep = ('--keeps-json', json.dumps(dict.fromkeys(('queries', 'enclosure'), [True, 'checked when read'])))
        _refresh_delivery_and_config(redone, version='0.3.0', logic_tag='logic-v3')
        s8, code, d8 = restart(Path(s7['journal']), redone, '--earliest-affected-step', '9-interval2-producer', *keep,
                               fail='9-interval2-producer')
        self.assertEqual(code, 1)
        Path(s8['journal']).write_bytes(json.dumps({**d8, 'status': 'INTERRUPTED'}).encode('utf-8'))
        _refresh_delivery_and_config(redone, logic_tag='logic-v4')
        _, code, d9 = restart(Path(s8['journal']), redone, '--earliest-affected-step', '5-interval-producer', *keep)
        self.assertEqual((code, d9['status'], d9['resume']['rerun_from']), (0, 'PASS', '5-interval-producer'), d9.get('stop'))
        # ... whose interval 1 names the profile of the run that made the root, two runs back, and every build whose saves were kept
        words = next(step for step in d9['steps'] if step['step'] == '5-interval-producer')['added_argv']
        self.assertEqual(words[words.index('--reuse-previous-run-sha256') + 1], json.loads(j_redone.read_bytes())['profile_sha256'])
        self.assertEqual([words[at + 1] for at, word in enumerate(words) if word == '--prior-execution-identity'],
                         [doc['pre_checks']['execution_identity']['execution_identity'] for doc in (d8, d7)])
        # 4e) A family is kept across an update only when asked, with its reason
        asked, j_asked = first_run('asked')
        _refresh_delivery_and_config(asked, logic_tag='logic-v2')
        leftovers(asked['home'], 'old build')
        staged, code, doc = restart(j_asked, asked, '--keeps-json', json.dumps({'heat_faces': [True, 'faces rechecked on read']}))
        self.assertEqual((code, staged['kept_saves'], doc['resume']['package_change']['keeps_heat_faces_reason']),
                         (0, ['heat_faces'], 'faces rechecked on read'), doc.get('stop'))
        self.assertTrue((asked['home'] / 'completed-heat' / 'face.bin').is_file())

        # 5) Boundaries. A save that carries its own package and Python (the installed layout: workspace = the save)
        # is data too: it continues on this machine's Atlas and Python, and its own are never used
        owner = '--trust-owner-runtime'
        carried_at = self.root / 'saves' / 'carried'
        carried = _build_home(carried_at, save=carried_at)
        _run_chain_inprocess(carried['config_ref'], carried, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        j_carried = Path(carried['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        elsewhere, outside = gone_far['pkg'], self.root / 'py_outside'
        _write_lf(outside / 'marker.txt', 'this machine\'s Python\n')
        for more, kwargs in (((), {}),                                              # run by the save's own Python
                             (('--package-root', str(carried['pkg'])), {'prefix': outside}),   # its own package named
                             ((), {'checkout': carried['pkg'], 'prefix': outside})):          # or found by this Python
            refused, _, _ = restart(j_carried, carried, *more, checkout=kwargs.pop('checkout', elsewhere), run=False, **kwargs)
            self.assertIn('inside the save', refused['reason'])
            self.assertIn(owner, refused['reason'])
        def completed(journal):
            """{path: sha256} of what the completed steps wrote, and of every file of the store as it now is."""
            steps = json.loads(journal.read_bytes())['steps']
            outputs = {path: _sha_file(Path(path)) for step in steps if step['step'] in four
                       for path in step.get('outputs', {})}
            return outputs, {str(path): _sha_file(path) for path in sorted((carried_at / 'store').rglob('*')) if path.is_file()}
        before = completed(j_carried)
        self.assertTrue(before[0] and before[1])
        for own in (carried['pkg'], carried['interp_dir']):           # the sender's runtime: not sent
            shutil.rmtree(own)
        there = dict(carried, pkg=elsewhere, interp_dir=outside, tmp=gone_far['tmp'])
        staged, code, doc = restart(j_carried, there, fail='6-interval-reader')      # stopped after its first step here
        self.assertEqual(code, 1)
        self.assertEqual(before[0], {path: _sha_file(Path(path)) for path in before[0]})
        self.assertEqual(before[1], {path: sha for path, sha in completed(j_carried)[1].items() if path in before[1]})
        self.assertFalse(carried['pkg'].exists() or carried['interp_dir'].exists())
        # ... moved again after that upgrade and continued on the same build: the upgraded run's step is reused
        again, j_again = moved_to(dict(there, home=carried_at), Path(staged['journal']), 'carried_again')
        s3, code, d3 = restart(j_again, again, fail='7-interval-finalise')
        self.assertEqual((code, s3['package_change'], d3['resume']['reused']), (1, False, four + ['5-interval-producer']),
                         d3.get('stop'))
        # ... and a journaled command with one word changed is not that step's command: nothing is reused past it
        doc_changed = json.loads(j_again.read_bytes())
        doc_changed['steps'][1]['argv'][-1] += 'x'
        j_again.write_bytes(json.dumps(doc_changed).encode('utf-8'))
        _, code, d4 = restart(j_again, again)
        self.assertEqual((code, d4['resume']['reused'], [s['step'] for s in d4['steps'] if 'reused_from' not in s]),
                         (1, ['1-root-producer'], []), d4.get('stop'))            # and nothing is launched
        carried_at = again['home']
        staged, code, doc = s3, 0, json.loads(Path(staged['journal'].replace(str(self.root / 'saves' / 'carried'), str(carried_at))).read_bytes())
        self.assertEqual((doc['resume']['reused'], doc['resume']['package_change']['upgrade']['changed']),
                         (four, ['package', 'interpreter']), doc.get('stop'))
        config = json.loads(Path(staged['config']['path']).read_bytes())
        self.assertEqual((config['package']['root'], config['interpreter']['root'], config['save_root']),
                         (str(elsewhere), str(outside), str(carried_at)))
        ran = next(step for step in doc['steps'] if step['step'] == '5-interval-producer')
        self.assertFalse(any(iv1_chain.inside(word, carried['pkg']) for word in ran['argv'] if Path(word).is_absolute()), ran['argv'])
        # its owner, where it was written, unchanged: its own runtime, as before (no brand, its pinned scripts kept)
        mine_at = self.root / 'saves' / 'mine'
        mine = _build_home(mine_at, save=mine_at)
        _run_chain_inprocess(mine['config_ref'], mine, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        j_mine = Path(mine['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        refused, _, _ = restart(j_mine, mine, owner, '--config-template', mine['config_ref']['path'], run=False)
        self.assertIn('only without --config-template', refused['reason'])
        staged, code, doc = restart(j_mine, mine, owner)
        self.assertEqual((code, staged['package_change'], doc['resume']['reused']), (0, False, four), doc.get('stop'))
        config = json.loads(Path(staged['config']['path']).read_bytes())
        self.assertTrue(config['delivery'] is not None and 'data_only' not in config and 'data_only' not in doc)
        self.assertNotIn((doc.get('not_scientifically_permissible') or {}).get('reason'),
                         ('data-only-import', 'resume-across-package-change'))
        self.assertTrue(iv1_chain.inside(config['package']['root'], mine_at))
        # ... its build changed since: refused, and continued without the option
        mine2_at = self.root / 'saves' / 'mine2'
        mine2 = _build_home(mine2_at, save=mine2_at)
        _run_chain_inprocess(mine2['config_ref'], mine2, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        j_mine2 = Path(mine2['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        _write_lf(mine2['interp_dir'] / 'new_library.txt', 'newer\n')
        refused, _, _ = restart(j_mine2, mine2, owner, run=False)
        self.assertIn(f'rerun without {owner}', refused['reason'])
        # ... and a moved save is not its owner's
        refused, _, _ = restart(j_far, gone_far, owner, run=False)
        self.assertIn(f'rerun without {owner}', refused['reason'])
        # B1b: a save inside the earlier workspace, the checkout now another folder
        nest_ws = self.root / 'ws_nested'
        nested = _build_home(nest_ws, save=nest_ws / 'saves' / 'nested')
        _run_chain_inprocess(nested['config_ref'], nested, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        refused, _, _ = restart(Path(nested['config']['journal_directory']) / 'CHAIN-JOURNAL.json', nested,
                                checkout=elsewhere, run=False)
        self.assertIn('B1b', refused['reason'])
        # A package folder that is this Python's shared site-packages: refused (a layout limit)
        with mock.patch.object(chain_restart.sysconfig, 'get_paths', return_value={'purelib': str(elsewhere)}):
            refused, _, _ = restart(j_far, gone_far, run=False)
        self.assertIn('site-packages', refused['reason'])
        # This Atlas's CHECK3 reader absent: refused; the save's own reader, equal to the pin, is no substitute
        missing = (mock.patch.object(iv1_chain, 'CHECK3_READER', self.root / 'no_reader.py'),)
        refused, _, _ = restart(j_far, gone_far, patches=missing, run=False)
        self.assertIn('CHECK3 reader', refused['reason'])
        # An installed package updated where it is: an update
        native, j_native = first_run('nat', native_root='native')
        _refresh_delivery_and_config(native, logic_tag='logic-v2')
        _, code, doc = restart(j_native, native)
        self.assertEqual((code, doc['resume']['reused'], doc['resume']['package_change']['upgrade']['changed']),
                         (0, four, ['package']), doc.get('stop'))
        # The issue record and its successor grid named where they are here; a grid that is not there is refused at
        # staging, one that is not the pinned grid by the chain's own check
        pins, j_pins = first_run('pins')
        record = pins['config']['issue_record']
        kept = self.root / 'recipient_pins'
        kept.mkdir()
        for name in ('path', 'grid_path'):
            shutil.move(record[name], kept / Path(record[name]).name)
        refused, _, _ = restart(j_pins, pins, '--issue-record', str(kept / Path(record['path']).name), run=False)
        self.assertIn('--successor-grid', refused['reason'])
        named = ('--issue-record', str(kept / Path(record['path']).name), '--successor-grid')
        wrong = _write_lf(self.root / 'other-grid.json', '{}\n')
        _, code, doc = restart(j_pins, pins, *named, str(wrong))
        self.assertEqual((code, [step for step in doc['steps'] if 'reused_from' not in step]), (1, []))    # nothing launched
        self.assertIn('differs from its pin', doc['stop'])
        staged, code, doc = restart(j_pins, pins, *named, str(kept / Path(record['grid_path']).name))
        self.assertEqual((code, doc['resume']['reused']), (0, four), doc.get('stop'))
        self.assertNotIn(str(Path(record['grid_path']).parent), Path(staged['config']['path']).read_text(encoding='utf-8'))
        # A profile that is not diagnostic is not continued as data
        proof, j_proof = first_run('proof', diagnostic=False)
        refused, _, _ = restart(j_proof, proof, run=False)
        self.assertIn('DIAGNOSTIC_UNCERTIFIED', refused['reason'])
        # An unchanged unfinished save: continued as data, with no package change; branded as a data-only import
        plain, j_plain = first_run('plain')
        staged, code, doc = restart(j_plain, plain)
        self.assertEqual((code, staged['package_change'], doc['resume']['reused'], doc['data_only']), (0, False, four, True))
        self.assertNotIn('package_change', doc['resume'])
        self.assertEqual(doc['not_scientifically_permissible']['reason'], 'data-only-import')

    def test_root_s1_source_edit_vs_version_bump(self):
        # 1) Source-only edit mid-Root (INTERRUPTED outside stop) with keeps_measurements=True -> S-1 SQLite hit
        env = _build_home(self.root / 's1_src')
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '1-root-producer'})
        self.assertEqual(rc, 1)
        run_root = env['home'] / 'outputs' / 'run-root'
        run_root.mkdir(parents=True, exist_ok=True)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_old = json.loads(j_path.read_bytes())
        j_old['status'] = 'INTERRUPTED'
        j_old['steps'][0].pop('exit', None)
        j_old['steps'][0].pop('end_utc', None)
        j_old['steps'][0].pop('outputs', None)
        j_old.pop('ended_utc', None)
        j_path.write_bytes((json.dumps(j_old, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        old_id = j_old['pre_checks']['execution_identity']['execution_identity']
        conn = sqlite3.connect(run_root / 'initial-measurements.sqlite')
        conn.execute('CREATE TABLE measurements (key TEXT PRIMARY KEY, execution_identity TEXT, val TEXT)')
        conn.execute('INSERT INTO measurements VALUES (?,?,?)', ('cell-0', old_id, 'v'))
        conn.commit()
        conn.close()
        (run_root / 'run.json').write_text('{not json', encoding='utf-8')    # #9642: an unreadable receipt still takes
        rel1 = _write_json(self.root / 'rel_s1_src.json', {
            'schema': 'atlas.chain-release.r1', 'journal_sha256': _sha_file(j_path),
            'ticket': 'T-S1', 'killed_utc': '2026-12-10T20:00:00Z', 'reason': 's1 outside stop',
        })

        earlier_pkg = self.root / 's1_src_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2',
                                               extra_config={'takes_resumed_measurements': True})
        staged, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='1-root-producer',
            keeps={'measurements': (True, 'root cell calculation unchanged')},
            release_record=rel1['path'], release_sha=rel1['sha256'],
            live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}],
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(out['status'], 'PASS')
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual(j_new['resume']['rerun_from'], '1-root-producer')
        self.assertTrue(j_new['resume']['measurements']['taken'])
        self.assertEqual(j_new['resume']['partial_unit_ineligible'], 'unreadable producer or guard receipt')
        root_receipt = json.loads((env['home'] / 'outputs' / 'run-root' / 'run.json').read_bytes())
        self.assertEqual(root_receipt['initial_measurement_store']['hits'], 1)
        self.assertEqual(root_receipt['initial_measurement_store']['misses'], 0)
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())
        # Step checkpoint write_cost recorded in journal/checkpoint metadata, NOT inside file on disk
        step1_cp = j_new['steps'][0]['checkpoint']
        self.assertIn('write_cost', step1_cp)
        self.assertEqual(step1_cp['write_cost']['written_bytes'], Path(step1_cp['path']).stat().st_size)
        self.assertGreaterEqual(step1_cp['write_cost']['write_seconds'], 0.0)
        self.assertNotIn('write_cost', json.loads(Path(step1_cp['path']).read_bytes()))
        self.assertEqual(j_new['checkpoint_write_cost']['written_bytes'],
                         sum(s['checkpoint']['write_cost']['written_bytes'] for s in j_new['steps']))

        # 2) Version bump mid-Root with keeps_measurements=True -> safely misses without error
        env2 = _build_home(self.root / 's1_ver')
        rc, _ = _run_chain_inprocess(env2['config_ref'], env2, env_override={'TEST_CHAIN_FAIL_STEP': '1-root-producer'})
        self.assertEqual(rc, 1)
        j2_path = Path(env2['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j2_old = json.loads(j2_path.read_bytes())
        j2_old['status'] = 'INTERRUPTED'
        j2_old['steps'][0].pop('exit', None)
        j2_old['steps'][0].pop('end_utc', None)
        j2_old['steps'][0].pop('outputs', None)
        j2_old.pop('ended_utc', None)
        j2_path.write_bytes((json.dumps(j2_old, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        old_id2 = j2_old['pre_checks']['execution_identity']['execution_identity']
        run_root2 = env2['home'] / 'outputs' / 'run-root'
        run_root2.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(run_root2 / 'initial-measurements.sqlite')
        conn.execute('CREATE TABLE measurements (key TEXT PRIMARY KEY, execution_identity TEXT, val TEXT)')
        conn.execute('INSERT INTO measurements VALUES (?,?,?)', ('cell-0', old_id2, 'v'))
        conn.commit()
        conn.close()
        rel2 = _write_json(self.root / 'rel_s1_ver.json', {
            'schema': 'atlas.chain-release.r1', 'journal_sha256': _sha_file(j2_path),
            'ticket': 'T-S1-v', 'killed_utc': '2026-12-10T20:00:00Z', 'reason': 's1 outside stop',
        })
        earlier_pkg2 = self.root / 's1_ver_old'
        shutil.copytree(env2['pkg'], earlier_pkg2)
        new_cfg2 = _refresh_delivery_and_config(env2, version='0.2.0',
                                                extra_config={'takes_resumed_measurements': True})
        _, rc, out = _stage_and_run_inprocess(
            env2, journal_path=j2_path, config_ref=new_cfg2, earlier_pkg=earlier_pkg2,
            earliest_step='1-root-producer',
            keeps={'measurements': (True, 'safe miss check on version bump')},
            release_record=rel2['path'], release_sha=rel2['sha256'],
            live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}],
        )
        self.assertEqual(rc, 0, out)
        j2_new = json.loads(Path(out['journal']).read_bytes())
        self.assertTrue(j2_new['resume']['measurements']['taken'])
        root_receipt2 = json.loads((env2['home'] / 'outputs' / 'run-root' / 'run.json').read_bytes())
        self.assertEqual(root_receipt2['initial_measurement_store']['hits'], 0)
        self.assertEqual(root_receipt2['initial_measurement_store']['misses'], 1)

    def test_heat_kept_queries_dropped_still_asks_the_classifier(self):
        """#91 Slice 2c: with keeps_queries False but keeps_heat_faces True the stopped producer is still
        classified (its unreadable receipt is recorded); #9642: the earlier heat save stays in place all the same."""
        env = _build_home(self.root / 'heat_only')
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        heat_dir = env['home'] / 'completed-heat'
        heat_dir.mkdir(parents=True, exist_ok=True)
        (heat_dir / 'saved.faces').write_text('face-0\n', encoding='utf-8')
        receipt = env['home'] / 'outputs' / 'run-interval' / 'run.json'
        self.assertTrue(receipt.is_file())
        receipt.write_text('{not json', encoding='utf-8')
        earlier_pkg = self.root / 'heat_only_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, version='0.2.0', logic_tag='logic-v2',
                                               extra_config={'keep_query_leftovers': False})
        staged, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
            keeps={'queries': (False, None), 'enclosure': (False, None),
                   'heat_faces': (True, 'heat faces unchanged')},
        )
        self.assertEqual(rc, 0, (staged, out))
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual(j_new['resume']['partial_unit_ineligible'], 'unreadable producer or guard receipt')
        self.assertTrue((heat_dir / 'saved.faces').read_text(encoding='utf-8').endswith('face-0\n'))   # taken by the resume
        self.assertFalse((env['home'] / 'a1' / 'completed-heat').exists())

    def _same_package_stopped(self, name, *, step='5-interval-producer', earlier_extra=None):
        """The step failed with an unreadable receipt, a saved query and heat face left; restaged on the same package."""
        env = _build_home(self.root / name)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': step})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        if earlier_extra:
            j_path.write_bytes((json.dumps(dict(json.loads(j_path.read_bytes()), **earlier_extra),
                                           indent=1, sort_keys=True) + '\n').encode('utf-8'))
        if step.endswith('-producer'):
            receipt = env['home'] / 'outputs' / ('run-interval' if 'interval' in step else 'run-root') / 'run.json'
            receipt.parent.mkdir(parents=True, exist_ok=True)
            receipt.write_text('{not json', encoding='utf-8')
        rt_compat = SP.runtime_compat_digest({'versions': {'tag': 'rt-v1'}, 'binaries': {}}, {'seed': 0})
        if step.endswith('-producer'):          # after a passed producer its queries tree is checked unchanged
            q_bind, _ = SP.producer_save_key(schema='q.v1', contract='c.v1', runtime_sha256=rt_compat,
                                             ledger_ancestry=[], request={'cell': 0})
            (env['home'] / 'queries').mkdir(parents=True, exist_ok=True)
            q_log = SP.FramedLog(env['home'] / 'queries' / 'shared.queries.log', magic=b'ATEQR01\n',
                                 commit_magic=b'ATEQCMT\n', max_binding=32768, max_payload=1 << 20).open()
            q_log.append(q_bind, b'{"ans":42}')
            q_log.flush()
            q_log.close()
        (env['home'] / 'completed-heat').mkdir(parents=True, exist_ok=True)
        (env['home'] / 'completed-heat' / 'saved.faces').write_text(f'{rt_compat}:face-0\n', encoding='utf-8')
        with _fast_chain_patches(env):
            staged = chain_restart.stage_restart(
                source_journal=j_path, config_template=env['config_ref']['path'], package_root=env['pkg'],
                earliest_affected_step=step, keeps=None, launch=False)
        self.assertTrue(staged['ok'], staged)
        rc, out = _run_chain_inprocess(staged['config'], env)
        self.assertEqual(rc, 0, out)
        return env, json.loads(Path(out['journal']).read_bytes())

    def _assert_terminal(self, directory, event, *records):
        last = json.loads((directory / 'run.log').read_bytes().splitlines()[-1])
        self.assertEqual(last['event'], event)
        for record in (*records, last['detail']):
            self.assertIs(record['production_acceptance'], False)
            self.assertIs(record['scientific_acceptance'], False)
            self.assertIs(record['experimental'], True)
        return last['detail']

    def test_run_log_on_unhandled_error(self):
        env = _build_home(self.root / 'exception')
        with mock.patch.object(iv1_chain.Chain, 'execute_admitted', side_effect=ValueError('fixture refusal')):
            rc, out = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual((rc, out['status']), (1, 'REFUSED'))
        detail = self._assert_terminal(Path(env['config']['journal_directory']), 'run_stopped')
        self.assertIn('fixture refusal', detail['reason'])

    def test_resume_after_producer_acceptance_stop(self):
        env = _build_home(self.root / 'acceptance')
        with mock.patch.object(iv1_chain, 'check_pool', side_effect=iv1_chain.ChainStop('pool refused')):
            rc, stopped = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual((rc, stopped['stop']), (1, 'pool refused'))
        source = Path(stopped['journal'])
        journal = json.loads(source.read_bytes())
        self.assertEqual((stopped['status'], journal['status']), ('STOPPED', 'STOPPED'))
        self._assert_terminal(source.parent, 'run_stopped', stopped, journal)
        last = journal['steps'][-1]
        self.assertTrue(iv1_chain.passed_in(last))
        self.assertNotIn('checkpoint', last)
        staged, rc, out = _stage_and_run_inprocess(
            env, journal_path=source, config_ref=env['config_ref'], earlier_pkg=None, earliest_step=None)
        self.assertEqual((rc, out.get('status')), (0, 'PASS'), (staged, out))
        resume = json.loads(Path(out['journal']).read_bytes())['resume']
        self.assertEqual(resume['rerun_from'], '5-interval-producer')
        aside = Path(resume['leftovers']['aside'])
        left_manifest = json.loads(Path(resume['leftovers']['manifest']).read_bytes())
        self.assertIn('run-interval/run.check3-producer.jsonl', left_manifest['units']['attempt']['run-interval'])
        self.assertIn('interval-0001.sqlite', left_manifest['units']['store'])
        self.assertTrue((aside / 'attempt/run-interval/run.guard.json').is_file())
        self.assertFalse((aside / 'attempt/run-interval/run.check3-producer.jsonl').exists())
        self.assertFalse((aside / 'store/interval-0001.sqlite').exists())
        hits = json.loads((env['home'] / 'outputs/run-interval/run.json').read_bytes())['saved_hits']
        self.assertEqual((hits['queries'], hits['heat_faces']), (1, 1))

    def test_full_core_request_survives_reader_restart(self):
        env = _build_home(self.root / 'full')
        config = _write_json(self.root / 'full.json', dict(env['config'], full_core=True))
        code, stopped = _run_chain_inprocess(config, env, env_override={'TEST_CHAIN_FAIL_STEP': '6-interval-reader'})
        self.assertEqual(code, 1)
        staged, code, result = _stage_and_run_inprocess(
            env, journal_path=Path(stopped['journal']), config_ref=config, earlier_pkg=None, earliest_step=None)
        self.assertEqual(code, 0, (staged, result))
        steps = json.loads(Path(result['journal']).read_bytes())['steps']
        for step in steps:
            requested = step['step'].endswith(('-reader', '-finalise'))
            self.assertEqual('--full-core' in step['argv'], requested, step['step'])

    def test_changed_command_cannot_displace_protected_producer_outputs(self):
        env = _build_home(self.root / 'protected')
        rc, stopped = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '6-interval-reader'})
        self.assertEqual(rc, 1)
        source = Path(stopped['journal'])
        journal = json.loads(source.read_bytes())
        producer = journal['steps'][4]
        self.assertIn('checkpoint', producer)
        producer['argv'].append('--changed')
        for status in ('STOPPED', 'INTERRUPTED'):
            if status == 'INTERRUPTED':
                # Same producer, now interrupted before its checkpoint and before the reader started.
                journal.update(status=status, steps=journal['steps'][:5], unfinished_step=producer['step'])
                del producer['checkpoint']
            _write_json(source, journal)
            staged, rc, out = _stage_and_run_inprocess(
                env, journal_path=source, config_ref=env['config_ref'], earlier_pkg=None, earliest_step=None,
                live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}])
            self.assertEqual(rc, 1)
            self.assertIn('is an output of a step journaled as passed', out.get('stop', ''), (staged, out))
            self.assertFalse((env['home'] / 'a1').exists())

    def test_unclean_stop_keeps_saves_and_brands(self):
        """#9642: on the same package an unreadable receipt is recorded, the saves are taken, and the run is branded."""
        env, j_new = self._same_package_stopped('unclean_keep')
        self.assertEqual(j_new['resume']['partial_unit_ineligible'], 'unreadable producer or guard receipt')
        self.assertGreater(j_new.get('kept_query_leftovers', 0), 0)
        self.assertFalse((env['home'] / 'a1' / 'queries').exists())
        self.assertFalse((env['home'] / 'a1' / 'completed-heat').exists())
        hits = json.loads((env['home'] / 'outputs' / 'run-interval' / 'run.json').read_bytes())['saved_hits']
        self.assertEqual((hits['queries'], hits['heat_faces']), (1, 1))
        self.assertIn('query leftovers', j_new['resume']['brand_rule']['taken'])
        self.assertIn('not_scientifically_permissible', j_new)
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())

    def test_kept_saves_brand_a_rerun_from_step_1(self):
        """F-13 gap: saves kept in place are taken by step 5 even when the rerun starts at step 1, so it is branded."""
        env, j_new = self._same_package_stopped('from_root', step='1-root-producer')
        self.assertEqual(j_new['resume']['rerun_from'], '1-root-producer')
        hits = json.loads((env['home'] / 'outputs' / 'run-interval' / 'run.json').read_bytes())['saved_hits']
        self.assertEqual((hits['queries'], hits['heat_faces']), (1, 1))
        self.assertIn('not_scientifically_permissible', j_new)
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())

    def test_heat_left_after_the_last_producer_is_not_taken(self):
        """With no interval producer still to run, a heat folder left in place is not recorded as taken."""
        env, j_new = self._same_package_stopped('after_last', step='7-interval-finalise')
        self.assertEqual(j_new['resume']['rerun_from'], '7-interval-finalise')
        self.assertTrue((env['home'] / 'completed-heat' / 'saved.faces').is_file())
        self.assertNotIn('completed-heat', j_new['resume']['brand_rule']['taken'])
        self.assertNotIn('query leftovers', j_new['resume']['brand_rule']['taken'])

    def test_heat_left_when_every_step_is_reused_is_not_taken(self):
        """A resume that reuses every step launches none, so its heat folder is not taken."""
        env = _build_home(self.root / 'all_reused')
        rc, _ = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc, 0)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_old = json.loads(j_path.read_bytes())
        j_old['status'] = 'FAILED'                  # stopped after its last step: a resume reuses all eight
        j_path.write_bytes((json.dumps(j_old, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        (env['home'] / 'completed-heat').mkdir(parents=True, exist_ok=True)
        (env['home'] / 'completed-heat' / 'saved.faces').write_text('face-0\n', encoding='utf-8')
        with _fast_chain_patches(env):
            staged = chain_restart.stage_restart(
                source_journal=j_path, config_template=env['config_ref']['path'], package_root=env['pkg'],
                earliest_affected_step='8-interval-adopt', keeps=None, launch=False)
        self.assertTrue(staged['ok'], staged)
        rc, out = _run_chain_inprocess(staged['config'], env)
        self.assertEqual(rc, 0, out)
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertIsNone(j_new['resume'].get('rerun_from'))
        self.assertNotIn('completed-heat', j_new['resume']['brand_rule']['taken'])

    def test_differing_resume_key_moves_saves_aside(self):
        """#9642 keeps saves across any stop, but not across a differing resume key: their keys bind no package,
        profile or environment. (With a passed step a differing key already stops for a person.)"""
        env, j_new = self._same_package_stopped('key_differs', step='1-root-producer',
                                                earlier_extra={'post_check_failure': 'bad'})
        self.assertEqual(j_new['resume']['rerun_from'], '1-root-producer')
        self.assertNotIn('kept_query_leftovers', j_new)
        left_manifest = json.loads(Path(j_new['resume']['leftovers']['manifest']).read_bytes())
        self.assertIn('shared.queries.log', left_manifest['units']['queries'][''])
        self.assertIn('saved.faces', left_manifest['units']['completed-heat'][''])
        self.assertFalse((env['home'] / 'a1' / 'queries').exists())
        self.assertFalse((env['home'] / 'a1' / 'completed-heat').exists())
        hits = json.loads((env['home'] / 'outputs' / 'run-interval' / 'run.json').read_bytes())['saved_hits']
        self.assertEqual((hits['queries'], hits['heat_faces']), (0, 0))

    def test_interval_mid_stage_reuse_keeps_true_vs_false_across_version_bump(self):
        env = _build_home(self.root / 'iv_keep')
        # First complete steps 1..4 cleanly, then start step 5 which writes real FramedLog + heat faces and fails
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_old = json.loads(j_path.read_bytes())
        # Verify unfinished_step recorded on failed step 5, then drop it to also prove old-journal tolerance
        self.assertEqual(j_old.get('unfinished_step'), '5-interval-producer')
        j_old.pop('unfinished_step')
        j_path.write_bytes((json.dumps(j_old, indent=1, sort_keys=True) + '\n').encode('utf-8'))

        # Pre-seed queries FramedLog + completed-heat/saved.faces from old build (same runtime_compat_digest!)
        queries_dir = env['home'] / 'queries'
        queries_dir.mkdir(parents=True, exist_ok=True)
        rt_compat = SP.runtime_compat_digest({'versions': {'tag': 'rt-v1'}, 'binaries': {}}, {'seed': 0})
        q_bind, _ = SP.producer_save_key(schema='q.v1', contract='c.v1', runtime_sha256=rt_compat,
                                         ledger_ancestry=[], request={'cell': 0})
        i_bind, _ = SP.producer_save_key(schema='if.v1', contract='c.v1', runtime_sha256=rt_compat,
                                         ledger_ancestry=[], request={'edge': 0})
        q_log = SP.FramedLog(queries_dir / 'shared.queries.log',
                             magic=b'ATEQR01\n', commit_magic=b'ATEQCMT\n',
                             max_binding=32768, max_payload=1 << 20).open()
        q_log.append(q_bind, b'{"ans":42}')
        q_log.flush()
        q_log.close()
        i_log = SP.FramedLog(queries_dir / 'shared.interfaces.log',
                             magic=b'ATEIF01\n', commit_magic=b'ATEICMT\n',
                             max_binding=32768, max_payload=1 << 20).open()
        i_log.append(i_bind, b'{"edge":1}')
        i_log.flush()
        i_log.close()
        heat_dir = env['home'] / 'completed-heat'
        heat_dir.mkdir(parents=True, exist_ok=True)
        (heat_dir / 'saved.faces').write_text(f'{rt_compat}:face-0\n', encoding='utf-8')

        # 1) Version bump with no keeps named (#91 Slice 2c: Resume keeps completed work by default): F2 passes on
        # 1-root-producer, hits > 0, no aside move
        earlier_pkg = self.root / 'iv_keep_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, version='0.2.0', logic_tag='logic-v2')
        staged, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer', keeps=None,
        )
        self.assertEqual(rc, 0, out)
        self.assertEqual(out['status'], 'PASS')
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertNotIn('unfinished_step', j_new)
        self.assertEqual(j_new['resume']['rerun_from'], '5-interval-producer')
        self.assertEqual(j_new['resume']['reused'],
                         ['1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt'])
        self.assertEqual(j_new['retained_checks']['identity'],
                         j_old['pre_checks']['execution_identity']['execution_identity'])
        self.assertGreater(j_new.get('kept_query_leftovers', 0), 0)
        self.assertFalse((env['home'] / 'a1' / 'queries').exists())
        self.assertFalse((env['home'] / 'a1' / 'completed-heat').exists())
        iv_receipt = json.loads((env['home'] / 'outputs' / 'run-interval' / 'run.json').read_bytes())
        self.assertEqual(iv_receipt['saved_hits']['queries'], 1)
        self.assertEqual(iv_receipt['saved_hits']['interfaces'], 1)
        self.assertEqual(iv_receipt['saved_hits']['heat_faces'], 1)
        self.assertEqual(iv_receipt['saved_hits']['prior_families'], ['enclosure', 'query'])
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())

        # 2) keeps_*=False -> moves queries and completed-heat into aN, zero hits
        env_no = _build_home(self.root / 'iv_drop')
        rc, _ = _run_chain_inprocess(env_no['config_ref'], env_no,
                                     env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_no_path = Path(env_no['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        q_no = env_no['home'] / 'queries'
        q_no.mkdir(parents=True, exist_ok=True)
        q_log2 = SP.FramedLog(q_no / 'shared.queries.log',
                              magic=b'ATEQR01\n', commit_magic=b'ATEQCMT\n',
                              max_binding=32768, max_payload=1 << 20).open()
        q_log2.append(q_bind, b'{"ans":42}')
        q_log2.flush()
        q_log2.close()
        (env_no['home'] / 'completed-heat').mkdir(parents=True, exist_ok=True)
        (env_no['home'] / 'completed-heat' / 'saved.faces').write_text(f'{rt_compat}:face-0\n', encoding='utf-8')
        earlier_no = self.root / 'iv_drop_old'
        shutil.copytree(env_no['pkg'], earlier_no)
        cfg_no = _refresh_delivery_and_config(env_no, version='0.2.0')
        _, rc, out = _stage_and_run_inprocess(
            env_no, journal_path=j_no_path, config_ref=cfg_no, earlier_pkg=earlier_no,
            earliest_step='5-interval-producer',
            keeps={'queries': (False, None), 'enclosure': (False, None), 'heat_faces': (False, None)},  # the explicit discard
        )
        self.assertEqual(rc, 0, out)
        j_no_new = json.loads(Path(out['journal']).read_bytes())
        left_no = json.loads(Path(j_no_new['resume']['leftovers']['manifest']).read_bytes())
        self.assertIn('shared.queries.log', left_no['units']['queries'])
        self.assertIn('saved.faces', left_no['units']['completed-heat'][''])
        self.assertFalse((env_no['home'] / 'a1' / 'queries').exists())
        self.assertFalse((env_no['home'] / 'a1' / 'completed-heat').exists())
        iv_receipt_no = json.loads((env_no['home'] / 'outputs' / 'run-interval' / 'run.json').read_bytes())
        self.assertEqual(iv_receipt_no['saved_hits']['queries'], 0)
        self.assertEqual(iv_receipt_no['saved_hits']['interfaces'], 0)
        self.assertEqual(iv_receipt_no['saved_hits']['heat_faces'], 0)

    def test_earlier_affected_step_rollback_iv2_and_unadopted(self):
        # 1) Adopted 0 & 1 (catalog [0, 1]), steps 9 & 10 PASSED, step 11 failed ->
        #    (c) unchanged package respects frontier without orphaned attempts;
        #    (b) MixedRestart rollback to 5-interval-producer parks IV1 & passed trailing 9-10 without torn_outputs!
        env = _build_home(self.root / 'rollback_iv2', intervals=2)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '11-interval2-finalise'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_before = json.loads(j_path.read_bytes())
        self.assertEqual([s['step'] for s in j_before['steps'] if iv1_chain.passed_in(s)][-2:],
                         ['9-interval2-producer', '10-interval2-reader'])

        # (c) Unchanged package with earliest_affected_step < frontier uses frontier & no protected_home_assignment
        attempts_before = {p.name for p in (env['home'] / 'attempts').iterdir()}
        with _fast_chain_patches(env):
            staged_unchanged = chain_restart.stage_restart(
                source_journal=j_path,
                config_template=env['config_ref']['path'],
                package_root=env['pkg'],
                earlier_package_root=env['pkg'],
                earliest_affected_step='6-interval-reader',
                launch=False,
            )
            refused_orphans = chain_restart.stage_restart(
                source_journal=j_path,
                config_template=env['config_ref']['path'],
                package_root=env['pkg'],
                earlier_package_root=env['pkg'],
                earliest_affected_step='5-interval-producer',
                issue_record_path=self.root / 'does_not_exist.json',
                launch=False,
            )
        self.assertFalse(refused_orphans['ok'])
        attempts_after_refusal = {p.name for p in (env['home'] / 'attempts').iterdir()}
        self.assertEqual(attempts_after_refusal - attempts_before, {Path(staged_unchanged['config']['path']).parent.name})
        self.assertTrue(staged_unchanged['ok'], staged_unchanged)
        self.assertFalse(staged_unchanged['package_change'])
        self.assertEqual(staged_unchanged['predicted_first_step'], '11-interval2-finalise')
        unchanged_issue = json.loads(Path(staged_unchanged['issue_record']['path']).read_bytes())
        self.assertNotIn('protected_home_assignment', unchanged_issue)

        # (a) Resume that unchanged IV2 journal from 11-interval2-finalise cleanly reuses steps 9 & 10 (accepted('interval2')!)
        env_iv2_res = _build_home(self.root / 'iv2_direct_resume', intervals=2)
        rc_pre, _ = _run_chain_inprocess(env_iv2_res['config_ref'], env_iv2_res,
                                         env_override={'TEST_CHAIN_FAIL_STEP': '11-interval2-finalise'})
        self.assertEqual(rc_pre, 1)
        j_iv2_res = Path(env_iv2_res['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        staged_iv2, rc_iv2, out_iv2 = _stage_and_run_inprocess(
            env_iv2_res, journal_path=j_iv2_res, config_ref=env_iv2_res['config_ref'],
            earlier_pkg=env_iv2_res['pkg'], earliest_step='11-interval2-finalise',
        )
        self.assertEqual(rc_iv2, 0, out_iv2)
        self.assertEqual(staged_iv2['predicted_first_step'], '11-interval2-finalise')
        j_iv2_done = json.loads(Path(out_iv2['journal']).read_bytes())
        self.assertEqual(j_iv2_done['resume']['rerun_from'], '11-interval2-finalise')
        self.assertIn('9-interval2-producer', j_iv2_done['resume']['reused'])
        self.assertIn('10-interval2-reader', j_iv2_done['resume']['reused'])

        # (b) Now patch env with source-only edit affecting 5-interval-producer while 9 & 10 passed in earlier journal
        earlier_pkg = self.root / 'rollback_iv2_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2')
        staged, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(staged['predicted_first_step'], '5-interval-producer')
        self.assertEqual(rc, 0, out)
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual(j_new['resume']['rerun_from'], '5-interval-producer')
        self.assertEqual(j_new['resume']['reused'],
                         ['1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt'])
        self.assertTrue(j_new['resume']['reason'].startswith('5-interval-producer:'))
        self.assertNotIn('torn_outputs', j_new['resume'])
        self.assertIn('mixed', j_new['resume'])
        self.assertTrue((env['home'] / 'a1' / 'protected-0001').is_dir())
        self.assertTrue((env['home'] / 'a1' / 'trailing' / 'attempt' / 'run-interval-0002').is_dir())
        self.assertTrue((env['home'] / 'a1' / 'trailing' / 'attempt' / 'reader-interval-0002').is_dir())
        # Mixed protected transition checkpoint also carries SP.WriteCost in journal without polluting file
        mixed_cp = j_new['resume']['mixed']['committed'][0]['checkpoint']
        self.assertIn('write_cost', mixed_cp)
        self.assertEqual(mixed_cp['write_cost']['written_bytes'], Path(mixed_cp['path']).stat().st_size)
        self.assertNotIn('write_cost', json.loads(Path(mixed_cp['path']).read_bytes()))
        # Parked-trailing checkpoint ALSO records SP.WriteCost cleanly
        parked_cp = Path(out['journal']).parent / 'parked-trailing.checkpoint.json'
        self.assertTrue(parked_cp.is_file())
        self.assertNotIn('write_cost', json.loads(parked_cp.read_bytes()))
        # Verify final catalog holds all 3 intervals cleanly
        cat, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat.entries), 3)

        # 2) Unadopted steps 5..7 passed, 8 failed, fix affects 5-interval-producer -> settles 5..7 cleanly to aside
        env_un = _build_home(self.root / 'rollback_unadopted')
        rc, _ = _run_chain_inprocess(env_un['config_ref'], env_un, env_override={'TEST_CHAIN_FAIL_STEP': '8-interval-adopt'})
        self.assertEqual(rc, 1)
        j_un_path = Path(env_un['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        earlier_un = self.root / 'rollback_unadopted_old'
        shutil.copytree(env_un['pkg'], earlier_un)
        cfg_un = _refresh_delivery_and_config(env_un, logic_tag='logic-v2')
        staged_un, rc, out = _stage_and_run_inprocess(
            env_un, journal_path=j_un_path, config_ref=cfg_un, earlier_pkg=earlier_un,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(staged_un['predicted_first_step'], '5-interval-producer')
        self.assertEqual(rc, 0, out)
        j_un_new = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual(j_un_new['resume']['rerun_from'], '5-interval-producer')
        self.assertTrue((env_un['home'] / 'a1' / 'store' / 'reader-verdict-interval-0001.json').is_file())

    def test_s3_s4_recovery_and_tamper_refusals(self):
        # 1) S-3 interrupted during 7-interval-finalise (verdict written, reopen-final.json partial)
        env3 = _build_home(self.root / 's3')
        rc, _ = _run_chain_inprocess(env3['config_ref'], env3)
        self.assertEqual(rc, 0)
        # Reconstruct interrupted S-3 state from clean PASS run (steps 1..6 passed, step 7 interrupted)
        j3_path = Path(env3['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j3 = json.loads(j3_path.read_bytes())
        j3['steps'] = j3['steps'][:6]
        j3['status'] = 'INTERRUPTED'
        j3['unfinished_step'] = '7-interval-finalise'
        j3.pop('ended_utc', None)
        j3['child_identities'] = []
        j3['driver_identity'] = {'pid': 99999999, 'created_ticks': 1}
        for s in j3['steps']:
            s['identity'] = {'pid': 99999999, 'created_ticks': 1}
        j3_path.write_bytes((json.dumps(j3, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        # Remove interval 1 adoption & catalog entry 1 so store is at pre-adopt S-3 state
        store3 = env3['home'] / 'store'
        (store3 / 'adopted-interval-0001.json').unlink()
        _write_prefix_catalog(store3 / 'interval-catalog.json', 1)
        # Keep verdict in place, keep partial reopen-final.json in attempt
        rel_ref = _write_json(self.root / 'release_s3.json', {
            'schema': 'atlas.chain-release.r1',
            'journal_sha256': _sha_file(j3_path),
            'ticket': 'T-S3', 'killed_utc': '2026-12-10T20:00:00Z', 'reason': 's3 test',
        })
        staged3, rc, out3 = _stage_and_run_inprocess(
            env3, journal_path=j3_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='7-interval-finalise',
            release_record=rel_ref['path'], release_sha=rel_ref['sha256'],
            live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}],
        )
        self.assertEqual(rc, 0, out3)
        j3_new = json.loads(Path(out3['journal']).read_bytes())
        self.assertEqual(j3_new['resume']['rerun_from'], '7-interval-finalise')
        self.assertEqual(j3_new['resume']['brand_rule']['kinds_not_proved'],
                         ['step-boundary', 'before-seal', 'saving-units unproved'])
        self.assertIn('not_scientifically_permissible', j3_new)
        self.assertIn('reader-verdict-interval-0001.json', j3_new['resume']['kept']['store'])
        self.assertTrue((env3['home'] / 'a1' / 'attempt' / 'reader-interval' / 'reopen-final.json').is_file())

        # 2) S-4 interrupted during 8-interval-adopt (sub-state A: catalog [0, 1] promoted before adopted file written)
        j4_path = Path(out3['journal'])
        j4 = json.loads(j4_path.read_bytes())
        j4['steps'] = j4['steps'][:7]
        j4['status'] = 'STOPPED'
        j4['unfinished_step'] = '8-interval-adopt'
        j4_path.write_bytes((json.dumps(j4, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        adopted_p = env3['home'] / 'store' / 'adopted-interval-0001.json'
        adopted_p.unlink()
        (env3['home'] / 'store' / 'interval-catalog.json.lock').write_bytes(b'\0')
        _, rc, out4a = _stage_and_run_inprocess(
            env3, journal_path=j4_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='8-interval-adopt',
        )
        self.assertEqual(rc, 0, out4a)
        self.assertEqual(json.loads(Path(out4a['journal']).read_bytes())['resume']['rerun_from'], '8-interval-adopt')

        # Sub-state B: adopted-interval-0001.json also written before driver noticed
        j4b = json.loads(Path(out4a['journal']).read_bytes())
        j4b['steps'] = j4b['steps'][:7]
        j4b['status'] = 'STOPPED'
        j4b['unfinished_step'] = '8-interval-adopt'
        j4b_path = Path(_write_json(j4_path.with_name('CHAIN-JOURNAL-S4B.json'), j4b)['path'])
        (env3['home'] / 'store' / 'interval-catalog.json.lock').write_bytes(b'')
        _, rc, out4 = _stage_and_run_inprocess(
            env3, journal_path=j4b_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='8-interval-adopt',
        )
        self.assertEqual(rc, 0, out4)
        j4_new = json.loads(Path(out4['journal']).read_bytes())
        self.assertEqual(j4_new['resume']['rerun_from'], '8-interval-adopt')

        # 2b) S-3 with reader_files_only=True preserves verdict when interrupted mid-step-7
        env3_rfo = _build_home(self.root / 's3_rfo')
        rc_pre, _ = _run_chain_inprocess(env3_rfo['config_ref'], env3_rfo,
                                         env_override={'TEST_CHAIN_FAIL_STEP': '7-interval-finalise'})
        self.assertEqual(rc_pre, 1)
        j3_rfo_path = Path(env3_rfo['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j3_rfo = json.loads(j3_rfo_path.read_bytes())
        j3_rfo['status'] = 'INTERRUPTED'
        j3_rfo['unfinished_step'] = '7-interval-finalise'
        j3_rfo_path.write_bytes((json.dumps(j3_rfo, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        # Seed pre-finalise reader-verdict-interval-0001.json (written before kill)
        store_rfo = env3_rfo['home'] / 'store'
        sealed_rfo = json.loads((store_rfo / 'sealed-awaiting-reader-interval-0001.json').read_bytes())
        runner_rfo_sha = _sha_file(store_rfo / 'runner-record-interval-0001.json')
        reopen_rfo_p = env3_rfo['home'] / 'outputs' / 'reader-interval' / 'reopen.json'
        reopen_rfo = json.loads(reopen_rfo_p.read_bytes())
        (store_rfo / 'reader-verdict-interval-0001.json').write_bytes(
            json.dumps({
                'schema': 'atlas.fresh-interval-reader-verdict.v1',
                'status': 'PASS_INTERVAL_INDEPENDENT_REOPEN',
                'interval': 1, 'entry': sealed_rfo['entry'], 'runner_record_sha256': runner_rfo_sha,
                'view_digest': reopen_rfo['view_digest'],
                'accepted_catalog_digest': reopen_rfo['accepted_catalog_digest'],
                'producer_receipt_sha256': j3_rfo['steps'][4]['outputs'][str(env3_rfo['home'] / 'outputs' / 'run-interval' / 'run.json')],
                'reopen_receipt_sha256': j3_rfo['steps'][5]['outputs'][str(reopen_rfo_p)],
                'reader_pid': reopen_rfo['pid'], 'widths': reopen_rfo['widths'],
                'width_gate': reopen_rfo['width_gate'],
            }, sort_keys=True, separators=(',', ':')).encode('utf-8')
        )
        earlier_s3 = self.root / 's3_rfo_old'
        shutil.copytree(env3_rfo['pkg'], earlier_s3)
        cfg_s3_rfo = _refresh_delivery_and_config(env3_rfo, logic_tag='reader-fix')
        rel_rfo = _write_json(self.root / 'rel_s3_rfo.json', {
            'schema': 'atlas.chain-release.r1', 'journal_sha256': _sha_file(j3_rfo_path),
            'ticket': 'T-S3-rfo', 'killed_utc': '2026-12-10T20:00:00Z', 'reason': 's3 rfo',
        })
        _, rc_rfo, out_rfo = _stage_and_run_inprocess(
            env3_rfo, journal_path=j3_rfo_path, config_ref=cfg_s3_rfo, earlier_pkg=earlier_s3,
            earliest_step='7-interval-finalise', reader_files_only=True,
            release_record=rel_rfo['path'], release_sha=rel_rfo['sha256'],
            live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}],
        )
        self.assertEqual(rc_rfo, 0, out_rfo)
        self.assertIn('reader-verdict-interval-0001.json',
                      json.loads(Path(out_rfo['journal']).read_bytes())['resume']['kept']['store'])

        # 2c) S-4 k=0 (4-root-adopt) interrupted holding .lock before interval-catalog.json exists
        env0 = _build_home(self.root / 's4_k0')
        rc0, _ = _run_chain_inprocess(env0['config_ref'], env0, env_override={'TEST_CHAIN_FAIL_STEP': '4-root-adopt'})
        self.assertEqual(rc0, 1)
        j0_path = Path(env0['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j0 = json.loads(j0_path.read_bytes())
        j0['steps'] = j0['steps'][:3]
        j0['status'] = 'STOPPED'
        j0_path.write_bytes((json.dumps(j0, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        (env0['home'] / 'store' / 'interval-catalog.json.lock').write_bytes(b'\0')
        _, rc0_res, out0_res = _stage_and_run_inprocess(
            env0, journal_path=j0_path, config_ref=env0['config_ref'], earlier_pkg=env0['pkg'],
            earliest_step='4-root-adopt',
        )
        self.assertEqual(rc0_res, 0, out0_res)

        # 3) S-4 negative controls: tampered catalog / mutated adopted-interval-0001.json refused cleanly by adopt on rerun
        cat_backup = (env3['home'] / 'store' / 'interval-catalog.json').read_bytes()
        (env3['home'] / 'store' / 'interval-catalog.json').write_bytes(b'not json')
        _, rc_cat, out_cat = _stage_and_run_inprocess(
            env3, journal_path=j4_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='8-interval-adopt',
        )
        self.assertEqual(rc_cat, 1)
        self.assertEqual(out_cat['status'], 'STOPPED')
        (env3['home'] / 'store' / 'interval-catalog.json').write_bytes(cat_backup)
        for bad_field, bad_val in (('verdict_sha256', 'f' * 64), ('entry', {'bad': 1})):
            orig_bytes = adopted_p.read_bytes()
            try:
                bad_doc = json.loads(orig_bytes)
                bad_doc[bad_field] = bad_val
                adopted_p.write_bytes(json.dumps(bad_doc, sort_keys=True, separators=(',', ':')).encode('utf-8'))
                _, rc_bad, out_bad = _stage_and_run_inprocess(
                    env3, journal_path=j4_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
                    earliest_step='8-interval-adopt',
                )
                self.assertEqual(rc_bad, 1)
                self.assertEqual(out_bad['status'], 'STOPPED')
                err_log = (Path(out_bad['journal']).parent / '8-interval-adopt.stderr.log').read_text(encoding='utf-8')
                self.assertIn('S-4:', err_log)
            finally:
                adopted_p.write_bytes(orig_bytes)

        # 4) Promoted catalog at wrong step refuses without discarding segment; unpromoted OWNED leftover refuses
        j_wrong = json.loads(j4_path.read_bytes())
        j_wrong['steps'] = j_wrong['steps'][:5]  # stops at 6-interval-reader, while catalog/verdict/adopted exist!
        j_wrong_path = Path(_write_json(j4_path.parent / 's4_wrong.json', j_wrong)['path'])
        _, rc_wrong, out_wrong = _stage_and_run_inprocess(
            env3, journal_path=j_wrong_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='6-interval-reader',
        )
        self.assertEqual(rc_wrong, 1)
        self.assertIn('interval-catalog.json', out_wrong['stop'])
        self.assertTrue((env3['home'] / 'store' / 'interval-0001.sqlite').is_file())
        # Revert catalog to [0], restore .lock to 1 byte (\0), and remove adopted-interval-0001.json so verdict hits OWNED
        (env3['home'] / 'store' / 'adopted-interval-0001.json').unlink()
        (env3['home'] / 'store' / 'interval-catalog.json.lock').write_bytes(b'\0')
        _write_prefix_catalog(env3['home'] / 'store' / 'interval-catalog.json', 1)
        _, rc_owned, out_owned = _stage_and_run_inprocess(
            env3, journal_path=j_wrong_path, config_ref=env3['config_ref'], earlier_pkg=env3['pkg'],
            earliest_step='6-interval-reader',
        )
        self.assertEqual(rc_owned, 1)
        self.assertIn('adoption or verdict file', out_owned['stop'])

        # 5) Direct unit verification of reopen_fresh_restart.py:1333-1337 S-4 check (205924b4)
        src = (TECTONICS_SRC / 'atlas_tectonics' / '_private' / 'integration' / 'reopen_fresh_restart.py').read_text(encoding='utf-8')
        tree = ast.parse(src)
        adopt_node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'adopt')
        adopt_node.decorator_list = []
        s4_store = self.root / 'direct_s4_store'
        s4_store.mkdir()
        cat_file = s4_store / 'interval-catalog.json'
        cat_file.write_bytes(b'{"entries":[],"generation":1}')
        cat_sha = _sha_file(cat_file)
        verdict_pin = '1' * 64
        runner_sha = '2' * 64
        entry_val = {'filename': 'interval-0001.sqlite', 'file_sha256': '3' * 64, 'logical_seal': '4' * 64}
        adopted_file = s4_store / 'adopted-interval-0001.json'
        ns = {
            'os': os, 'gc': __import__('gc'), 'sys': sys, 'json': json, 'Path': Path,
            'sha256': hashlib.sha256, 'ADOPTED_SCHEMA': 'atlas.fresh-interval-adopted.v1',
            'ADOPTED_STATUS': 'ADOPTED_AFTER_INDEPENDENT_READER',
            'require': lambda ok, msg: (_ for _ in ()).throw(ValueError(msg)) if not ok else None,
            'adopted_path': lambda s, i: s / f'adopted-interval-{i:04d}.json',
            'adoption_inputs': lambda s, i, v, a: ({'runner_record_sha256': runner_sha}, {'workflow_id': 'w', 'head': {}}, {'entry': entry_val, 'expected_catalog_digest': '0' * 64}),
            'publish_closed_graph': lambda *a: None,
            'emit': lambda *a: None,
            'MONITOR': type('M', (), {'machine_memory': staticmethod(lambda: 1 << 20)})(),
            'RUN': type('R', (), {'file_hash': staticmethod(_sha_file), 'ordinary': staticmethod(lambda p: p)})(),
            'F': type('F', (), {
                'FreshSources': staticmethod(lambda p: None),
                'interval_number': staticmethod(lambda m, i: 1),
                'CATALOG': 'interval-catalog.json',
                'canonical': staticmethod(lambda v: json.dumps(v, sort_keys=True, separators=(',', ':')).encode('utf-8')),
                'read_record': staticmethod(lambda p, schema=None: json.loads(p.read_bytes())),
                'write_durable': staticmethod(lambda p, v: '0' * 64),
            })(),
        }
        # Inject minimal atlas_tectonics / atlas_shared stubs for adopt()'s local imports
        fake_is = type('IS', (), {
            'IntervalStoreSet': type('S', (), {
                'open_catalog': staticmethod(lambda c, scope=None: type('Inst', (), {
                    'catalog_digest': cat_sha,
                    'head': type('H', (), {'to_wire': staticmethod(lambda: entry_val)})(),
                    'close': staticmethod(lambda: None),
                })()),
            }),
        })
        fake_cc = type('CC', (), {'create_retained_scope': staticmethod(lambda b, process_epoch=None: type('Sc', (), {'close': staticmethod(lambda: None)})())})
        fake_contracts = type('C', (), {'SegmentRef': type('SR', (), {'from_wire': staticmethod(lambda h: h)})})
        saved_mods = dict(sys.modules)
        try:
            for pkg in ('atlas_tectonics', 'atlas_tectonics._private', 'atlas_tectonics._private.codecs'):
                sys.modules.setdefault(pkg, types.ModuleType(pkg))
            sys.modules['atlas_tectonics._private.codecs.interval_store_set'] = fake_is
            sys.modules['atlas_tectonics._private.codecs.content_cache'] = fake_cc
            sys.modules['atlas_tectonics._private.codecs.compact_contracts'] = fake_contracts
            exec(compile(ast.Module(body=[adopt_node], type_ignores=[]), 'rfr_adopt', 'exec'), ns)
            prof_obj = type('P', (), {'record': staticmethod(lambda: {'store_directory': str(s4_store)})})()
            for field, bad_v in (
                ('verdict_sha256', '9' * 64),
                ('entry', dict(entry_val, file_sha256='8' * 64)),
                ('catalog_digest', '7' * 64),
                ('catalog_sha256', '6' * 64),
                ('runner_record_sha256', '5' * 64),
            ):
                bad = {
                    'schema': 'atlas.fresh-interval-adopted.v1',
                    'status': 'ADOPTED_AFTER_INDEPENDENT_READER',
                    'interval': 1, 'entry': entry_val,
                    'catalog_digest': cat_sha, 'catalog_sha256': cat_sha,
                    'verdict_sha256': verdict_pin, 'runner_record_sha256': runner_sha,
                    'adopter_pid': 123,
                }
                bad[field] = bad_v
                adopted_file.write_bytes(json.dumps(bad, sort_keys=True, separators=(',', ':')).encode('utf-8'))
                with self.assertRaisesRegex(ValueError, 'S-4: the adoption record on disk is not this adoption'):
                    ns['adopt'](prof_obj, mode='interval', verdict_sha256=verdict_pin)
            # Also verify review_approval_sha256 mismatch and valid idempotent replay with changed adopter_pid
            approval_sha = 'a' * 64
            valid_with_approval = {
                'schema': 'atlas.fresh-interval-adopted.v1',
                'status': 'ADOPTED_AFTER_INDEPENDENT_READER',
                'interval': 1, 'entry': entry_val,
                'catalog_digest': cat_sha, 'catalog_sha256': cat_sha,
                'verdict_sha256': verdict_pin, 'runner_record_sha256': runner_sha,
                'adopter_pid': 9999999, 'review_approval_sha256': approval_sha,
            }
            adopted_file.write_bytes(json.dumps(valid_with_approval, sort_keys=True, separators=(',', ':')).encode('utf-8'))
            # Without approval_sha256 -> key mismatch refuses; with mismatched approval_sha256 -> refuses
            with self.assertRaisesRegex(ValueError, 'S-4: the adoption record on disk is not this adoption'):
                ns['adopt'](prof_obj, mode='interval', verdict_sha256=verdict_pin)
            with self.assertRaisesRegex(ValueError, 'S-4: the adoption record on disk is not this adoption'):
                ns['adopt'](prof_obj, mode='interval', verdict_sha256=verdict_pin, approval_sha256='b' * 64)
            # Valid idempotent replay with changed adopter_pid succeeds!
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(ns['adopt'](prof_obj, mode='interval', verdict_sha256=verdict_pin,
                                             approval_sha256=approval_sha), 0)
                valid_plain = {k: v for k, v in valid_with_approval.items() if k != 'review_approval_sha256'}
                adopted_file.write_bytes(json.dumps(valid_plain, sort_keys=True, separators=(',', ':')).encode('utf-8'))
                self.assertEqual(ns['adopt'](prof_obj, mode='interval', verdict_sha256=verdict_pin), 0)
        finally:
            sys.modules.clear()
            sys.modules.update(saved_mods)

    def test_negative_controls_runtime_env_interp_post_check_and_proof_isolation(self):
        self.assertEqual(iv1_chain.OUTSIDE_STOP_PROVED, {})
        env = _build_home(self.root / 'neg')
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        earlier_pkg = self.root / 'neg_old'
        shutil.copytree(env['pkg'], earlier_pkg)

        # 1) Version bump + runtime_sha256 shift -> refuses; malformed non-SHA old runtime_sha256 even when id matches -> refuses!
        cfg_rt = _refresh_delivery_and_config(env, version='0.2.0', runtime_tag='rt-v2')
        _, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=cfg_rt, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out['status'], 'STOPPED')
        self.assertIn('runtime_sha256', out['stop'])

        # Reset runtime_tag, test malformed non-SHA runtime_sha256 when execution_identity matches
        cfg_src = _refresh_delivery_and_config(env, version='0.1.0', runtime_tag='rt-v1', logic_tag='logic-v2')
        j_bad_rt = json.loads(j_path.read_bytes())
        j_bad_rt['pre_checks']['execution_identity']['runtime_sha256'] = 'not-a-sha'
        j_bad_rt_path = Path(_write_json(self.root / 'j_bad_rt.json', j_bad_rt)['path'])
        _, rc_bad_rt, out_bad_rt = _stage_and_run_inprocess(
            env, journal_path=j_bad_rt_path, config_ref=cfg_src, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc_bad_rt, 1)
        self.assertEqual(out_bad_rt['status'], 'STOPPED')
        self.assertIn('runtime_sha256', out_bad_rt['stop'])

        # 2) Environment mismatch even with package_change -> refuses (STOPPED)!
        cfg_env_doc = copy.deepcopy(json.loads(Path(cfg_src['path']).read_bytes()))
        cfg_env_doc['environment']['ATLAS_EXACT_ARITHMETIC'] = 'python'
        cfg_env = _write_json(self.root / 'cfg_env.json', cfg_env_doc)
        _, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=cfg_env, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out['status'], 'STOPPED')
        self.assertIn('environment', out['stop'])

        with mock.patch.dict(os.environ, NUMBA_DISABLE_JIT='1', NUMBA_CACHE_DIR=str(self.root / 'changed')):
            child = iv1_chain.child_environment(env['config']['environment'])
            self.assertNotIn('NUMBA_DISABLE_JIT', child)
            self.assertEqual(child['NUMBA_CACHE_DIR'], os.environ['NUMBA_CACHE_DIR'])
            _, rc, out = _stage_and_run_inprocess(
                env, journal_path=j_path, config_ref=cfg_src, earlier_pkg=earlier_pkg,
                earliest_step='5-interval-producer',
            )
        self.assertEqual(rc, 1)
        self.assertIn('environment', out['stop'])

        # 3) PAUSED journal with package_change + interpreter mismatch / post_check_failure -> refuses!
        j_paused = json.loads(j_path.read_bytes())
        j_paused['status'] = 'PAUSED'
        j_paused['steps'] = j_paused['steps'][:4]
        j_paused['pause'] = {
            'request': {'path': 'req.json', 'sha256': 'a' * 64},
            'reason': 'pause', 'before': '5-interval-producer',
            'package_tree_sha256': j_paused['pre_checks']['package']['tree_sha256'],
            'interpreter_tree_sha256': j_paused['pre_checks']['interpreter']['tree_sha256'],
        }
        j_paused['post_check_failure'] = 'bad'
        j_paused_path = Path(_write_json(self.root / 'paused_postfail.json', j_paused)['path'])
        _, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_paused_path, config_ref=cfg_src, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc, 1)
        self.assertIn('post_check_failure', out['stop'])

        # Interpreter mismatch on PAUSED journal with package_change -> refuses!
        j_paused.pop('post_check_failure')
        j_paused_ok = Path(_write_json(self.root / 'paused_ok.json', j_paused)['path'])
        _write_lf(env['interp_dir'] / 'marker.txt', 'interp-changed\n')
        _, rc, out = _stage_and_run_inprocess(
            env, journal_path=j_paused_ok, config_ref=cfg_src, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc, 1)
        self.assertIn('interpreter tree', out['stop'])

        # 4) Positive STEP_LIMIT_REACHED + package_change and PAUSED + package_change both succeed
        env_p = _build_home(self.root / 'paused_pos')
        cfg_lim = copy.deepcopy(env_p['config'])
        cfg_lim['stop_after'] = '1-root-producer'
        cfg_lim['journal_directory'] = str(env_p['home'] / 'attempts' / 'limit' / 'journal')
        cfg_lim_ref = _write_json(self.root / 'cfg_lim.json', cfg_lim)
        rc_lim, out_lim = _run_chain_inprocess(cfg_lim_ref, env_p)
        self.assertEqual(rc_lim, 0, out_lim)
        self.assertEqual(out_lim['status'], 'STEP_LIMIT_REACHED')
        j_lim = json.loads(Path(out_lim['journal']).read_bytes())
        self.assertEqual(j_lim.get('unfinished_step'), '2-root-reader')
        earlier_p = self.root / 'paused_pos_old'
        shutil.copytree(env_p['pkg'], earlier_p)
        cfg_p_upd = _refresh_delivery_and_config(env_p, logic_tag='logic-v2')
        staged_lim, rc_lim2, out_lim2 = _stage_and_run_inprocess(
            env_p, journal_path=Path(out_lim['journal']), config_ref=cfg_p_upd,
            earlier_pkg=earlier_p, earliest_step='2-root-reader',
        )
        self.assertEqual(rc_lim2, 0, out_lim2)
        self.assertEqual(staged_lim['predicted_first_step'], '2-root-reader')
        self.assertEqual(out_lim2['status'], 'PASS')

        # PAUSED + package_change -> PASS (reusing steps 1..4 cleanly under B-2 positive eligibility)
        j_p2 = json.loads(j_path.read_bytes())
        j_p2['status'] = 'PAUSED'
        j_p2['steps'] = j_p2['steps'][:4]
        j_p2['unfinished_step'] = '5-interval-producer'
        j_p2['pause'] = {
            'request': {'path': 'req.json', 'sha256': 'a' * 64},
            'reason': 'operator pause', 'before': '5-interval-producer',
            'package_tree_sha256': j_p2['pre_checks']['package']['tree_sha256'],
            'interpreter_tree_sha256': j_p2['pre_checks']['interpreter']['tree_sha256'],
        }
        j_p2_path = Path(_write_json(j_path.parent / 'CHAIN-JOURNAL-PAUSED.json', j_p2)['path'])
        _write_lf(env['interp_dir'] / 'marker.txt', 'interp\n')
        staged_p, rc_p, out_p = _stage_and_run_inprocess(
            env, journal_path=j_p2_path, config_ref=cfg_src, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc_p, 0, out_p)
        self.assertEqual(out_p['status'], 'PASS')
        self.assertEqual(staged_p['predicted_first_step'], '5-interval-producer')
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())

        # Arbitrary non-attempt pycache_prefix in argv[2] is NOT masked by same_command() -> refuses reuse of step 1
        j_arb = json.loads(j_path.read_bytes())
        j_arb['steps'][0]['argv'][2] = f'pycache_prefix={self.root / "unrelated_cache"}'
        j_arb_path = Path(_write_json(j_path.parent / 'CHAIN-JOURNAL-ARB-X.json', j_arb)['path'])
        _, rc_arb, out_arb = _stage_and_run_inprocess(
            env, journal_path=j_arb_path, config_ref=cfg_src, earlier_pkg=earlier_pkg,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc_arb, 1)
        self.assertEqual(out_arb['status'], 'STOPPED')
        self.assertEqual(json.loads(Path(out_arb['journal']).read_bytes())['resume']['reason'],
                         '1-root-producer: its command differs')

    def test_copied_save_allows_atlas_resources_change_only(self):
        four = ['1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt']

        def start_save(name, resources):
            made = _build_home(self.root / f'ws_{name}', save=self.root / 'saves' / name)
            if resources is not None:
                made['config']['environment']['ATLAS_RESOURCES'] = resources
                made['config_ref'] = _write_json(Path(made['config_ref']['path']), made['config'])
            rc, out = _run_chain_inprocess(
                made['config_ref'], made, live_procs=[],
                env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'},
            )
            self.assertEqual(rc, 1, out)
            return made

        def copy_and_restart(src, name, *, resources='keep', exact=None, env_override=None, lowercase_old=False):
            copied_home = self.root / 'saves' / name
            shutil.copytree(src['home'], copied_home)
            j_copied = copied_home / 'attempts' / 'initial' / 'journal' / 'CHAIN-JOURNAL.json'
            if lowercase_old:
                doc = json.loads(j_copied.read_bytes())
                doc['environment']['atlas_resources'] = doc['environment'].pop('ATLAS_RESOURCES')
                _write_json(j_copied, doc)
            cfg = copy.deepcopy(src['config'])
            if resources is None:
                cfg['environment'].pop('ATLAS_RESOURCES', None)
            elif resources != 'keep':
                cfg['environment']['ATLAS_RESOURCES'] = resources
            if exact is not None:
                cfg['environment']['ATLAS_EXACT_ARITHMETIC'] = exact
            cfg_ref = _write_json(self.root / f'cfg_{name}.json', cfg)
            copied_env = dict(src, home=copied_home)
            with _fast_chain_patches(copied_env, live_procs=[]):
                staged = chain_restart.stage_restart(
                    source_journal=j_copied,
                    config_template=cfg_ref['path'],
                    config_template_sha256=cfg_ref['sha256'],
                    package_root=copied_env['pkg'],
                    target_home=copied_home,
                    launch=False,
                )
            self.assertTrue(staged['ok'], staged)
            rc, out = _run_chain_inprocess(
                staged['config'], copied_env, live_procs=[], env_override=env_override,
            )
            journal = json.loads(Path(out['journal']).read_bytes()) if 'journal' in out else {}
            return rc, out, journal, copied_home

        with mock.patch.dict(os.environ):
            os.environ.pop('ATLAS_RESOURCES', None)
            src = start_save('res_src', 'manual,cores=4,memory_gib=4')

            # Changed ATLAS_RESOURCES on a copied save continues and records the new value.
            rc, out, doc, copied = copy_and_restart(src, 'res_changed', resources='manual,cores=2,memory_gib=2')
            self.assertEqual((rc, out['status'], doc['resume']['reused']), (0, 'PASS', four), out.get('stop'))
            self.assertEqual(doc['environment']['ATLAS_RESOURCES'], 'manual,cores=2,memory_gib=2')
            self.assertEqual(len(doc['save_roots']), 2)
            self.assertTrue(iv1_chain.same_path(doc['save_roots'][1], copied))

            # Removed ATLAS_RESOURCES on a copied save continues and omits it from the journal.
            rc, out, doc, _ = copy_and_restart(src, 'res_removed', resources=None)
            self.assertEqual((rc, out['status'], doc['resume']['reused']), (0, 'PASS', four), out.get('stop'))
            self.assertNotIn('ATLAS_RESOURCES', doc['environment'])

            # Case-variant key in the earlier journal also matches cleanly on Windows.
            rc, out, doc, _ = copy_and_restart(
                src, 'res_case', resources='manual,cores=2,memory_gib=2', lowercase_old=True,
            )
            self.assertEqual((rc, out['status'], doc['resume']['reused']), (0, 'PASS', four), out.get('stop'))
            self.assertEqual(doc['environment']['ATLAS_RESOURCES'], 'manual,cores=2,memory_gib=2')

            # Added ATLAS_RESOURCES on a copied save continues and records the new value.
            src_none = start_save('res_none', None)
            rc, out, doc, _ = copy_and_restart(src_none, 'res_added', resources='manual,cores=2,memory_gib=2')
            self.assertEqual((rc, out['status'], doc['resume']['reused']), (0, 'PASS', four), out.get('stop'))
            self.assertEqual(doc['environment']['ATLAS_RESOURCES'], 'manual,cores=2,memory_gib=2')

            # Changing ATLAS_RESOURCES cannot mask an ATLAS_EXACT_ARITHMETIC mismatch.
            rc, out, _, _ = copy_and_restart(
                src, 'res_exact_bad', resources='manual,cores=2,memory_gib=2', exact='python',
            )
            self.assertEqual((rc, out['status']), (1, 'STOPPED'))
            self.assertIn('moved save setup differs', out['stop'])
            self.assertIn('environment', out['stop'])

            # Changing ATLAS_RESOURCES cannot mask a NUMBA_CACHE_DIR mismatch.
            rc, out, _, _ = copy_and_restart(
                src, 'res_numba_bad', resources='manual,cores=2,memory_gib=2',
                env_override={'NUMBA_CACHE_DIR': str(self.root / 'changed_numba')},
            )
            self.assertEqual((rc, out['status']), (1, 'STOPPED'))
            self.assertIn('moved save setup differs', out['stop'])
            self.assertIn('environment', out['stop'])

    def test_short_and_unresolved_paths_in_staging_and_mixed_restart(self):
        long_root = self.root / 'runneradmin_long_home'
        long_root.mkdir()
        alias_root = long_root
        short_str = None
        if os.name == 'nt':
            kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
            kernel32.GetShortPathNameW.argtypes = (ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint32)
            kernel32.GetShortPathNameW.restype = ctypes.c_uint32
            needed = kernel32.GetShortPathNameW(str(long_root), None, 0)
            if needed:
                buf = ctypes.create_unicode_buffer(needed)
                if 0 < kernel32.GetShortPathNameW(str(long_root), buf, needed) < needed and buf.value != str(long_root):
                    short_str = buf.value
                    alias_root = Path(short_str)

        # Lexical 8.3 equivalence covers non-existent descendants (e.g. pycache_prefix) without following reparse points
        self.assertTrue(iv1_chain.same_path(alias_root / 'future' / 'pycache', long_root / 'future' / 'pycache'))
        self.assertEqual(iv1_chain.relative(alias_root / 'future' / 'pycache', long_root), 'future/pycache')
        self.assertIsNotNone(iv1_chain.profile_words(
            ['py', '--profile', str(alias_root / 'profile.json'), '--profile-sha256', 'a' * 64],
            str(long_root / 'profile.json'), 'a' * 64,
        ))
        self.assertFalse(iv1_chain._commands_match(
            ['py', '-X', None, str(alias_root / 'e.py'), '--booking-basis', 'test'],
            ['py', '-X', None, str(long_root / 'e.py'), '--booking-basis', 'other'],
        ))
        if os.name == 'nt':
            import _winapi
            junc = self.root / 'home_junction'
            _winapi.CreateJunction(str(long_root), str(junc))
            self.assertFalse(iv1_chain.same_path(junc, long_root))
            self.assertFalse(iv1_chain.inside(junc / 'home', long_root))
            (long_root / 'probe.txt').write_text('x', encoding='utf-8')
            for folder in (self.root, junc):        # a junction below the folder, or as it, is refused
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'reparse point'):
                    iv1_chain.ordinary_file(junc / 'probe.txt', folder)

        # note_workspaces: one written_with entry per folder however spelt, the provisional call's history dropped,
        # and every spelling an earlier holder was written in kept for moved()
        SP = __import__('atlas_shared.execution.save_points', fromlist=['x'])
        ws, home = str(self.root / 'ws'), str(long_root / 'home')
        def noted(known, package, before=None):
            here = {'workspace': ws, 'interpreter': 'I3', 'package': str(package)}
            chain = types.SimpleNamespace(
                raw_profile={'workspace': ws, 'native_root': 'src'}, profile={'workspace': ws}, journal={},
                config={'interpreter': {'root': 'I3'}, 'package': {'root': str(package)}},
                move=(SP, str(alias_root / 'home'), home, str(package), {}))
            iv1_chain.Chain.note_workspaces(chain, None)
            self.assertEqual(len(chain.journal['written_before']), 1)        # the fallback first holder
            iv1_chain.Chain.note_workspaces(chain, {'written_with': known, 'written_before': before})
            self.assertEqual([k for k in chain.journal['written_with'] if iv1_chain.same_path(k, home)], [home])
            return chain, here
        pkg = long_root / 'p3'
        chain, here = noted({home: {'workspace': ws, 'interpreter': 'I3', 'package': str(pkg)}}, pkg)
        self.assertNotIn('written_before', chain.journal)
        # A-short, then A-long, then B: a word written under A-short still reaches B
        short_holder = {'workspace': ws, 'interpreter': 'I3', 'package': str(alias_root / 'p3')}
        chain, long_holder = noted({str(alias_root / 'home'): short_holder}, pkg)
        if short_str is not None:
            self.assertEqual(chain.journal['written_before'], [short_holder])
        b = self.root / 'pkg_b'
        chain, _ = noted(chain.journal['written_with'], b, chain.journal.get('written_before'))
        word, other = str(alias_root / 'p3' / 'a.py'), str(self.root / 'elsewhere' / 'a.py')
        self.assertEqual(iv1_chain.moved(chain.move, [word, other]), [str(b / 'a.py'), other])
        if short_str is not None:
            h1, h2 = dict(long_holder, interpreter='I1'), dict(long_holder, interpreter='I2')
            chain, _ = noted({str(alias_root / 'home'): h1, home: h2}, pkg)
            self.assertEqual(chain.journal['written_before'], [h1, h2])

        # Full IV2 chain + MixedRestart rollback with 8.3 short profile/template and resolved/unresolved args
        env = _build_home(alias_root, intervals=2)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '11-interval2-finalise'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'

        earlier_pkg = self.root / 'short_alias_old_pkg'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2')

        # Unresolved '..' package_root and resolved vs short target_home both stage cleanly without creating orphans
        unresolved_pkg = env['pkg'] / '..' / 'src'
        with _fast_chain_patches(env):
            for thome in (env['home'], env['home'].resolve()):
                staged_dry = chain_restart.stage_restart(
                    source_journal=j_path,
                    config_template=new_cfg['path'],
                    config_template_sha256=new_cfg['sha256'],
                    package_root=unresolved_pkg,
                    earlier_package_root=earlier_pkg,
                    earliest_affected_step='5-interval-producer',
                    target_home=thome,
                    launch=False,
                )
                self.assertTrue(staged_dry['ok'], staged_dry)
                self.assertTrue(staged_dry['in_place'])
                self.assertEqual(staged_dry['profile']['path'], str(env['tmp'] / 'profile.json'))
                shutil.rmtree(Path(staged_dry['config']['path']).parent)

        # Now pass resolved package_root and resolved source_journal against short-path template/profile, then run!
        with _fast_chain_patches(env):
            staged = chain_restart.stage_restart(
                source_journal=j_path.resolve(),
                config_template=new_cfg['path'],
                config_template_sha256=new_cfg['sha256'],
                package_root=env['pkg'].resolve(),
                earlier_package_root=earlier_pkg,
                earliest_affected_step='5-interval-producer',
                target_home=env['home'],
                launch=False,
            )
        self.assertTrue(staged['ok'], staged)
        rc, out = _run_chain_inprocess(staged['config'], env)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out['status'], 'PASS')
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())
        j_new = json.loads(Path(out['journal']).read_bytes())
        self.assertEqual(j_new['resume']['rerun_from'], '5-interval-producer')
        self.assertEqual(j_new['resume']['reused'],
                         ['1-root-producer', '2-root-reader', '3-root-finalise', '4-root-adopt'])
        self.assertTrue((env['home'] / 'a1' / 'protected-0001').is_dir())
        cat, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat.entries), 3)
        if short_str is not None:
            self.assertNotEqual(str(alias_root), str(long_root))

    def test_grown_interface_log_in_settle_and_negative_controls(self):
        if_spec = dict(magic=b'ATEIF01\n', commit_magic=b'ATEICMT\n', max_binding=32768, max_payload=1 << 20)
        q_spec = dict(magic=b'ATEQR01\n', commit_magic=b'ATEQCMT\n', max_binding=32768, max_payload=1 << 20)

        def append_entry(path: Path, spec: dict, tag: str) -> int:
            bind, _ = SP.producer_save_key(
                schema='if.v1', contract='c.v1', runtime_sha256='0' * 64,
                ledger_ancestry=[], request={'tag': tag},
            )
            log = SP.FramedLog(path, **spec).open()
            try:
                log.append(bind, json.dumps({'tag': tag}, sort_keys=True).encode('utf-8'))
                log.flush()
            finally:
                log.close()
            return path.stat().st_size

        env = _build_home(self.root / 'grown_if', intervals=2)
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '9-interval2-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        if_log_path = env['home'] / 'queries' / 'shared.interfaces.log'
        q_log_path = env['home'] / 'queries' / 'shared.queries.log'
        was_if = if_log_path.stat().st_size
        was_q = q_log_path.stat().st_size
        orig_if_bytes = if_log_path.read_bytes()
        orig_q_bytes = q_log_path.read_bytes()

        # 1) Valid appended committed batch in .interfaces.log succeeds with keeps_queries=True (and records grown_query_logs)
        now_if = append_entry(if_log_path, if_spec, 'step9-new-1')
        self.assertGreater(now_if, was_if)
        with if_log_path.open('ab') as stream:                 # the last write was cut off: the producer trims it on opening
            stream.write(b'A')
        now_if += 1
        earlier_pkg = self.root / 'grown_if_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2')
        _, rc_ok, out_ok = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='9-interval2-producer',
            keeps={'queries': (True, 'moving interfaces unchanged')},
        )
        self.assertEqual(rc_ok, 0, out_ok)
        self.assertEqual(out_ok['status'], 'PASS')
        j_ok = json.loads(Path(out_ok['journal']).read_bytes())
        self.assertEqual(j_ok['resume']['rerun_from'], '9-interval2-producer')
        self.assertEqual(j_ok['grown_query_logs'], {
            'shared.interfaces.log': {'was': was_if, 'now': now_if},
        })

        # 2) keeps_enclosure=True (queries omitted, so kept: #91 Slice 2c) also accepts grown .interfaces.log
        env_enc = _build_home(self.root / 'grown_if_enc', intervals=2)
        rc_pre, _ = _run_chain_inprocess(env_enc['config_ref'], env_enc,
                                         env_override={'TEST_CHAIN_FAIL_STEP': '9-interval2-producer'})
        self.assertEqual(rc_pre, 1)
        j_enc_path = Path(env_enc['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        if_enc_path = env_enc['home'] / 'queries' / 'shared.interfaces.log'
        was_enc = if_enc_path.stat().st_size
        now_enc = append_entry(if_enc_path, if_spec, 'step9-enc')-SP.COMMIT.size
        os.truncate(if_enc_path, now_enc)                      # stopped before the batch's commit record
        earlier_enc = self.root / 'grown_if_enc_old'
        shutil.copytree(env_enc['pkg'], earlier_enc)
        cfg_enc = _refresh_delivery_and_config(env_enc, logic_tag='logic-v2')
        _, rc_enc, out_enc = _stage_and_run_inprocess(
            env_enc, journal_path=j_enc_path, config_ref=cfg_enc, earlier_pkg=earlier_enc,
            earliest_step='9-interval2-producer',
            keeps={'enclosure': (True, 'enclosures and interfaces unaffected')},
        )
        self.assertEqual(rc_enc, 0, out_enc)
        self.assertEqual(json.loads(Path(out_enc['journal']).read_bytes())['grown_query_logs'], {
            'shared.interfaces.log': {'was': was_enc, 'now': now_enc},
        })

        # 3) Negative controls on the clean initial checkpoint state (fresh copy in self.root / 'grown_neg')
        env_neg = _build_home(self.root / 'grown_neg', intervals=2)
        rc_neg, _ = _run_chain_inprocess(env_neg['config_ref'], env_neg,
                                         env_override={'TEST_CHAIN_FAIL_STEP': '9-interval2-producer'})
        self.assertEqual(rc_neg, 1)
        j_neg_path = Path(env_neg['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        neg_if = env_neg['home'] / 'queries' / 'shared.interfaces.log'
        neg_q = env_neg['home'] / 'queries' / 'shared.queries.log'
        neg_was_if = neg_if.stat().st_size
        neg_orig_if = neg_if.read_bytes()
        neg_orig_q = neg_q.read_bytes()
        earlier_neg = self.root / 'grown_neg_old'
        shutil.copytree(env_neg['pkg'], earlier_neg)
        cfg_neg = _refresh_delivery_and_config(env_neg, logic_tag='logic-v2')

        # 3b) Grown *.queries.log -> refuses even when keeps_queries=True
        append_entry(neg_q, q_spec, 'step9-q-grow')
        _, rc_qg, out_qg = _stage_and_run_inprocess(
            env_neg, journal_path=j_neg_path, config_ref=cfg_neg, earlier_pkg=earlier_neg,
            earliest_step='9-interval2-producer',
            keeps={'queries': (True, 'moving interfaces unchanged')},
        )
        self.assertEqual(rc_qg, 1)
        self.assertEqual(out_qg['status'], 'STOPPED')
        self.assertIn('shared.queries.log', out_qg['stop'])
        neg_q.write_bytes(neg_orig_q)

        # 3d) Shrunk .interfaces.log (now < was) -> refuses
        neg_if.write_bytes(neg_orig_if[:-4])
        _, rc_sh, out_sh = _stage_and_run_inprocess(
            env_neg, journal_path=j_neg_path, config_ref=cfg_neg, earlier_pkg=earlier_neg,
            earliest_step='9-interval2-producer',
            keeps={'queries': (True, 'moving interfaces unchanged')},
        )
        self.assertEqual(rc_sh, 1)
        self.assertEqual(out_sh['status'], 'STOPPED')
        self.assertIn('shared.interfaces.log', out_sh['stop'])

        # 4) A package change that discards the stopped step's queries cuts the log back and sets the rest aside
        neg_if.write_bytes(neg_orig_if)
        append_entry(neg_if, if_spec, 'step9-drop')
        with neg_if.open('ab') as stream:
            stream.write(b'A')
        grown = neg_if.read_bytes()
        _, rc_drop, out_drop = _stage_and_run_inprocess(
            env_neg, journal_path=j_neg_path, config_ref=cfg_neg, earlier_pkg=earlier_neg,
            earliest_step='9-interval2-producer',
            keeps={'heat_faces': (True, 'heat unchanged'), 'queries': (False, None), 'enclosure': (False, None)},
        )
        self.assertEqual(rc_drop, 0, out_drop)
        self.assertEqual(neg_if.read_bytes(), neg_orig_if)
        left = json.loads(Path(out_drop['journal']).read_bytes())['resume']['leftovers']
        self.assertEqual(json.loads(Path(left['manifest']).read_bytes())['cut'],
                         {'shared.interfaces.log': {'was': neg_was_if, 'now': len(grown)}})
        self.assertFalse((Path(left['aside'])/'queries').exists())

        self.assertGreater(was_q, 0)
        self.assertEqual(len(orig_if_bytes), was_if)
        self.assertEqual(len(orig_q_bytes), was_q)

    def test_readers_staging_validation_and_cli_override(self):
        env = _build_home(self.root / 'readers_case')
        rc, _ = _run_chain_inprocess(env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'})
        self.assertEqual(rc, 1)
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        earlier_pkg = self.root / 'readers_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, logic_tag='logic-v2')

        base_issue = json.loads(Path(env['issue_ref']['path']).read_bytes())
        attempts_before = {p.name for p in (env['home'] / 'attempts').iterdir()}

        # Missing or invalid readers refuses at staging time without leaving orphan attempt dirs
        for bad_readers in (None, [], ['   '], 'reviewer', [123]):
            bad_doc = copy.deepcopy(base_issue)
            if bad_readers is None:
                bad_doc.pop('readers', None)
            else:
                bad_doc['readers'] = bad_readers
            bad_path = _write_json(self.root / 'bad_issue.json', bad_doc)['path']
            with _fast_chain_patches(env):
                refused = chain_restart.stage_restart(
                    source_journal=j_path,
                    config_template=new_cfg['path'],
                    config_template_sha256=new_cfg['sha256'],
                    package_root=env['pkg'],
                    earlier_package_root=earlier_pkg,
                    earliest_affected_step='5-interval-producer',
                    issue_record_path=bad_path,
                    launch=False,
                )
            self.assertFalse(refused['ok'])
            self.assertEqual(refused['status'], 'REFUSED')
            self.assertIsNone(refused['config'])
            self.assertIn('readers', refused['reason'])
            self.assertEqual({p.name for p in (env['home'] / 'attempts').iterdir()}, attempts_before)

        # CLI invalid --readers fails closed
        no_readers_doc = copy.deepcopy(base_issue)
        no_readers_doc.pop('readers', None)
        no_readers_path = _write_json(self.root / 'no_readers_issue.json', no_readers_doc)['path']
        for bad_cli in ('', 'alice, '):
            code, out = self._run_cli(
                '--source-journal', str(j_path),
                '--config-template', new_cfg['path'],
                '--package-root', str(env['pkg']),
                '--earlier-package-root', str(earlier_pkg),
                '--earliest-affected-step', '5-interval-producer',
                '--issue-record', no_readers_path,
                '--readers', bad_cli,
                check3_sha=env['check3_sha'],
                inprocess=True,
            )
            self.assertEqual(code, 1)
            self.assertEqual(out['status'], 'REFUSED')
            self.assertIn('readers', out['reason'])

        # Valid --readers / --reader (comma-separated and repeatable) populates staged issue_record.readers cleanly
        code, out = self._run_cli(
            '--source-journal', str(j_path),
            '--config-template', new_cfg['path'],
            '--package-root', str(env['pkg']),
            '--earlier-package-root', str(earlier_pkg),
            '--earliest-affected-step', '5-interval-producer',
            '--issue-record', no_readers_path,
            '--readers', 'alice, bob',
            '--reader', 'carol, bob',
            check3_sha=env['check3_sha'],
            inprocess=True,
        )
        self.assertEqual(code, 0, out)
        self.assertEqual(out['status'], 'STAGED')
        staged_issue = json.loads(Path(out['issue_record']['path']).read_bytes())
        self.assertEqual(staged_issue['readers'], ['alice', 'bob', 'carol'])
        rc_run, out_run = _run_chain_inprocess(out['config'], env)
        self.assertEqual(rc_run, 0, out_run)
        self.assertEqual(out_run['status'], 'PASS')

    def test_ivn_ordering_naming_and_validation(self):
        # Omitted count defaults to 1 (Root + IV1 = 8 steps)
        self.assertEqual(iv1_chain.chain_steps(), iv1_chain.chain_steps(1))
        self.assertEqual(len(iv1_chain.chain_steps()), 8)
        self.assertEqual(iv1_chain.chain_steps(2)[-4:], (
            '9-interval2-producer', '10-interval2-reader', '11-interval2-finalise', '12-interval2-adopt',
        ))
        self.assertEqual(iv1_chain.chain_steps(3)[-4:], (
            '13-interval3-producer', '14-interval3-reader', '15-interval3-finalise', '16-interval3-adopt',
        ))

        # Numeric ordering for n = 10 (IV10+ after IV9, never lexicographic)
        steps10 = iv1_chain.chain_steps(10)
        self.assertEqual(len(steps10), 44)
        self.assertEqual([iv1_chain.step_number(s) for s in steps10], list(range(1, 45)))
        self.assertEqual(steps10[36:40], (
            '37-interval9-producer', '38-interval9-reader', '39-interval9-finalise', '40-interval9-adopt',
        ))
        self.assertEqual(steps10[40:], (
            '41-interval10-producer', '42-interval10-reader', '43-interval10-finalise', '44-interval10-adopt',
        ))
        self.assertEqual(iv1_chain.step_interval('41-interval10-producer'), 10)
        self.assertEqual(iv1_chain.step_interval('40001-interval10000-producer'), 10000)
        self.assertEqual(iv1_chain.step_interval('40004-interval10000-adopt'), 10000)
        self.assertEqual(iv1_chain.step_interval('5-interval-overlap'), 1)

        # Folder & :04d width with natural growth beyond 9999
        self.assertEqual(iv1_chain.folder('run', 'root'), 'run-root')
        self.assertEqual(iv1_chain.folder('reader', 'interval'), 'reader-interval')
        self.assertEqual(iv1_chain.folder('run', 'interval2'), 'run-interval-0002')
        self.assertEqual(iv1_chain.folder('reader', 'interval9999'), 'reader-interval-9999')
        self.assertEqual(iv1_chain.folder('run', 'interval10000'), 'run-interval-10000')
        self.assertEqual([f'interval-{k:04d}' for k in (0, 1, 9999, 10000)], [
            'interval-0000', 'interval-0001', 'interval-9999', 'interval-10000',
        ])

        # check3_key preserves legacy IV1/IV2 names and extends cleanly for k >= 3
        self.assertEqual(iv1_chain.check3_key(1), 'check3')
        self.assertEqual(iv1_chain.check3_key(2), 'check3_interval2')
        self.assertEqual(iv1_chain.check3_key(3), 'check3_interval3')
        self.assertEqual(iv1_chain.check3_key(10), 'check3_interval10')

        # complete_adopted_intervals scales cleanly through IV10
        synthetic_11 = [
            {'step': s, 'exit': 0, 'status': iv1_chain.accepted(s), 'checkpoint': {'path': 'cp', 'sha256': '0' * 64}}
            for s in steps10
        ]
        self.assertEqual(iv1_chain.complete_adopted_intervals(synthetic_11), 11)
        self.assertEqual(iv1_chain.complete_adopted_intervals(synthetic_11[:-1]), 10)

        # Reject invalid n (<= 0, bool, float, str, None), invalid stages/steps, and mismatched bookings
        for bad_n in (0, -1, -7, True, False, 1.5, '3', None):
            with self.subTest(bad_n=bad_n):
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.chain_steps(bad_n)
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.booking_stages(bad_n)
        for bad_stage in ('interval0', 'interval1', 'interval02', 'interval+2', 'interval\u00b2', 2, None):
            with self.subTest(bad_stage=bad_stage):
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.folder('run', bad_stage)
        for bad_step in ('0-root-producer', '13-interval2-producer', '5-interval01-producer', 'bad'):
            with self.subTest(bad_step=bad_step):
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.step_interval(bad_step)

        # load_config validates bookings derived from shared ordering for n=3 and rejects invalid/missing bookings
        env3 = _build_home(self.root / 'cfg_n3', intervals=3)
        with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env3['check3_sha']):
            loaded3, _ = iv1_chain.load_config(env3['config_ref']['path'], env3['config_ref']['sha256'])
            self.assertEqual(loaded3['intervals'], 3)
            self.assertEqual(set(loaded3['bookings']), set(iv1_chain.booking_stages(3)))

            bad_cfg = copy.deepcopy(env3['config'])
            del bad_cfg['bookings']['reader-interval3']
            bad_ref = _write_json(self.root / 'bad_cfg_missing_booking.json', bad_cfg)
            with self.assertRaises(iv1_chain.ChainStop):
                iv1_chain.load_config(bad_ref['path'], bad_ref['sha256'])

            for bad_cfg_n in (0, -1, True, '3'):
                c_bad = copy.deepcopy(env3['config'])
                c_bad['intervals'] = bad_cfg_n
                r_bad = _write_json(self.root / f'bad_cfg_n_{type(bad_cfg_n).__name__}.json', c_bad)
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.load_config(r_bad['path'], r_bad['sha256'])

            # adopted_interval_one_sha256 requires intervals >= 2
            env1 = _build_home(self.root / 'cfg_adopted_1', intervals=1)
            c_ad1 = copy.deepcopy(env1['config'])
            c_ad1['adopted_interval_one_sha256'] = 'a' * 64
            r_ad1 = _write_json(self.root / 'bad_ad1.json', c_ad1)
            with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env1['check3_sha']):
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.load_config(r_ad1['path'], r_ad1['sha256'])

    def test_iv3_execution_parent_binding_check3_and_recovery(self):
        # 1) Run n=3 failing at 15-interval3-finalise, verify IV2->IV3 parent binding & distinct check3 keys
        env = _build_home(self.root / 'iv3_exec', intervals=3)
        rc, out_fail = _run_chain_inprocess(
            env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '15-interval3-finalise'},
        )
        self.assertEqual(rc, 1)
        self.assertEqual(out_fail['status'], 'STOPPED')
        j_fail_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_fail = json.loads(j_fail_path.read_bytes())
        self.assertEqual(j_fail['intervals'], 3)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_fail['steps']), 3)
        self.assertEqual([s['step'] for s in j_fail['steps'] if iv1_chain.passed_in(s)][-2:],
                         ['13-interval3-producer', '14-interval3-reader'])

        # Preflight checked all 4 stages with placeholder only; actual step 13 used adopted-interval-0002.json
        self.assertEqual(sorted(j_fail['preflight']['producers'], key=iv1_chain.stage_index),
                         ['root', 'interval', 'interval2', 'interval3'])
        self.assertTrue(j_fail['preflight']['producers']['interval2']['placeholder_seed'])
        self.assertTrue(j_fail['preflight']['producers']['interval3']['placeholder_seed'])

        adopted2_path = env['home'] / 'store' / 'adopted-interval-0002.json'
        adopted2_sha = _sha_file(adopted2_path)
        step12 = next(s for s in j_fail['steps'] if s['step'] == '12-interval2-adopt')
        step13 = next(s for s in j_fail['steps'] if s['step'] == '13-interval3-producer')
        self.assertEqual(step12['outputs'][str(adopted2_path)], adopted2_sha)
        self.assertIn('--interval', step13['argv'])
        self.assertEqual(step13['argv'][step13['argv'].index('--interval') + 1], '3')
        self.assertEqual(step13['argv'][step13['argv'].index('--parent-adopted-sha256') + 1], adopted2_sha)
        self.assertNotEqual(adopted2_sha, iv1_chain.PLACEHOLDER)
        runner3 = json.loads((env['home'] / 'store' / 'runner-record-interval-0003.json').read_bytes())
        self.assertEqual(runner3['parent_adopted_sha256'], adopted2_sha)

        # Distinct check3 keys in journal and distinct output directories
        for key in ('check3', 'check3_interval2', 'check3_interval3'):
            self.assertEqual(j_fail[key]['status'], 'RECORDED')
        self.assertTrue((env['home'] / 'outputs' / 'run-interval-0003' / 'run.json').is_file())
        self.assertTrue((env['home'] / 'outputs' / 'reader-interval-0003' / 'reopen.json').is_file())

        # 2) Recover cleanly at 15-interval3-finalise, reusing 1..14 and completing IV3 adoption
        staged, rc_rec, out_rec = _stage_and_run_inprocess(
            env, journal_path=j_fail_path, config_ref=env['config_ref'],
            earlier_pkg=env['pkg'], earliest_step='15-interval3-finalise',
        )
        self.assertEqual(rc_rec, 0, out_rec)
        self.assertEqual(out_rec['status'], 'PASS')
        self.assertEqual(staged['predicted_first_step'], '15-interval3-finalise')
        j_done = json.loads(Path(out_rec['journal']).read_bytes())
        self.assertEqual(j_done['resume']['rerun_from'], '15-interval3-finalise')
        self.assertEqual(len(j_done['resume']['reused']), 14)
        self.assertEqual(j_done['resume']['reused'][-2:], ['13-interval3-producer', '14-interval3-reader'])
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_done['steps']), 4)
        for key in ('check3', 'check3_interval2', 'check3_interval3'):
            self.assertEqual(j_done[key]['status'], 'RECORDED')
        cat, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat.entries), 4)

        # 3) Interrupted 13-interval3-producer recovery (outside stop with release record) resumes cleanly at step 13
        env_int = _build_home(self.root / 'iv3_int', intervals=3)
        rc_i, _ = _run_chain_inprocess(
            env_int['config_ref'], env_int, env_override={'TEST_CHAIN_FAIL_STEP': '13-interval3-producer'},
        )
        self.assertEqual(rc_i, 1)
        j_int_path = Path(env_int['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_int = json.loads(j_int_path.read_bytes())
        j_int['status'] = 'INTERRUPTED'
        j_int['unfinished_step'] = '13-interval3-producer'
        j_int['steps'][12].pop('exit', None)
        j_int['steps'][12].pop('end_utc', None)
        j_int['steps'][12].pop('outputs', None)
        j_int.pop('ended_utc', None)
        j_int_path.write_bytes((json.dumps(j_int, indent=1, sort_keys=True) + '\n').encode('utf-8'))
        rel_iv3 = _write_json(self.root / 'rel_iv3.json', {
            'schema': 'atlas.chain-release.r1', 'journal_sha256': _sha_file(j_int_path),
            'ticket': 'T-IV3', 'killed_utc': '2026-12-10T23:00:00Z', 'reason': 'iv3 producer interrupted',
        })
        staged_i, rc_ir, out_ir = _stage_and_run_inprocess(
            env_int, journal_path=j_int_path, config_ref=env_int['config_ref'],
            earlier_pkg=env_int['pkg'], earliest_step='13-interval3-producer',
            release_record=rel_iv3['path'], release_sha=rel_iv3['sha256'],
            live_procs=[{'p': os.getpid(), 'q': 0, 't': 1, 'c': 'python.exe'}],
        )
        self.assertEqual(rc_ir, 0, out_ir)
        self.assertEqual(staged_i['predicted_first_step'], '13-interval3-producer')
        j_ir = json.loads(Path(out_ir['journal']).read_bytes())
        self.assertEqual(j_ir['resume']['rerun_from'], '13-interval3-producer')
        self.assertEqual(j_ir['resume']['reused'], list(iv1_chain.chain_steps(2)))
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_ir['steps']), 4)

        # 4) Preserve adopted_interval_one_sha256 diagnostic entry for IV2 (k=2) from an adopted IV1 home
        env_ad = _build_home(self.root / 'iv2_from_adopted1', intervals=1)
        rc_ad1, _ = _run_chain_inprocess(env_ad['config_ref'], env_ad)
        self.assertEqual(rc_ad1, 0)
        adopted1_sha = _sha_file(env_ad['home'] / 'store' / 'adopted-interval-0001.json')
        cfg_ad2 = copy.deepcopy(env_ad['config'])
        cfg_ad2['intervals'] = 2
        cfg_ad2['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(2)}
        cfg_ad2['adopted_interval_one_sha256'] = adopted1_sha
        cfg_ad2['journal_directory'] = str(env_ad['home'] / 'attempts' / 'from_adopted1' / 'journal')
        cfg_ad2_ref = _write_json(self.root / 'cfg_ad2.json', cfg_ad2)
        rc_ad2, out_ad2 = _run_chain_inprocess(cfg_ad2_ref, env_ad)
        self.assertEqual(rc_ad2, 0, out_ad2)
        j_ad2 = json.loads(Path(out_ad2['journal']).read_bytes())
        self.assertEqual(j_ad2['adopted_interval_one_sha256'], adopted1_sha)
        self.assertEqual([s['step'] for s in j_ad2['steps']], list(iv1_chain.interval_steps(2)))
        self.assertEqual(j_ad2['check3_interval2']['status'], 'RECORDED')
        self.assertNotIn('check3', j_ad2)

    def test_iv3_mixed_rollback_newest_first_and_negative_controls(self):
        # 1) Complete a fresh n=3 run (Root, IV1, IV2, IV3 all adopted)
        env = _build_home(self.root / 'iv3_mixed', intervals=3)
        rc, out_full = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc, 0, out_full)
        self.assertEqual(out_full['status'], 'PASS')
        j_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j_full = json.loads(j_path.read_bytes())
        self._assert_terminal(j_path.parent, 'run_finished', out_full, j_full)
        for record in (out_full, j_full):
            self.assertNotIn('diagnostic_only', record)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_full['steps']), 4)
        old_adopted2_sha = _sha_file(env['home'] / 'store' / 'adopted-interval-0002.json')

        # 2) Extent-extension negative controls in chain_restart.stage_restart
        # 2a) Refuses extending a completed n=3 PASS run to n=4
        cfg4 = copy.deepcopy(env['config'])
        cfg4['intervals'] = 4
        cfg4['bookings']['interval4'] = {'bytes': 1024, 'basis': 'test'}
        cfg4['bookings']['reader-interval4'] = {'bytes': 1024, 'basis': 'test'}
        cfg4_ref = _write_json(self.root / 'cfg4_ext.json', cfg4)
        with _fast_chain_patches(env):
            refused_ext4 = chain_restart.stage_restart(
                source_journal=j_path,
                config_template=cfg4_ref['path'],
                package_root=env['pkg'],
                earliest_affected_step='13-interval3-producer',
                launch=False,
            )
        self.assertFalse(refused_ext4['ok'])
        self.assertEqual(refused_ext4['status'], 'REFUSED')
        self.assertIn('cannot extend PASS run beyond configured intervals=3', refused_ext4['reason'])

        # 2b) Refuses extending a completed n=1 PASS run (even without sibling CHAIN-CONFIG.json) to n=2/n=3
        env1 = _build_home(self.root / 'ext_n1', intervals=1)
        rc1, _ = _run_chain_inprocess(env1['config_ref'], env1)
        self.assertEqual(rc1, 0)
        j1_copy = Path(_write_json(
            self.root / 'j1_orphan.json',
            json.loads((Path(env1['config']['journal_directory']) / 'CHAIN-JOURNAL.json').read_bytes()),
        )['path'])
        cfg2_ext = copy.deepcopy(env1['config'])
        cfg2_ext['intervals'] = 2
        cfg2_ext['bookings']['interval2'] = {'bytes': 1024, 'basis': 'test'}
        cfg2_ext['bookings']['reader-interval2'] = {'bytes': 1024, 'basis': 'test'}
        cfg2_ext_ref = _write_json(self.root / 'cfg2_ext.json', cfg2_ext)
        with _fast_chain_patches(env1):
            refused_ext2 = chain_restart.stage_restart(
                source_journal=j1_copy,
                config_template=cfg2_ext_ref['path'],
                package_root=env1['pkg'],
                earliest_affected_step='5-interval-producer',
                launch=False,
            )
        self.assertFalse(refused_ext2['ok'])
        self.assertIn('cannot extend PASS run beyond configured intervals=1', refused_ext2['reason'])

        # 2c) Refuses when source journal recorded steps beyond template's intervals (n=3 journal, n=2 template)
        cfg2_shrink = copy.deepcopy(env['config'])
        cfg2_shrink['intervals'] = 2
        del cfg2_shrink['bookings']['interval3']
        del cfg2_shrink['bookings']['reader-interval3']
        cfg2_shrink_ref = _write_json(self.root / 'cfg2_shrink.json', cfg2_shrink)
        with _fast_chain_patches(env):
            refused_shrink = chain_restart.stage_restart(
                source_journal=j_path,
                config_template=cfg2_shrink_ref['path'],
                package_root=env['pkg'],
                earliest_affected_step='9-interval2-producer',
                launch=False,
            )
        self.assertFalse(refused_shrink['ok'])
        self.assertIn('beyond configured intervals=2', refused_shrink['reason'])

        # 2d) Stopped (STOPPED / PAUSED) run with configured intervals=2 refuses staging intervals=3
        env2_stop = _build_home(self.root / 'stop_n2', intervals=2)
        rc2_stop, _ = _run_chain_inprocess(
            env2_stop['config_ref'], env2_stop, env_override={'TEST_CHAIN_FAIL_STEP': '9-interval2-producer'},
        )
        self.assertEqual(rc2_stop, 1)
        j2_stop_path = Path(env2_stop['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        cfg3_ext = copy.deepcopy(env2_stop['config'])
        cfg3_ext['intervals'] = 3
        cfg3_ext['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        cfg3_ext_ref = _write_json(self.root / 'cfg3_ext_from_n2.json', cfg3_ext)
        for status_tag, extra_fields in (
            ('STOPPED', {}),
            ('PAUSED', {'pause': {
                'request': {'path': 'req.json', 'sha256': 'a' * 64},
                'reason': 'pause', 'before': '9-interval2-producer',
                'package_tree_sha256': json.loads(j2_stop_path.read_bytes())['pre_checks']['package']['tree_sha256'],
                'interpreter_tree_sha256': json.loads(j2_stop_path.read_bytes())['pre_checks']['interpreter']['tree_sha256'],
            }}),
        ):
            j_mod = json.loads(j2_stop_path.read_bytes())
            j_mod['status'] = status_tag
            j_mod.update(extra_fields)
            j_mod_path = Path(_write_json(self.root / f'j2_{status_tag.lower()}.json', j_mod)['path'])
            with _fast_chain_patches(env2_stop):
                refused_stop_ext = chain_restart.stage_restart(
                    source_journal=j_mod_path,
                    config_template=cfg3_ext_ref['path'],
                    package_root=env2_stop['pkg'],
                    earliest_affected_step='9-interval2-producer',
                    launch=False,
                )
            self.assertFalse(refused_stop_ext['ok'])
            self.assertEqual(refused_stop_ext['status'], 'REFUSED')
            self.assertIn(f'cannot extend {status_tag} run beyond configured intervals=2', refused_stop_ext['reason'])

        # 2e) Corrupt sibling CHAIN-CONFIG.json fails closed when earlier['intervals'] is absent
        j2_legacy_doc = json.loads(j2_stop_path.read_bytes())
        j2_legacy_doc.pop('intervals', None)
        j2_legacy_in_attempt = Path(env2_stop['config']['journal_directory']) / 'CHAIN-JOURNAL-LEGACY.json'
        _write_json(j2_legacy_in_attempt, j2_legacy_doc)
        sibling_cfg = j2_legacy_in_attempt.parent.parent / 'CHAIN-CONFIG.json'
        sibling_cfg.write_bytes(b'{corrupt json')
        try:
            with _fast_chain_patches(env2_stop):
                refused_corrupt = chain_restart.stage_restart(
                    source_journal=j2_legacy_in_attempt,
                    config_template=env2_stop['config_ref']['path'],
                    package_root=env2_stop['pkg'],
                    earliest_affected_step='9-interval2-producer',
                    launch=False,
                )
            self.assertFalse(refused_corrupt['ok'])
            self.assertEqual(refused_corrupt['status'], 'REFUSED')
            self.assertIn('unreadable or corrupt sibling config', refused_corrupt['reason'])
        finally:
            sibling_cfg.unlink(missing_ok=True)

        # Also verify pinned sibling CHAIN-CONFIG.json establishes extent when earlier['intervals'] is absent
        _write_json(sibling_cfg, env2_stop['config'])
        try:
            with _fast_chain_patches(env2_stop):
                refused_sib_ext = chain_restart.stage_restart(
                    source_journal=j2_legacy_in_attempt,
                    config_template=cfg3_ext_ref['path'],
                    package_root=env2_stop['pkg'],
                    earliest_affected_step='9-interval2-producer',
                    launch=False,
                )
            self.assertFalse(refused_sib_ext['ok'])
            self.assertIn('cannot extend STOPPED run beyond configured intervals=2', refused_sib_ext['reason'])
        finally:
            sibling_cfg.unlink(missing_ok=True)

        # 2f) Legacy journal without 'intervals' and without pinned sibling CHAIN-CONFIG.json refuses intervals > max_recorded
        j2_orphan_legacy = Path(_write_json(self.root / 'j2_orphan_legacy.json', j2_legacy_doc)['path'])
        with _fast_chain_patches(env2_stop):
            refused_missing_ext = chain_restart.stage_restart(
                source_journal=j2_orphan_legacy,
                config_template=cfg3_ext_ref['path'],
                package_root=env2_stop['pkg'],
                earliest_affected_step='9-interval2-producer',
                launch=False,
            )
        self.assertFalse(refused_missing_ext['ok'])
        self.assertEqual(refused_missing_ext['status'], 'REFUSED')
        self.assertIn("earlier['intervals']", refused_missing_ext['reason'])
        self.assertIn('CHAIN-CONFIG.json', refused_missing_ext['reason'])

        # 2g) Legacy journal without 'intervals' and without pinned sibling CHAIN-CONFIG.json stages cleanly for intervals <= max_recorded
        with _fast_chain_patches(env2_stop):
            staged_legacy_ok = chain_restart.stage_restart(
                source_journal=j2_orphan_legacy,
                config_template=env2_stop['config_ref']['path'],
                package_root=env2_stop['pkg'],
                earliest_affected_step='9-interval2-producer',
                launch=False,
            )
        self.assertTrue(staged_legacy_ok['ok'], staged_legacy_ok)
        self.assertEqual(staged_legacy_ok['status'], 'STAGED')
        self.assertEqual(staged_legacy_ok['predicted_first_step'], '9-interval2-producer')
        shutil.rmtree(Path(staged_legacy_ok['config']['path']).parent)

        # 3) Version bump -> non-producer rollback into adopted IV2/IV3 refused (both stage_restart and MixedRestart.plan)
        earlier_pkg = self.root / 'iv3_mixed_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg = _refresh_delivery_and_config(env, version='0.2.0', logic_tag='logic-v2')

        for bad_step in ('10-interval2-reader', '14-interval3-reader'):
            with _fast_chain_patches(env):
                refused_nonprod = chain_restart.stage_restart(
                    source_journal=j_path,
                    config_template=new_cfg['path'],
                    config_template_sha256=new_cfg['sha256'],
                    package_root=env['pkg'],
                    earlier_package_root=earlier_pkg,
                    earliest_affected_step=bad_step,
                    launch=False,
                )
            self.assertFalse(refused_nonprod['ok'])
            self.assertIn('must start at an interval producer', refused_nonprod['reason'])

        # Direct MixedRestart.plan refusal for non-producer step into adopted tail
        with _fast_chain_patches(env):
            direct_cfg_doc = copy.deepcopy(json.loads(Path(new_cfg['path']).read_bytes()))
            direct_cfg_doc['journal_directory'] = str(env['home'] / 'attempts' / 'direct_nonprod' / 'journal')
            direct_cfg_doc['resume_from'] = {'path': str(j_path), 'sha256': _sha_file(j_path)}
            direct_issue = copy.deepcopy(json.loads(Path(env['issue_ref']['path']).read_bytes()))
            direct_issue['protected_home_assignment'] = {
                'trees': iv1_chain.protected_trees(env['profile']),
                'exclusive_handback': 'test:10-interval2-reader',
            }
            direct_issue['package_change'] = chain_restart.prepare_package_change(
                package_root=env['pkg'],
                earlier_tree_sha256=j_full['pre_checks']['package']['tree_sha256'],
                earlier_profile=env['profile_ref'],
                earliest_affected_step='10-interval2-reader',
                staging_dir=self.root / 'direct_pkg_change',
                earlier_package_root=earlier_pkg,
            )
            direct_issue_ref = _write_json(self.root / 'direct_issue.json', direct_issue)
            direct_cfg_doc['issue_record'] = {**direct_issue_ref, 'grid_path': env['config']['issue_record']['grid_path']}
            direct_cfg_ref = _write_json(self.root / 'direct_cfg.json', direct_cfg_doc)
            direct_loaded, direct_sha = iv1_chain.load_config(direct_cfg_ref['path'], direct_cfg_ref['sha256'])
            adm, prof, sel = iv1_chain.load_home_owner(direct_loaded)
            home_adm = iv1_chain.DriverHomeAdmission(
                adm, prof['store_directory'], iv1_chain.ProtectedTransitionOwner(direct_loaded, prof),
            )
            c_obj = iv1_chain.Chain(direct_loaded, direct_sha, direct_cfg_ref['path'],
                                    home_admission=home_adm, checked_profile=(prof, sel))
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'must start at its interval producer'):
                iv1_chain.MixedRestart.plan(c_obj, '10-interval2-reader')

        # 4) Positive mixed rollback to 9-interval2-producer across adopted IV2 & IV3: archives IV3 then IV2 newest first
        staged, rc_mix, out_mix = _stage_and_run_inprocess(
            env, journal_path=j_path, config_ref=new_cfg, earlier_pkg=earlier_pkg,
            earliest_step='9-interval2-producer',
        )
        self.assertTrue(staged['ok'], staged)
        self.assertEqual(staged['predicted_first_step'], '9-interval2-producer')
        self.assertEqual(rc_mix, 0, out_mix)
        self.assertEqual(out_mix['status'], 'PASS')

        j_mix = json.loads(Path(out_mix['journal']).read_bytes())
        self.assertEqual(j_mix['resume']['rerun_from'], '9-interval2-producer')
        self.assertEqual(j_mix['resume']['reused'], list(iv1_chain.chain_steps(1)))
        parked_intervals = [row['interval'] for row in j_mix['resume']['mixed']['committed'] if row['action'] == 'park']
        self.assertEqual(parked_intervals, [3, 2])
        self.assertTrue((env['home'] / 'a1' / 'protected-0003').is_dir())
        self.assertTrue((env['home'] / 'a1' / 'protected-0002').is_dir())

        new_adopted2_sha = _sha_file(env['home'] / 'store' / 'adopted-interval-0002.json')
        self.assertNotEqual(new_adopted2_sha, old_adopted2_sha)
        step13_mix = next(s for s in j_mix['steps'] if s['step'] == '13-interval3-producer')
        self.assertEqual(step13_mix['argv'][step13_mix['argv'].index('--parent-adopted-sha256') + 1], new_adopted2_sha)
        for key in ('check3', 'check3_interval2', 'check3_interval3'):
            self.assertEqual(j_mix[key]['status'], 'RECORDED')
        cat_mix, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat_mix.entries), 4)

        # 5) A second update can redo a finished interval of that restarted run, and a third can go further back
        for n, (step, parked) in enumerate((('13-interval3-producer', [3]), ('9-interval2-producer', [3, 2])), start=3):
            previous = self.root / f'iv3_mixed_old{n}'
            shutil.copytree(env['pkg'], previous)
            cfg = _refresh_delivery_and_config(env, version=f'0.{n}.0', logic_tag=f'logic-v{n}')
            staged, rc_mix, out_mix = _stage_and_run_inprocess(
                env, journal_path=Path(out_mix['journal']), config_ref=cfg, earlier_pkg=previous, earliest_step=step)
            self.assertTrue(staged['ok'], staged)
            self.assertEqual((rc_mix, out_mix['status']), (0, 'PASS'), out_mix)
            again = json.loads(Path(out_mix['journal']).read_bytes())
            self.assertEqual(again['resume']['rerun_from'], step)
            self.assertEqual([row['interval'] for row in again['resume']['mixed']['committed'] if row['action'] == 'park'], parked)

    def _stage_cont_and_run_inprocess(
        self, env_data: dict, *, journal_path: Path, config_ref: dict, extend_to: int,
        earlier_pkg: Path | None = None, earliest_step: str | None = None,
        keeps=None, bookings=None, issue_record_path=None, env_override=None,
    ) -> tuple[dict, int, dict]:
        with _fast_chain_patches(env_data):
            staged = chain_restart.stage_continuation(
                source_journal=journal_path,
                config_template=config_ref['path'],
                config_template_sha256=config_ref['sha256'],
                package_root=env_data['pkg'],
                extend_to=extend_to,
                earlier_package_root=earlier_pkg,
                earliest_affected_step=earliest_step,
                keeps=keeps,
                bookings=bookings,
                issue_record_path=issue_record_path,
                launch=False,
            )
        if not staged['ok']:
            return staged, 1, {}
        rc, out = _run_chain_inprocess(staged['config'], env_data, env_override=env_override)
        return staged, rc, out

    def test_ivn_clean_pass_continuation_and_argv_parity(self):
        # 1) Argv parity: with the same home/profile/journal_dir, Chain(intervals=k) and
        #    Chain(intervals=n) generate byte-identical argv for all Steps 1..4*(k+1), and fresh runs for
        #    intervals=2 vs intervals=3 match on every command structure/booking/mode/interval token for Steps 1..12.
        env_p2 = _build_home(self.root / 'parity_2', intervals=2)
        cfg_p3 = copy.deepcopy(env_p2['config'])
        cfg_p3['intervals'] = 3
        cfg_p3['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        cfg_p3_ref = _write_json(self.root / 'cfg_parity_3.json', cfg_p3)
        with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env_p2['check3_sha']):
            l2, s2 = iv1_chain.load_config(env_p2['config_ref']['path'], env_p2['config_ref']['sha256'])
            l3, s3 = iv1_chain.load_config(cfg_p3_ref['path'], cfg_p3_ref['sha256'])
            _, prof2, sel2 = iv1_chain.load_home_owner(l2)
            c2 = iv1_chain.Chain(l2, s2, env_p2['config_ref']['path'], checked_profile=(prof2, sel2))
            c3 = iv1_chain.Chain(l3, s3, cfg_p3_ref['path'], checked_profile=(prof2, sel2))
        for k in range(3):
            mode = iv1_chain.stage_name(k)
            seed = ('1' * 64, '2' * 64) if k == 1 else None
            parent = '3' * 64 if k >= 2 else None
            self.assertEqual(c2.producer_argv(mode, seed, parent), c3.producer_argv(mode, seed, parent))
            self.assertEqual(c2.command('reader', mode), c3.command('reader', mode))
            self.assertEqual(c2.booking(mode), c3.booking(mode))
            self.assertEqual(c2.booking(f'reader-{mode}'), c3.booking(f'reader-{mode}'))

        rc_p2, out_p2 = _run_chain_inprocess(env_p2['config_ref'], env_p2)
        self.assertEqual(rc_p2, 0, out_p2)
        j_p2 = json.loads(Path(out_p2['journal']).read_bytes())

        env_p3 = _build_home(self.root / 'parity_3', intervals=3)
        rc_p3, out_p3 = _run_chain_inprocess(env_p3['config_ref'], env_p3)
        self.assertEqual(rc_p3, 0, out_p3)
        j_p3 = json.loads(Path(out_p3['journal']).read_bytes())

        sha_flags = {'--producer-receipt-sha256', '--reopen-receipt-sha256', '--guard-receipt-sha256',
                     '--guard-control-sha256', '--verdict-sha256', '--seed-receipt-sha256',
                     '--seed-store-sha256', '--parent-adopted-sha256'}

        def norm_argv(argv, pkg_dir, prof_path, prof_sha):
            words = iv1_chain.profile_words(list(argv), str(prof_path), prof_sha)
            assert words is not None
            if len(words) > 2 and words[1] == '-X' and words[2].startswith('pycache_prefix='):
                words[2] = 'pycache_prefix=<attempt>'
            out = []
            mask_next = False
            for w in words:
                if mask_next:
                    out.append('<sha256>')
                    mask_next = False
                else:
                    out.append(w.replace(str(pkg_dir), '<pkg>') if isinstance(w, str) else w)
                    if w in sha_flags:
                        mask_next = True
            return out

        for st2, st3 in zip(j_p2['steps'], j_p3['steps'][:12], strict=True):
            self.assertEqual(st2['step'], st3['step'])
            self.assertEqual(
                norm_argv(st2['argv'], env_p2['pkg'], env_p2['tmp'] / 'profile.json', env_p2['profile_ref']['sha256']),
                norm_argv(st3['argv'], env_p3['pkg'], env_p3['tmp'] / 'profile.json', env_p3['profile_ref']['sha256']),
            )

        # 2) 2 -> 3 clean PASS continuation on non-diagnostic AND diagnostic profiles:
        #    preserves 0..2 bookings via CLI --extend-to 3 --bookings-json, unbranded, real IV2->IV3 parent sha256!
        env2 = _build_home(self.root / 'cont_2_to_3', intervals=2, diagnostic=False)
        rc2, out2 = _run_chain_inprocess(env2['config_ref'], env2)
        self.assertEqual(rc2, 0, out2)
        self.assertEqual(out2['status'], 'PASS')
        for path in Path(out2['journal']).parent.glob('*.checkpoint.json'):     # a finished run needs only its last one
            if path.name != '12-interval2-adopt.checkpoint.json':
                path.unlink()
        j2_path = Path(out2['journal'])
        j2_sha = _sha_file(j2_path)
        adopted2_sha = _sha_file(env2['home'] / 'store' / 'adopted-interval-0002.json')

        # Supply IV2 config (stages 0..2 only) + --bookings-json for interval3 / reader-interval3 via CLI
        extra_bookings = {
            'interval3': {'bytes': 2048, 'basis': 'cli-iv3'},
            'reader-interval3': {'bytes': 1536, 'basis': 'cli-reader-iv3'},
        }
        code_cli, staged_cli = self._run_cli(
            '--source-journal', str(j2_path),
            '--config-template', env2['config_ref']['path'],
            '--package-root', str(env2['pkg']),
            '--extend-to', '3',
            '--bookings-json', json.dumps(extra_bookings),
            check3_sha=env2['check3_sha'],
            inprocess=True,
        )
        self.assertEqual(code_cli, 0, staged_cli)
        self.assertEqual(staged_cli['status'], 'STAGED')
        self.assertEqual(staged_cli['predicted_first_step'], '13-interval3-producer')
        staged_cfg = json.loads(Path(staged_cli['config']['path']).read_bytes())
        self.assertEqual(staged_cfg['intervals'], 3)
        self.assertEqual(staged_cfg['continuation'], {'source_intervals': 2})
        for st in iv1_chain.booking_stages(2):
            self.assertEqual(staged_cfg['bookings'][st], env2['config']['bookings'][st])
        self.assertEqual(staged_cfg['bookings']['interval3'], extra_bookings['interval3'])
        self.assertEqual(staged_cfg['bookings']['reader-interval3'], extra_bookings['reader-interval3'])

        rc23, out23 = _run_chain_inprocess(staged_cli['config'], env2)
        self.assertEqual(rc23, 0, out23)
        self.assertEqual(out23['status'], 'PASS')
        self.assertFalse((env2['home'] / iv1_chain.BRAND_FILE).exists())
        j23 = json.loads(Path(out23['journal']).read_bytes())
        self.assertNotIn('not_scientifically_permissible', j23)
        self.assertTrue(j23['resume']['brand_rule']['continuation_clean'])
        self.assertEqual(j23['resume']['reused'], list(iv1_chain.chain_steps(2)))
        self.assertEqual(j23['resume']['rerun_from'], '13-interval3-producer')
        self.assertEqual(j23['continued_from'], {
            'path': str(j2_path),
            'sha256': j2_sha,
            'status': 'PASS',
            'source_intervals': 2,
            'target_intervals': 3,
            'adopted_intervals': 3,
            'first_executed_step': '13-interval3-producer',
        })
        self.assertEqual(list(j23['preflight']['producers']), ['interval3'])
        step13 = next(s for s in j23['steps'] if s['step'] == '13-interval3-producer')
        self.assertEqual(step13['argv'][step13['argv'].index('--parent-adopted-sha256') + 1], adopted2_sha)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j23['steps']), 4)
        for key in ('check3', 'check3_interval2', 'check3_interval3'):
            self.assertEqual(j23[key]['status'], 'RECORDED')
        cat23, _ = _read_real_catalog(env2['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat23.entries), 4)

        # 3) 1 -> 2 clean PASS continuation: reuses Steps 1..8 (without mutating step 5 checkpoint/check3),
        #    unbranded, real IV1->IV2 --parent-adopted-sha256!
        env1 = _build_home(self.root / 'cont_1_to_2', intervals=1)
        rc1, out1 = _run_chain_inprocess(env1['config_ref'], env1)
        self.assertEqual(rc1, 0, out1)
        self.assertEqual(out1['status'], 'PASS')
        j1_path = Path(out1['journal'])
        j1 = json.loads(j1_path.read_bytes())
        adopted1_sha = _sha_file(env1['home'] / 'store' / 'adopted-interval-0001.json')

        staged12, rc12, out12 = self._stage_cont_and_run_inprocess(
            env1, journal_path=j1_path, config_ref=env1['config_ref'], extend_to=2,
            bookings={'interval2': {'bytes': 1024, 'basis': 'iv2'}, 'reader-interval2': {'bytes': 1024, 'basis': 'riv2'}},
        )
        self.assertTrue(staged12['ok'], staged12)
        self.assertEqual(rc12, 0, out12)
        self.assertEqual(out12['status'], 'PASS')
        self.assertFalse((env1['home'] / iv1_chain.BRAND_FILE).exists())
        j12 = json.loads(Path(out12['journal']).read_bytes())
        self.assertNotIn('not_scientifically_permissible', j12)
        self.assertEqual(j12['resume']['reused'], list(iv1_chain.chain_steps(1)))
        self.assertEqual(list(j12['preflight']['producers']), ['interval2'])
        self.assertEqual(j12['continued_from']['source_intervals'], 1)
        self.assertEqual(j12['continued_from']['target_intervals'], 2)
        self.assertEqual(j12['continued_from']['adopted_intervals'], 2)
        self.assertEqual(j12['continued_from']['first_executed_step'], '9-interval2-producer')
        self.assertEqual(j12['steps'][4]['checkpoint'], j1['steps'][4]['checkpoint'])
        self.assertNotIn('covers', j12['steps'][4]['checkpoint'])
        self.assertFalse((env1['home'] / 'outputs' / 'run-interval' / 'check3-received-r2.json').exists())
        step9 = next(s for s in j12['steps'] if s['step'] == '9-interval2-producer')
        self.assertEqual(step9['argv'][step9['argv'].index('--parent-adopted-sha256') + 1], adopted1_sha)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j12['steps']), 3)
        cat12, _ = _read_real_catalog(env1['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat12.entries), 3)

    def test_continuation_across_a_check3_reader_revision(self):
        """#124: IV1 received by reader A continues to IV2 under reader B only when A is an accepted earlier reader."""
        bookings = {'interval2': {'bytes': 1024, 'basis': 'iv2'}, 'reader-interval2': {'bytes': 1024, 'basis': 'riv2'}}
        for accepted in (True, False):
            with self.subTest(accepted=accepted):
                env = _build_home(self.root / f'reader_revision_{accepted}', intervals=1)
                rc1, out1 = _run_chain_inprocess(env['config_ref'], env)
                self.assertEqual(rc1, 0, out1)
                old_sha = env['check3_sha']
                reader_b = env['tmp'] / 'check3_reader_b.py'
                reader_b.write_bytes(Path(env['config']['check3']['reader']['path']).read_bytes()
                                     .replace(b"'heat_peak_tree_rss_bytes': 1024", b"'heat_peak_tree_rss_bytes': 1000"))
                cfg_b = copy.deepcopy(env['config'])
                cfg_b['check3']['reader'] = {'path': str(reader_b), 'sha256': _sha_file(reader_b)}
                env_b = {**env, 'check3_sha': cfg_b['check3']['reader']['sha256']}
                with mock.patch.object(iv1_chain, 'CHECK3_HISTORICAL_READER_SHAS',
                                       frozenset({old_sha} if accepted else ())):
                    staged, rc, out = self._stage_cont_and_run_inprocess(
                        env_b, journal_path=Path(out1['journal']), extend_to=2, bookings=bookings,
                        config_ref=_write_json(self.root / f'cfg_reader_b_{accepted}.json', cfg_b))
                self.assertTrue(staged['ok'], staged)
                if not accepted:
                    self.assertNotEqual(rc, 0, out)
                    self.assertIn('differs from the journaled record', out['stop'], out)
                    continue
                self.assertEqual(rc, 0, out)
                steps = {s['step']: s for s in json.loads(Path(out['journal']).read_bytes())['steps']}
                self.assertEqual(steps['5-interval-producer']['check3']['selection']['reader']['sha256'], old_sha)
                self.assertEqual(steps['5-interval-producer']['check3']['result']['measured']['heat_peak_tree_rss_bytes'], 1024)
                self.assertEqual(steps['9-interval2-producer']['check3']['selection']['reader']['sha256'],
                                 env_b['check3_sha'])

    def test_restart_carries_the_reader_a_continuation_received_with(self):
        """#126: a continuation staged before scripts were carried received IV2 under its own reader B; its restart
        carries B, and the IV2 receipt is bound to the continuation attempt that wrote it, not to IV1's attempt (A)."""
        env = _build_home(self.root / 'reader_carried', intervals=1)
        rc1, out1 = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc1, 0, out1)
        old_sha = env['check3_sha']
        reader_b = env['tmp'] / 'check3_reader_b.py'
        reader_b.write_bytes(Path(env['config']['check3']['reader']['path']).read_bytes()
                             .replace(b"'heat_peak_tree_rss_bytes': 1024", b"'heat_peak_tree_rss_bytes': 1000"))
        cfg_b = copy.deepcopy(env['config'])
        cfg_b['check3']['reader'] = {'path': str(reader_b), 'sha256': _sha_file(reader_b)}
        env_b = {**env, 'check3_sha': cfg_b['check3']['reader']['sha256']}
        bookings = {'interval2': {'bytes': 1024, 'basis': 'iv2'}, 'reader-interval2': {'bytes': 1024, 'basis': 'riv2'}}
        with mock.patch.object(iv1_chain, 'CHECK3_HISTORICAL_READER_SHAS', frozenset({old_sha})):
            with mock.patch.object(iv1_chain, 'carry_scripts', lambda config, *_: config):
                staged, rc, out = self._stage_cont_and_run_inprocess(
                    env_b, journal_path=Path(out1['journal']), extend_to=2, bookings=bookings,
                    config_ref=_write_json(self.root / 'cfg_reader_b_carried.json', cfg_b),
                    env_override={'TEST_CHAIN_FAIL_STEP': '11-interval2-finalise'})
            self.assertTrue(staged['ok'], staged)
            self.assertEqual((rc, out['status']), (1, 'STOPPED'), out)
            received = {s['step']: s for s in json.loads(Path(out['journal']).read_bytes())['steps']}['9-interval2-producer']
            self.assertEqual(received['check3']['selection']['reader']['path'], str(reader_b))
            with _fast_chain_patches(env_b):
                again = chain_restart.stage_restart(
                    source_journal=Path(out['journal']), config_template=staged['config']['path'],
                    config_template_sha256=staged['config']['sha256'], package_root=env['pkg'],
                    earliest_affected_step='11-interval2-finalise', launch=False)
            self.assertTrue(again['ok'], again)
            carried = json.loads(Path(again['config']['path']).read_bytes())['check3']['reader']['path']
            self.assertTrue(iv1_chain.inside(carried, env['home']) and not iv1_chain.same_path(carried, reader_b), carried)
            rc2, out2 = _run_chain_inprocess(again['config'], env_b)
            self.assertEqual((rc2, out2['status']), (0, 'PASS'), out2)
            # the reused IV2 receipt still reads as its attempt wrote it; its text was compared untouched
            reused = {s['step']: s for s in json.loads(Path(out2['journal']).read_bytes())['steps']}['9-interval2-producer']
            receipt = next(Path(p) for p in reused['outputs'] if Path(p).name.startswith('check3-received'))
            self.assertEqual(json.loads(receipt.read_bytes())['selection']['reader']['path'], str(reader_b))
            self.assertEqual(reused['check3']['selection']['reader']['path'], carried)

    def test_a_receipt_is_bound_to_the_attempt_that_wrote_it(self):
        """#126: the selection a reused receipt is held to is the earliest journal of the reuse lineage journaling that
        output's digest: a later attempt that received an older producer's step, not the producer."""
        pin, other = 'a' * 64, 'b' * 64
        receipt = Path('C:/save/outputs/run-interval/check3-received-r2.json')
        sel = lambda name: {'path': f'C:/tools/{name}.py', 'sha256': 'c' * 64}
        def node(selection, outputs, reused_from=None):
            step = {'step': 's', 'outputs': outputs, **({} if reused_from is None else {'reused_from': reused_from})}
            return {'steps': {'s': step}, 'doc': {'pre_checks': {'check3_selection': {'reader': selection}} if selection else {}}}
        lineage = {'1' * 64: node(sel('producer'), {'C:/save/outputs/run-interval/run.json': other}),
                   '2' * 64: node(sel('receiver'), {str(receipt): pin}, '1' * 64),
                   '3' * 64: node(sel('later'), {str(receipt): pin}, '2' * 64),
                   '4' * 64: node(None, {str(receipt): pin})}
        stub = types.SimpleNamespace(_reachable_node=lambda start, target: lineage[target])
        find = lambda source, digest=pin: iv1_chain.Chain._receipt_selection(stub, 's', {'reused_from': source}, receipt, digest)
        self.assertEqual(find('3' * 64), sel('receiver'))      # through a later reuse, to the attempt that wrote it
        self.assertEqual(find('2' * 64), sel('receiver'))
        self.assertIsNone(find('1' * 64))                      # the producer never journaled this receipt
        self.assertIsNone(find('3' * 64, other))               # another digest of the receipt
        self.assertIsNone(find('4' * 64))                      # its writer journaled no selection
        self.assertIsNone(find('3' * 64, None))

    def test_iv3_continuation_failure_recovered_by_stage_restart_from_emitted_files(self):
        env = _build_home(self.root / 'iv3_cont_recover', intervals=2)
        rc2, out2 = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc2, 0, out2)
        j2_path = Path(out2['journal'])

        cfg3_tmpl = copy.deepcopy(env['config'])
        cfg3_tmpl['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        cfg3_tmpl_ref = _write_json(self.root / 'cfg3_tmpl.json', cfg3_tmpl)

        # Fail mid-IV3 during 2 -> 3 continuation at 15-interval3-finalise
        cont_staged, rc_fail, out_fail = self._stage_cont_and_run_inprocess(
            env, journal_path=j2_path, config_ref=cfg3_tmpl_ref, extend_to=3,
            env_override={'TEST_CHAIN_FAIL_STEP': '15-interval3-finalise'},
        )
        self.assertTrue(cont_staged['ok'], cont_staged)
        self.assertEqual(rc_fail, 1)
        self.assertEqual(out_fail['status'], 'STOPPED')
        emitted_cfg = Path(cont_staged['config']['path'])
        emitted_journal = Path(out_fail['journal'])
        self.assertEqual(json.loads(emitted_cfg.read_bytes())['continuation'], {'source_intervals': 2})

        # Recover directly from the failed extension's actual emitted CHAIN-JOURNAL.json + CHAIN-CONFIG.json!
        with _fast_chain_patches(env):
            rec_staged = chain_restart.stage_restart(
                source_journal=emitted_journal,
                config_template=emitted_cfg,
                config_template_sha256=cont_staged['config']['sha256'],
                package_root=env['pkg'],
                earliest_affected_step='15-interval3-finalise',
                launch=False,
            )
        self.assertTrue(rec_staged['ok'], rec_staged)
        self.assertEqual(rec_staged['predicted_first_step'], '15-interval3-finalise')
        rec_cfg_doc = json.loads(Path(rec_staged['config']['path']).read_bytes())
        self.assertIs(rec_cfg_doc['continuation'], False)
        self.assertEqual(rec_cfg_doc['intervals'], 3)
        self.assertEqual(rec_cfg_doc['bookings'], json.loads(emitted_cfg.read_bytes())['bookings'])

        rc_rec, out_rec = _run_chain_inprocess(rec_staged['config'], env)
        self.assertEqual(rc_rec, 0, out_rec)
        self.assertEqual(out_rec['status'], 'PASS')
        j_rec = json.loads(Path(out_rec['journal']).read_bytes())
        self.assertEqual(j_rec['resume']['rerun_from'], '15-interval3-finalise')
        self.assertEqual(j_rec['resume']['reused'], list(iv1_chain.chain_steps(3)[:14]))
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_rec['steps']), 4)
        cat_rec, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat_rec.entries), 4)

        # Legacy continuation=True remains rejected by stage_restart even with intervals=1
        legacy_tmpl = copy.deepcopy(env['config'])
        legacy_tmpl['intervals'] = 1
        legacy_tmpl['continuation'] = True
        legacy_tmpl['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(1)}
        legacy_tmpl_ref = _write_json(self.root / 'legacy_cont_true_tmpl.json', legacy_tmpl)
        with _fast_chain_patches(env):
            refused_legacy = chain_restart.stage_restart(
                source_journal=j2_path,
                config_template=legacy_tmpl_ref['path'],
                package_root=env['pkg'],
                earliest_affected_step='5-interval-producer',
                launch=False,
            )
        self.assertFalse(refused_legacy['ok'])
        self.assertIn('continuation=true', refused_legacy['reason'])

    def test_reviewed_package_change_continuation_and_negative_controls(self):
        # 1) Positive reviewed package_change continuation (2 -> 3, version bump 0.1.0 -> 0.2.0 + logic-v2,
        #    earliest_affected_step='13-interval3-producer', keeps.queries=True)
        env = _build_home(self.root / 'pkg_cont', intervals=2)
        rc2, out2 = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc2, 0, out2)
        j2_path = Path(out2['journal'])

        earlier_pkg = self.root / 'pkg_cont_old'
        shutil.copytree(env['pkg'], earlier_pkg)
        new_cfg_ref = _refresh_delivery_and_config(
            env, version='0.2.0', logic_tag='logic-v2',
            extra_config={
                'intervals': 3,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)},
            },
        )
        staged, rc, out = self._stage_cont_and_run_inprocess(
            env, journal_path=j2_path, config_ref=new_cfg_ref, extend_to=3,
            earlier_pkg=earlier_pkg, earliest_step='13-interval3-producer',
            keeps={'queries': (True, 'queries unchanged')},
        )
        self.assertTrue(staged['ok'], staged)
        self.assertEqual(rc, 0, out)
        self.assertEqual(out['status'], 'PASS')
        j_done = json.loads(Path(out['journal']).read_bytes())
        self.assertIn('not_scientifically_permissible', j_done)
        self.assertEqual(j_done['not_scientifically_permissible']['reason'], 'resume-across-package-change')
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())
        self.assertEqual(j_done['resume']['reused'], list(iv1_chain.chain_steps(2)))
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_done['steps']), 4)

        # 2) Negative controls for package_change continuation (all on a clean IV2 PASS home)
        env_neg = _build_home(self.root / 'pkg_cont_neg', intervals=2)
        rc_n, out_n = _run_chain_inprocess(env_neg['config_ref'], env_neg)
        self.assertEqual(rc_n, 0, out_n)
        jn_path = Path(out_n['journal'])
        jn_sha = _sha_file(jn_path)
        earlier_neg = self.root / 'pkg_cont_neg_old'
        shutil.copytree(env_neg['pkg'], earlier_neg)
        cfg_n = _refresh_delivery_and_config(
            env_neg, logic_tag='logic-v2',
            extra_config={
                'intervals': 3,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)},
            },
        )

        # 2a) earliest_affected_step <= 12 refused in both stage_continuation and direct iv1_chain
        for bad_step in ('12-interval2-adopt', '9-interval2-producer', '5-interval-producer'):
            with _fast_chain_patches(env_neg):
                refused_step = chain_restart.stage_continuation(
                    source_journal=jn_path, config_template=cfg_n['path'],
                    package_root=env_neg['pkg'], extend_to=3,
                    earlier_package_root=earlier_neg, earliest_affected_step=bad_step,
                )
            self.assertFalse(refused_step['ok'])
            self.assertIn('adopted intervals', refused_step['reason'])

        direct_pkg_change = chain_restart.prepare_package_change(
            package_root=env_neg['pkg'],
            earlier_tree_sha256=json.loads(jn_path.read_bytes())['pre_checks']['package']['tree_sha256'],
            earlier_profile=env_neg['profile_ref'],
            earliest_affected_step='12-interval2-adopt',
            staging_dir=self.root / 'direct_bad_step_pc',
            earlier_package_root=earlier_neg,
        )
        # #91 Slice 2c: a record that leaves measurements out takes none on a continuation (and true is refused)
        direct_pkg_change.pop('keeps_measurements')
        direct_pkg_change.pop('keeps_measurements_reason')
        direct_issue = copy.deepcopy(json.loads(Path(env_neg['issue_ref']['path']).read_bytes()))
        direct_issue['package_change'] = direct_pkg_change
        direct_issue_ref = _write_json(self.root / 'direct_bad_step_issue.json', direct_issue)
        direct_cfg = copy.deepcopy(json.loads(Path(cfg_n['path']).read_bytes()))
        direct_cfg['journal_directory'] = str(env_neg['home'] / 'attempts' / 'direct_bad_step' / 'journal')
        direct_cfg['resume_from'] = {'path': str(jn_path), 'sha256': jn_sha}
        direct_cfg['continuation'] = {'source_intervals': 2}
        direct_cfg['issue_record'] = {**direct_issue_ref, 'grid_path': env_neg['config']['issue_record']['grid_path']}
        direct_cfg_ref = _write_json(self.root / 'direct_bad_step_cfg.json', direct_cfg)
        rc_d, out_d = _run_chain_inprocess(direct_cfg_ref, env_neg)
        self.assertEqual(rc_d, 1)
        self.assertEqual(out_d['status'], 'STOPPED')
        self.assertIn('adopted intervals', out_d['stop'])

        # 2b) keeps.measurements=True, unreviewed issue_record, non-diagnostic profile, reader_files_only=True refused
        with _fast_chain_patches(env_neg):
            refused_km = chain_restart.stage_continuation(
                source_journal=jn_path, config_template=cfg_n['path'],
                package_root=env_neg['pkg'], extend_to=3,
                earlier_package_root=earlier_neg, earliest_affected_step='13-interval3-producer',
                keeps={'measurements': (True, 'keep root measurements')},
            )
        self.assertFalse(refused_km['ok'])
        self.assertIn('measurements', refused_km['reason'])

        draft_issue = copy.deepcopy(json.loads(Path(env_neg['issue_ref']['path']).read_bytes()))
        draft_issue['status'] = 'DRAFT'
        draft_issue_ref = _write_json(self.root / 'draft_issue_cont.json', draft_issue)
        with _fast_chain_patches(env_neg):
            refused_unrev = chain_restart.stage_continuation(
                source_journal=jn_path, config_template=cfg_n['path'],
                package_root=env_neg['pkg'], extend_to=3,
                earlier_package_root=earlier_neg, earliest_affected_step='13-interval3-producer',
                issue_record_path=draft_issue_ref['path'],
            )
        self.assertFalse(refused_unrev['ok'])
        self.assertIn('REVIEWED', refused_unrev['reason'])

        # Direct iv1_chain refuses reader_files_only=True on package_change continuation
        rfo_pc = copy.deepcopy(direct_pkg_change)
        rfo_pc['earliest_affected_step'] = '13-interval3-producer'
        rfo_pc['reader_files_only'] = True
        rfo_issue = copy.deepcopy(json.loads(Path(env_neg['issue_ref']['path']).read_bytes()))
        rfo_issue['package_change'] = rfo_pc
        rfo_issue_ref = _write_json(self.root / 'rfo_cont_issue.json', rfo_issue)
        rfo_cfg = copy.deepcopy(direct_cfg)
        rfo_cfg['journal_directory'] = str(env_neg['home'] / 'attempts' / 'direct_rfo' / 'journal')
        rfo_cfg['issue_record'] = {**rfo_issue_ref, 'grid_path': env_neg['config']['issue_record']['grid_path']}
        rfo_cfg_ref = _write_json(self.root / 'rfo_cont_cfg.json', rfo_cfg)
        rc_rfo, out_rfo = _run_chain_inprocess(rfo_cfg_ref, env_neg)
        self.assertEqual(rc_rfo, 1)
        self.assertIn('reader_files_only', out_rfo['stop'])

        # 2c) Non-empty changed_admission_steps refused without branding home
        gate_file = env_neg['pkg'] / 'atlas_shared' / 'machine' / 'resources_gate.py'
        gate_file.parent.mkdir(parents=True, exist_ok=True)
        _write_lf(gate_file, '# synthetic admission change\n')
        _write_lf(env_neg['pkg'] / 'atlas_tectonics' / '_private' / 'integration' / 'fresh_interval_driver.py',
                  (earlier_neg / 'atlas_tectonics' / '_private' / 'integration' / 'fresh_interval_driver.py').read_text(encoding='utf-8'))
        cfg_adm = _refresh_delivery_and_config(
            env_neg,
            extra_config={
                'intervals': 3,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)},
            },
        )
        with _fast_chain_patches(env_neg):
            refused_adm = chain_restart.stage_continuation(
                source_journal=jn_path, config_template=cfg_adm['path'],
                package_root=env_neg['pkg'], extend_to=3,
                earlier_package_root=earlier_neg, earliest_affected_step='13-interval3-producer',
            )
        self.assertFalse(refused_adm['ok'])
        self.assertIn('admission', refused_adm['reason'])
        self.assertFalse((env_neg['home'] / iv1_chain.BRAND_FILE).exists())

        # 2d) Non-diagnostic profile with package_change refused
        env_nondiag = _build_home(self.root / 'pkg_cont_nondiag', intervals=2, diagnostic=False)
        rc_nd, out_nd = _run_chain_inprocess(env_nondiag['config_ref'], env_nondiag)
        self.assertEqual(rc_nd, 0, out_nd)
        earlier_nd = self.root / 'pkg_cont_nondiag_old'
        shutil.copytree(env_nondiag['pkg'], earlier_nd)
        cfg_nd = _refresh_delivery_and_config(
            env_nondiag, logic_tag='logic-v2',
            extra_config={
                'intervals': 3,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)},
            },
        )
        with _fast_chain_patches(env_nondiag):
            refused_nd = chain_restart.stage_continuation(
                source_journal=Path(out_nd['journal']), config_template=cfg_nd['path'],
                package_root=env_nondiag['pkg'], extend_to=3,
                earlier_package_root=earlier_nd, earliest_affected_step='13-interval3-producer',
            )
        self.assertFalse(refused_nd['ok'])
        self.assertIn('DIAGNOSTIC', refused_nd['reason'])

    def test_continuation_negative_controls_and_strict_reuse(self):
        # 1) Base completed IV2 PASS home + STOPPED home
        env = _build_home(self.root / 'cont_neg', intervals=2)
        rc2, out2 = _run_chain_inprocess(env['config_ref'], env)
        self.assertEqual(rc2, 0, out2)
        j2_path = Path(out2['journal'])
        j2 = json.loads(j2_path.read_bytes())
        j2_sha = _sha_file(j2_path)

        cfg3 = copy.deepcopy(env['config'])
        cfg3['intervals'] = 3
        cfg3['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        cfg3_ref = _write_json(self.root / 'neg_cfg3.json', cfg3)

        # 1a) load_config validation for continuation values & legacy True >= 2
        with mock.patch.object(iv1_chain, 'CHECK3_READER_SHA', env['check3_sha']):
            for bad_cont in (True, {'source_intervals': 0}, {'source_intervals': 3},
                             {'source_intervals': True}, {'source_intervals': 2, 'extra': 1}, {}, 'yes', 2):
                c_bad = copy.deepcopy(cfg3)
                c_bad['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
                c_bad['continuation'] = bad_cont
                r_bad = _write_json(self.root / f'bad_cont_{abs(hash(str(bad_cont)))}.json', c_bad)
                with self.assertRaises(iv1_chain.ChainStop):
                    iv1_chain.load_config(r_bad['path'], r_bad['sha256'])

        # 1b) target <= source refused in stage_continuation
        for bad_target in (2, 1, 0, True):
            with _fast_chain_patches(env):
                refused_t = chain_restart.stage_continuation(
                    source_journal=j2_path, config_template=cfg3_ref['path'],
                    package_root=env['pkg'], extend_to=bad_target,
                )
            self.assertFalse(refused_t['ok'])

        # 1c) Missing bookings for k+1..N refused; modifying preserved 0..k bookings refused
        with _fast_chain_patches(env):
            refused_missing_b = chain_restart.stage_continuation(
                source_journal=j2_path, config_template=env['config_ref']['path'],
                package_root=env['pkg'], extend_to=3,
            )
            self.assertFalse(refused_missing_b['ok'])
            self.assertIn('booking', refused_missing_b['reason'])

        # 1c') #145: a new stage's booking is the main process's highest peak in the save's own last interval, over
        # the attempts its journals record (this one's aside, and an earlier one's mixed restart, both written before
        # the save moved here); a neighbouring folder they do not name is never read. It replaces a template's
        # figure, and one named for this continuation replaces it
        def peaks(parent, tree):
            return {'sampled_peak_bytes': {'parent_rss': parent, 'process_tree_rss': tree}}
        guard, old = 'run-interval-0002/run.guard.json', self.root/'where-it-was'
        kept = {path: path.read_bytes() for path in (
            env['home']/'outputs'/guard, env['home']/'outputs/reader-interval-0002/reopen.guard.json')}
        for path, value in zip(kept, (peaks(3000, 90000), peaks(700, 800)), strict=True):
            _write_json(path, value)
        aside = _write_json(env['home']/'a2/attempt'/guard, peaks(4000, 60000))
        parked = _write_json(env['home']/'a3/trailing/attempt'/guard, peaks(5000, 60000))
        for stray in ('a1', 'a2-backup'):
            _write_json(env['home']/stray/'attempt'/guard, peaks(9000, 90000))
        (env['home']/'a4/attempt'/guard).parent.mkdir(parents=True)
        (env['home']/'a4/attempt'/guard).write_text('not a record')
        first = _write_json(env['home']/'attempts/one/journal/CHAIN-JOURNAL.json', {
            **j2, 'resume': {'mixed': {'archive': str(old/'a3')}}})
        profile = json.loads((env['tmp']/'profile.json').read_bytes())
        given = {'bytes': 4321, 'basis': 'given'}
        moved = {'aside': str(env['home']/'a2'), 'moved': True}
        both = {'leftovers': moved, 'from': {'path': first['path'], 'sha256': first['sha256']}}
        gone = {'leftovers': moved, 'from': {'path': str(old/'gone.json'), 'sha256': first['sha256']}}
        for template, override, resume, producer, source in (
                (env['config_ref'], None, both, 5000, parked), (cfg3_ref, None, both, 5000, parked),
                (cfg3_ref, None, gone, 4000, aside), (cfg3_ref, None, None, 3000, None),
                (cfg3_ref, {'interval3': given}, both, 4321, None)):
            with _fast_chain_patches(env):
                bookings = chain_restart._resolve_continuation_bookings(
                    {**j2, 'resume': resume}, j2_path, env['home'], profile, str(old),
                    json.loads(Path(template['path']).read_bytes()), override, 2, 3)
            self.assertEqual(bookings['reader-interval3']['bytes'], 700)
            self.assertEqual(bookings['interval3']['bytes'], producer)
            if source is not None:
                self.assertIn(source['path'], bookings['interval3']['basis'])
        for path, raw in kept.items():
            path.write_bytes(raw)
        for name in ('a1', 'a2', 'a2-backup', 'a3', 'a4', 'attempts/one'):
            shutil.rmtree(env['home']/name)

        with _fast_chain_patches(env):
            refused_mod_b = chain_restart.stage_continuation(
                source_journal=j2_path, config_template=cfg3_ref['path'],
                package_root=env['pkg'], extend_to=3,
                bookings={'root': {'bytes': 9999, 'basis': 'tampered'}},
            )
            self.assertFalse(refused_mod_b['ok'])
            self.assertIn('preserved stage', refused_mod_b['reason'])

        # 1d) Ordinary continuation: False extension refused directly in iv1_chain
        c_false_ext = copy.deepcopy(cfg3)
        c_false_ext['continuation'] = False
        c_false_ext['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
        c_false_ext['journal_directory'] = str(env['home'] / 'attempts' / 'false_ext' / 'journal')
        r_false_ext = _write_json(self.root / 'false_ext.json', c_false_ext)
        rc_fe, out_fe = _run_chain_inprocess(r_false_ext, env)
        self.assertEqual(rc_fe, 1)
        self.assertEqual(out_fe['status'], 'REFUSED')
        self.assertIn('cannot extend PASS run beyond configured intervals=2', out_fe['error'])

        # 1e) Non-PASS (STOPPED / PAUSED / COMPLETED_RECORDED) and unfinished_step / post_check_failure / overlap refused
        for label, mutator in (
            ('STOPPED', lambda doc: doc.update(status='STOPPED', stop='failed')),
            ('PAUSED', lambda doc: doc.update(status='PAUSED', pause={
                'request': {'path': 'req.json', 'sha256': 'a' * 64}, 'reason': 'pause', 'before': '9-interval2-producer',
                'package_tree_sha256': doc['pre_checks']['package']['tree_sha256'],
                'interpreter_tree_sha256': doc['pre_checks']['interpreter']['tree_sha256'],
            })),
            ('COMPLETED_RECORDED', lambda doc: doc.update(status='COMPLETED_RECORDED', recorded=[{'step': '1-root-producer'}])),
            ('unfinished_step', lambda doc: doc.update(unfinished_step='13-interval3-producer')),
            ('post_check_failure', lambda doc: doc.update(post_check_failure='bad')),
            ('overlap_step', lambda doc: doc['steps'].append({'step': '5-interval-overlap'})),
        ):
            j_bad = copy.deepcopy(j2)
            mutator(j_bad)
            j_bad_ref = _write_json(self.root / f'j_bad_{label}.json', j_bad)
            with _fast_chain_patches(env):
                ref_sc = chain_restart.stage_continuation(
                    source_journal=j_bad_ref['path'], config_template=cfg3_ref['path'],
                    package_root=env['pkg'], extend_to=3,
                )
            self.assertFalse(ref_sc['ok'], label)

            c_direct = copy.deepcopy(cfg3)
            c_direct['continuation'] = {'source_intervals': 2}
            c_direct['resume_from'] = j_bad_ref
            c_direct['journal_directory'] = str(env['home'] / 'attempts' / f'dir_bad_{label}' / 'journal')
            r_direct = _write_json(self.root / f'c_bad_{label}.json', c_direct)
            rc_db, out_db = _run_chain_inprocess(r_direct, env)
            self.assertEqual(rc_db, 1, label)
            self.assertIn(out_db['status'], ('REFUSED', 'STOPPED'))

        # 1f) Legacy PASS journal without 'intervals' & without sibling config works for k == max_recorded, refuses mismatch
        j2_legacy = copy.deepcopy(j2)
        j2_legacy.pop('intervals', None)
        j2_legacy_ref = _write_json(self.root / 'j2_legacy_orphan.json', j2_legacy)
        with _fast_chain_patches(env):
            ok_legacy = chain_restart.stage_continuation(
                source_journal=j2_legacy_ref['path'], config_template=cfg3_ref['path'],
                package_root=env['pkg'], extend_to=3,
            )
            self.assertTrue(ok_legacy['ok'], ok_legacy)
            shutil.rmtree(Path(ok_legacy['config']['path']).parent)

        c_bad_k = copy.deepcopy(cfg3)
        c_bad_k['continuation'] = {'source_intervals': 1}
        c_bad_k['resume_from'] = j2_legacy_ref
        c_bad_k['journal_directory'] = str(env['home'] / 'attempts' / 'bad_k_legacy' / 'journal')
        r_bad_k = _write_json(self.root / 'c_bad_k.json', c_bad_k)
        rc_bk, out_bk = _run_chain_inprocess(r_bad_k, env)
        self.assertEqual(rc_bk, 1)
        self.assertEqual(out_bk['status'], 'REFUSED')

        # 1g) Clean PASS continuation refuses uncheckpointed leftovers in attempt/store/queries BEFORE moving anything
        #     (including ordinary unowned attempt/run-interval-0003 and query leftovers even when keep_query_leftovers=True).
        unowned_iv3_dir = env['home'] / 'outputs' / 'run-interval-0003'
        unowned_iv3_dir.mkdir(parents=True, exist_ok=True)
        (unowned_iv3_dir / 'stray.txt').write_text('stray', encoding='utf-8')
        try:
            c_unowned = copy.deepcopy(cfg3)
            c_unowned['continuation'] = {'source_intervals': 2}
            c_unowned['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
            c_unowned['journal_directory'] = str(env['home'] / 'attempts' / 'unowned_iv3' / 'journal')
            r_unowned = _write_json(self.root / 'c_unowned_iv3.json', c_unowned)
            rc_uo, out_uo = _run_chain_inprocess(r_unowned, env)
            self.assertEqual(rc_uo, 1)
            self.assertEqual(out_uo['status'], 'STOPPED')
            self.assertIn('uncheckpointed leftovers in attempt', out_uo['stop'])
            self.assertTrue(unowned_iv3_dir.is_dir())
            self.assertTrue((unowned_iv3_dir / 'stray.txt').is_file())
            self.assertFalse((env['home'] / 'a1').exists())
        finally:
            shutil.rmtree(unowned_iv3_dir, ignore_errors=True)

        stray_query = env['home'] / 'queries' / 'stray.queries.log'
        stray_query.write_text('leftover', encoding='utf-8')
        try:
            c_q_stray = copy.deepcopy(cfg3)
            c_q_stray['continuation'] = {'source_intervals': 2}
            c_q_stray['keep_query_leftovers'] = True
            c_q_stray['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
            c_q_stray['journal_directory'] = str(env['home'] / 'attempts' / 'stray_q_cont' / 'journal')
            r_q_stray = _write_json(self.root / 'c_q_stray.json', c_q_stray)
            rc_qs, out_qs = _run_chain_inprocess(r_q_stray, env)
            self.assertEqual(rc_qs, 1)
            self.assertEqual(out_qs['status'], 'STOPPED')
            self.assertIn('uncheckpointed leftovers in queries', out_qs['stop'])
            self.assertTrue(stray_query.is_file())
            self.assertFalse((env['home'] / 'a1').exists())
        finally:
            stray_query.unlink(missing_ok=True)

        # Ordinary keep_query_leftovers resume (same-package failed producer) STILL keeps plain failed-producer query leftovers!
        env_ord_q = _build_home(self.root / 'ord_keep_q', intervals=1)
        rc_oq_pre, _ = _run_chain_inprocess(
            env_ord_q['config_ref'], env_ord_q, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'},
        )
        self.assertEqual(rc_oq_pre, 1)
        ord_q_file = env_ord_q['home'] / 'queries' / 'failed-producer.queries.log'
        ord_q_file.parent.mkdir(parents=True, exist_ok=True)
        ord_q_file.write_text('kept-across-same-pkg-resume', encoding='utf-8')
        cfg_ord_q = copy.deepcopy(env_ord_q['config'])
        cfg_ord_q['keep_query_leftovers'] = True
        cfg_ord_q['resume_from'] = {
            'path': str(Path(env_ord_q['config']['journal_directory']) / 'CHAIN-JOURNAL.json'),
            'sha256': _sha_file(Path(env_ord_q['config']['journal_directory']) / 'CHAIN-JOURNAL.json'),
        }
        cfg_ord_q['journal_directory'] = str(env_ord_q['home'] / 'attempts' / 'ord_resume_q' / 'journal')
        r_ord_q = _write_json(self.root / 'cfg_ord_q.json', cfg_ord_q)
        rc_ord_res, out_ord_res = _run_chain_inprocess(r_ord_q, env_ord_q)
        self.assertEqual(rc_ord_res, 0, out_ord_res)
        self.assertEqual(out_ord_res['status'], 'PASS')
        j_ord_res = json.loads(Path(out_ord_res['journal']).read_bytes())
        self.assertEqual(j_ord_res.get('kept_query_leftovers'), 1)
        self.assertTrue(ord_q_file.is_file())
        self.assertFalse((env_ord_q['home'] / 'a1' / 'queries').exists())

        # Disallowed leftover (OWNED file in queries/) with keep_query_leftovers=True refused before keep_queries_eligible!
        owned_in_queries = env['home'] / 'queries' / 'adopted-interval-0003.json'
        owned_in_queries.write_text('{}', encoding='utf-8')
        try:
            c_owned = copy.deepcopy(cfg3)
            c_owned['continuation'] = {'source_intervals': 2}
            c_owned['keep_query_leftovers'] = True
            c_owned['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
            c_owned['journal_directory'] = str(env['home'] / 'attempts' / 'owned_q' / 'journal')
            r_owned = _write_json(self.root / 'c_owned_q.json', c_owned)
            rc_oq, out_oq = _run_chain_inprocess(r_owned, env)
            self.assertEqual(rc_oq, 1)
            self.assertEqual(out_oq['status'], 'STOPPED')
            self.assertIn('adoption or verdict file', out_oq['stop'])
        finally:
            owned_in_queries.unlink(missing_ok=True)

        # 1h) Tampered/missing step 5 output inside 1..12 refused via stop_reuse (no fallback/rerun)
        step5_receipt = env['home'] / 'outputs' / 'run-interval' / 'run.json'
        step5_backup = step5_receipt.read_bytes()
        try:
            step5_receipt.write_bytes(b'{"tampered":true}')
            c_torn = copy.deepcopy(cfg3)
            c_torn['continuation'] = {'source_intervals': 2}
            c_torn['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
            c_torn['journal_directory'] = str(env['home'] / 'attempts' / 'torn_s5' / 'journal')
            r_torn = _write_json(self.root / 'c_torn.json', c_torn)
            rc_t, out_t = _run_chain_inprocess(r_torn, env)
            self.assertEqual(rc_t, 1)
            self.assertEqual(out_t['status'], 'STOPPED')
            self.assertIn('continuation refuses:', out_t['stop'])
        finally:
            step5_receipt.write_bytes(step5_backup)

        # 1i) Missing adopted output (adopted-interval-0002.json) refused by both stage_continuation and direct iv1_chain
        adopted2 = env['home'] / 'store' / 'adopted-interval-0002.json'
        adopted2_bytes = adopted2.read_bytes()
        try:
            adopted2.unlink()
            with _fast_chain_patches(env):
                ref_miss_ad = chain_restart.stage_continuation(
                    source_journal=j2_path, config_template=cfg3_ref['path'],
                    package_root=env['pkg'], extend_to=3,
                )
            self.assertFalse(ref_miss_ad['ok'])
            self.assertIn('adopted-interval-0002.json', ref_miss_ad['reason'])

            c_miss = copy.deepcopy(cfg3)
            c_miss['continuation'] = {'source_intervals': 2}
            c_miss['resume_from'] = {'path': str(j2_path), 'sha256': j2_sha}
            c_miss['journal_directory'] = str(env['home'] / 'attempts' / 'miss_ad2' / 'journal')
            r_miss = _write_json(self.root / 'c_miss_ad.json', c_miss)
            rc_m, out_m = _run_chain_inprocess(r_miss, env)
            self.assertEqual(rc_m, 1)
            self.assertEqual(out_m['status'], 'STOPPED')
            self.assertIn('continuation refuses:', out_m['stop'])
        finally:
            adopted2.write_bytes(adopted2_bytes)

        # 2) Same-package 2 -> 3 continuation of a heterogeneous 2-generation PASS journal carries brand and passes
        env_het = _build_home(self.root / 'cont_het', intervals=2)
        rc_h1, _ = _run_chain_inprocess(
            env_het['config_ref'], env_het, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'},
        )
        self.assertEqual(rc_h1, 1)
        jh1_path = Path(env_het['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        jh1_sha = _sha_file(jh1_path)
        jh1_exec = json.loads(jh1_path.read_bytes())['pre_checks']['execution_identity']['execution_identity']
        earlier_het = self.root / 'cont_het_old'
        shutil.copytree(env_het['pkg'], earlier_het)
        cfg_h2 = _refresh_delivery_and_config(
            env_het, version='0.2.0',
            extra_config={
                'intervals': 2,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(2)},
            },
        )
        _, rc_h2, out_h2 = _stage_and_run_inprocess(
            env_het, journal_path=jh1_path, config_ref=cfg_h2, earlier_pkg=earlier_het,
            earliest_step='5-interval-producer',
        )
        self.assertEqual(rc_h2, 0, out_h2)
        self.assertEqual(out_h2['status'], 'PASS')
        jh2_path = Path(out_h2['journal'])
        jh2_sha = _sha_file(jh2_path)

        cfg_h3 = copy.deepcopy(json.loads(Path(cfg_h2['path']).read_bytes()))
        cfg_h3['intervals'] = 3
        cfg_h3['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        cfg_h3_ref = _write_json(self.root / 'cfg_h3.json', cfg_h3)
        _, rc_h3, out_h3 = self._stage_cont_and_run_inprocess(
            env_het, journal_path=jh2_path, config_ref=cfg_h3_ref, extend_to=3,
        )
        self.assertEqual(rc_h3, 0, out_h3)
        self.assertEqual(out_h3['status'], 'PASS')
        j_h3 = json.loads(Path(out_h3['journal']).read_bytes())
        self.assertEqual(j_h3['not_scientifically_permissible']['reason'], 'carried-from-earlier-run')
        self.assertEqual(j_h3['retained_checks']['identity'], jh1_exec)
        self.assertEqual([s['producer_journal_sha256'] for s in j_h3['steps'][:4]], [jh1_sha] * 4)
        self.assertEqual([s['producer_journal_sha256'] for s in j_h3['steps'][4:12]], [jh2_sha] * 8)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j_h3['steps']), 4)

    def test_three_generation_heterogeneous_continuation_and_negative_controls(self):
        # 1) Build 2-generation heterogeneous PASS IV2 run: v1 (0.1.0) Steps 1..8 + v2 (0.2.0) Steps 9..12
        env = _build_home(self.root / 'het3', intervals=2)
        rc1, _ = _run_chain_inprocess(
            env['config_ref'], env, env_override={'TEST_CHAIN_FAIL_STEP': '9-interval2-producer'},
        )
        self.assertEqual(rc1, 1)
        j1_path = Path(env['config']['journal_directory']) / 'CHAIN-JOURNAL.json'
        j1_bytes = j1_path.read_bytes()
        j1 = json.loads(j1_bytes)
        j1_sha = _sha_bytes(j1_bytes)
        exec1 = j1['pre_checks']['execution_identity']['execution_identity']

        pkg_v1 = self.root / 'het3_pkg_v1'
        shutil.copytree(env['pkg'], pkg_v1)
        cfg_v2 = _refresh_delivery_and_config(
            env, version='0.2.0', logic_tag='logic-v2',
            extra_config={
                'intervals': 2,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(2)},
            },
        )
        cfg_v2_saved = copy.deepcopy(json.loads(Path(cfg_v2['path']).read_bytes()))
        _, rc2, out2 = _stage_and_run_inprocess(
            env, journal_path=j1_path, config_ref=cfg_v2, earlier_pkg=pkg_v1,
            earliest_step='9-interval2-producer',
        )
        self.assertEqual(rc2, 0, out2)
        self.assertEqual(out2['status'], 'PASS')
        j2_path = Path(out2['journal'])
        j2 = json.loads(j2_path.read_bytes())
        exec2 = j2['pre_checks']['execution_identity']['execution_identity']
        self.assertNotEqual(exec1, exec2)
        self.assertEqual([s['producer_journal_sha256'] for s in j2['steps'][:8]], [j1_sha] * 8)

        # Simulate a legacy pre-fix 2-gen journal (without producer_journal_sha256 on reused Steps 1..8)
        j2_legacy = copy.deepcopy(j2)
        for s in j2_legacy['steps'][:8]:
            s.pop('producer_journal_sha256', None)
        j2_legacy_ref = _write_json(j2_path.with_name('CHAIN-JOURNAL-LEGACY-HET2.json'), j2_legacy)
        j2_legacy_path = Path(j2_legacy_ref['path'])
        j2_legacy_sha = j2_legacy_ref['sha256']

        # 2) Continue legacy 2-generation PASS IV2 -> IV3 on v3 (0.3.0): 3-generation lineage v1 -> v2 -> v3
        pkg_v2 = self.root / 'het3_pkg_v2'
        shutil.copytree(env['pkg'], pkg_v2)
        cfg_v3 = _refresh_delivery_and_config(
            env, version='0.3.0', logic_tag='logic-v3',
            extra_config={
                'intervals': 3,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)},
            },
        )
        adopted2_sha = _sha_file(env['home'] / 'store' / 'adopted-interval-0002.json')
        staged3, rc3, out3 = self._stage_cont_and_run_inprocess(
            env, journal_path=j2_legacy_path, config_ref=cfg_v3, extend_to=3,
            earlier_pkg=pkg_v2, earliest_step='13-interval3-producer',
        )
        self.assertTrue(staged3['ok'], staged3)
        self.assertEqual(rc3, 0, out3)
        self.assertEqual(out3['status'], 'PASS')
        j3_path = Path(out3['journal'])
        j3 = json.loads(j3_path.read_bytes())
        j3_sha = _sha_file(j3_path)
        exec3 = j3['pre_checks']['execution_identity']['execution_identity']
        self.assertNotIn(exec3, (exec1, exec2))
        self.assertIn('not_scientifically_permissible', j3)
        self.assertEqual(j3['not_scientifically_permissible']['reason'], 'resume-across-package-change')
        self.assertEqual(j3['not_scientifically_permissible']['also'], 'carried-from-earlier-run')
        self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())
        self.assertEqual(j3['resume']['reused'], list(iv1_chain.chain_steps(2)))
        self.assertEqual([s['reused_from'] for s in j3['steps'][:12]], [j2_legacy_sha] * 12)
        self.assertEqual([s['producer_journal_sha256'] for s in j3['steps'][:8]], [j1_sha] * 8)
        self.assertEqual([s['producer_journal_sha256'] for s in j3['steps'][8:12]], [j2_legacy_sha] * 4)
        self.assertEqual(j3['retained_checks']['identity'], exec1)
        step13 = j3['steps'][12]
        self.assertEqual(step13['argv'][step13['argv'].index('--parent-adopted-sha256') + 1], adopted2_sha)
        iv3_run = json.loads((env['home'] / 'outputs' / 'run-interval-0003' / 'run.json').read_bytes())
        self.assertEqual(iv3_run['identities']['runtime_identity'], exec3)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j3['steps']), 4)
        cat3, _ = _read_real_catalog(env['home'] / 'store' / 'interval-catalog.json')
        self.assertEqual(len(cat3.entries), 4)

        # 3) Same-package 3 -> 4 continuation on v3 (package_change is None, yet Steps 5 & 9 come from v1 & v2 -> P-6!)
        cfg_v3_iv4 = copy.deepcopy(json.loads(Path(cfg_v3['path']).read_bytes()))
        cfg_v3_iv4['intervals'] = 4
        cfg_v3_iv4['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(4)}
        cfg_v3_iv4_ref = _write_json(self.root / 'cfg_v3_iv4.json', cfg_v3_iv4)
        staged4, rc4, out4 = self._stage_cont_and_run_inprocess(
            env, journal_path=j3_path, config_ref=cfg_v3_iv4_ref, extend_to=4,
        )
        self.assertTrue(staged4['ok'], staged4)
        self.assertEqual(rc4, 0, out4)
        self.assertEqual(out4['status'], 'PASS')
        j4 = json.loads(Path(out4['journal']).read_bytes())
        self.assertEqual(j4['not_scientifically_permissible']['reason'], 'carried-from-earlier-run')
        self.assertEqual([s['producer_journal_sha256'] for s in j4['steps'][:8]], [j1_sha] * 8)
        self.assertEqual([s['producer_journal_sha256'] for s in j4['steps'][8:12]], [j2_legacy_sha] * 4)
        self.assertEqual([s['producer_journal_sha256'] for s in j4['steps'][12:16]], [j3_sha] * 4)
        self.assertEqual(j4['retained_checks']['identity'], exec1)
        self.assertEqual(iv1_chain.complete_adopted_intervals(j4['steps']), 5)

        # 4) MixedRestart.expected_proof resolves 3 distinct generations (v0 origin, v1 prior, v2 current)
        with _fast_chain_patches(env):
            cfg_mix_doc = copy.deepcopy(json.loads(Path(cfg_v3['path']).read_bytes()))
            cfg_mix_doc['intervals'] = 3
            cfg_mix_doc['resume_from'] = {'path': str(j3_path), 'sha256': j3_sha}
            cfg_mix_doc['journal_directory'] = str(env['home'] / 'attempts' / 'mix_proof_probe' / 'journal')
            cfg_mix_ref = _write_json(self.root / 'cfg_mix_probe.json', cfg_mix_doc)
            loaded_m, sha_m = iv1_chain.load_config(cfg_mix_ref['path'], cfg_mix_ref['sha256'])
            _, prof_m, sel_m = iv1_chain.load_home_owner(loaded_m)
            c_m = iv1_chain.Chain(loaded_m, sha_m, cfg_mix_ref['path'], checked_profile=(prof_m, sel_m))
            mix_obj = iv1_chain.MixedRestart(
                c_m, env['home'] / 'aside_unused', {}, [], {'path': str(j1_path), 'sha256': j1_sha}, j1,
            )
            self.assertEqual(mix_obj.expected_proof('1-root-producer', j3['steps'][0], j3_sha)['execution_identity'], exec1)
            self.assertEqual(mix_obj.expected_proof('9-interval2-producer', j3['steps'][8], j3_sha)['runtime_identity'], exec2)
            self.assertEqual(mix_obj.expected_proof('13-interval3-producer', j3['steps'][12], j3_sha)['runtime_identity'], exec3)
            # Memoization: repeat lookups and retained_checks() copied-entry lookups avoid re-traversing lineage,
            # while mutated outputs or producer pins are never aliased to a cached entry.
            reach_calls = 0
            orig_reachable = c_m._reachable_node

            def _counting_reachable(start_sha, target_sha):
                nonlocal reach_calls
                reach_calls += 1
                return orig_reachable(start_sha, target_sha)

            c_m._reachable_node = _counting_reachable
            try:
                self.assertEqual(mix_obj.expected_proof('1-root-producer', j3['steps'][0], j3_sha)['execution_identity'], exec1)
                self.assertEqual(reach_calls, 0)
                copied_step1 = copy.deepcopy(j3['steps'][0])
                copied_step1['reused_from'] = j3_sha
                copied_step1['producer_journal_sha256'] = j1_sha
                self.assertEqual(c_m.expected_proof('1-root-producer', copied_step1, j3_sha)['execution_identity'], exec1)
                self.assertEqual(reach_calls, 0)
                self.assertEqual(c_m.expected_proof('1-root-producer', copied_step1, j3_sha)['execution_identity'], exec1)
                self.assertEqual(reach_calls, 0)
                poisoned_out = copy.deepcopy(copied_step1)
                first_out_key = next(iter(poisoned_out['outputs']))
                poisoned_out['outputs'][first_out_key] = '0' * 64
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'reused outputs differ'):
                    c_m.expected_proof('1-root-producer', poisoned_out, j3_sha)
                poisoned_pin = copy.deepcopy(copied_step1)
                poisoned_pin['producer_journal_sha256'] = j2_legacy_sha
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'did not produce this step'):
                    c_m.expected_proof('1-root-producer', poisoned_pin, j3_sha)
            finally:
                c_m._reachable_node = orig_reachable

        # 5) Negative controls on 3-gen continuation (all fail closed STOPPED without launching)
        def _run_direct_cont(source_path, source_sha, tag, *, config_doc=None, issue_doc=None):
            c_doc = copy.deepcopy(config_doc or cfg_v3_iv4)
            c_doc['continuation'] = {'source_intervals': 3}
            c_doc['resume_from'] = {'path': str(source_path), 'sha256': source_sha}
            c_doc['journal_directory'] = str(env['home'] / 'attempts' / f'neg_{tag}' / 'journal')
            if issue_doc is not None:
                i_ref = _write_json(self.root / f'neg_issue_{tag}.json', issue_doc)
                c_doc['issue_record'] = {**i_ref, 'grid_path': env['config']['issue_record']['grid_path']}
            # frozen as every tool freezes one (#126): the earlier generations' reader is the carried one
            iv1_chain.carry_scripts(c_doc, Path(c_doc['journal_directory']).parent / 'carried-scripts', env['home'])
            c_ref = _write_json(self.root / f'neg_cfg_{tag}.json', c_doc)
            return _run_chain_inprocess(c_ref, env)

        # 5a) Unknown / malformed / lying producer_journal_sha256 fails closed
        for label, expected_msg, mutator in (
            ('unknown_prod', 'not an ancestor', lambda doc: doc['steps'][0].__setitem__('producer_journal_sha256', 'f' * 64)),
            ('bad_prod_sha', 'invalid producer_journal_sha256', lambda doc: doc['steps'][0].__setitem__('producer_journal_sha256', 'bad-sha')),
            ('lying_prod', 'did not produce this step', lambda doc: doc['steps'][0].__setitem__('producer_journal_sha256', j2_legacy_sha)),
            ('prod_without_reused', 'requires a valid reused_from pin', lambda doc: doc['steps'][12].__setitem__('producer_journal_sha256', j3_sha)),
            ('missing_step_in_prod', 'did not produce this step', lambda doc: doc['steps'][9].__setitem__('producer_journal_sha256', j1_sha)),
            ('lying_prod_iv2', 'did not produce this step', lambda doc: doc['steps'][8].__setitem__('producer_journal_sha256', j1_sha)),
        ):
            j_bad = copy.deepcopy(j3)
            mutator(j_bad)
            j_bad_ref = _write_json(j3_path.with_name(f'j_bad_{label}.json'), j_bad)
            rc_b, out_b = _run_direct_cont(j_bad_ref['path'], j_bad_ref['sha256'], label)
            self.assertEqual(rc_b, 1, (label, out_b))
            self.assertEqual(out_b['status'], 'STOPPED', (label, out_b))
            self.assertIn(expected_msg, out_b['stop'], (label, out_b))

        # 5b) Unbranded heterogeneous lineage (not_scientifically_permissible stripped from J3) fails closed
        #     under BOTH same-package continuation (v3 -> v3) AND package_change continuation (v3 -> v4)
        j3_unbranded = copy.deepcopy(j3)
        j3_unbranded.pop('not_scientifically_permissible', None)
        j3_unbranded_ref = _write_json(j3_path.with_name('j3_unbranded.json'), j3_unbranded)
        brand_file = env['home'] / iv1_chain.BRAND_FILE
        brand_backup = brand_file.read_bytes()
        try:
            brand_file.unlink()
            rc_ub, out_ub = _run_direct_cont(j3_unbranded_ref['path'], j3_unbranded_ref['sha256'], 'unbranded_same')
            self.assertEqual(rc_ub, 1, out_ub)
            self.assertEqual(out_ub['status'], 'STOPPED')
            self.assertIn('unbranded lineage', out_ub['stop'])
        finally:
            brand_file.write_bytes(brand_backup)

        # Also test unbranded J3 with package_change v3 -> v4 (must still fail closed even though v4 would brand itself!)
        pkg_v3 = self.root / 'het3_pkg_v3'
        shutil.copytree(env['pkg'], pkg_v3)
        cfg_v4 = _refresh_delivery_and_config(
            env, version='0.4.0', logic_tag='logic-v4',
            extra_config={
                'intervals': 4,
                'bookings': {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(4)},
            },
        )
        cfg_v4_doc = json.loads(Path(cfg_v4['path']).read_bytes())
        pc_v4 = chain_restart.prepare_package_change(
            package_root=env['pkg'],
            earlier_tree_sha256=j3['pre_checks']['package']['tree_sha256'],
            earlier_profile=env['profile_ref'],
            earliest_affected_step='17-interval4-producer',
            staging_dir=self.root / 'pc_v4',
            earlier_package_root=pkg_v3,
            reader_files_only=False,
        )
        pc_v4.pop('keeps_measurements', None)
        pc_v4.pop('keeps_measurements_reason', None)
        issue_v4 = copy.deepcopy(json.loads(Path(env['issue_ref']['path']).read_bytes()))
        issue_v4['package_change'] = pc_v4
        try:
            brand_file.unlink()
            rc_ub4, out_ub4 = _run_direct_cont(
                j3_unbranded_ref['path'], j3_unbranded_ref['sha256'], 'unbranded_v4',
                config_doc=cfg_v4_doc, issue_doc=issue_v4,
            )
            self.assertEqual(rc_ub4, 1, out_ub4)
            self.assertEqual(out_ub4['status'], 'STOPPED')
            self.assertIn('unbranded lineage', out_ub4['stop'])
        finally:
            brand_file.write_bytes(brand_backup)
            # Restore pkg_v3 files so remaining checks use v3 consistently
            shutil.rmtree(env['pkg'])
            shutil.copytree(pkg_v3, env['pkg'])

        # 5c) Tampered / missing ancestor journal on disk fails closed
        try:
            j1_path.write_bytes(b'{"tampered":true}\n')
            rc_tj, out_tj = _run_direct_cont(j3_path, j3_sha, 'tampered_j1')
            self.assertEqual(rc_tj, 1, out_tj)
            self.assertEqual(out_tj['status'], 'STOPPED')
            self.assertIn('differs from its pin', out_tj['stop'])

            j1_path.unlink()
            rc_mj, out_mj = _run_direct_cont(j3_path, j3_sha, 'missing_j1')
            self.assertEqual(rc_mj, 1, out_mj)
            self.assertEqual(out_mj['status'], 'STOPPED')
            self.assertIn('missing ancestor journal', out_mj['stop'])
        finally:
            j1_path.write_bytes(j1_bytes)

        # 5d) Tampered runtime_identity inside an ancestor receipt (re-pinned in J1 & J2 & J3) fails closed in retained_checks()
        iv1_runner = env['home'] / 'store' / 'runner-record-interval-0001.json'
        iv1_orig = iv1_runner.read_bytes()
        try:
            bad_rec = json.loads(iv1_orig)
            bad_rec['runtime_identity'] = exec2
            bad_rec_raw = json.dumps(bad_rec, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')
            iv1_runner.write_bytes(bad_rec_raw)
            bad_rec_sha = _sha_bytes(bad_rec_raw)
            j1_tampered = copy.deepcopy(j1)
            j1_tampered['steps'][4]['outputs'][str(iv1_runner)] = bad_rec_sha
            j1_t_ref = _write_json(j1_path.with_name('j1_t_rec.json'), j1_tampered)
            j2_tampered = copy.deepcopy(j2)
            j2_tampered['resume']['from'] = j1_t_ref
            for idx in range(8):
                j2_tampered['steps'][idx]['reused_from'] = j1_t_ref['sha256']
                j2_tampered['steps'][idx]['producer_journal_sha256'] = j1_t_ref['sha256']
            j2_tampered['steps'][4]['outputs'][str(iv1_runner)] = bad_rec_sha
            j2_t_ref = _write_json(j2_path.with_name('j2_t_rec.json'), j2_tampered)
            j3_tampered = copy.deepcopy(j3)
            j3_tampered['resume']['from'] = j2_t_ref
            for idx in range(8):
                j3_tampered['steps'][idx]['reused_from'] = j2_t_ref['sha256']
                j3_tampered['steps'][idx]['producer_journal_sha256'] = j1_t_ref['sha256']
            for idx in range(8, 12):
                j3_tampered['steps'][idx]['reused_from'] = j2_t_ref['sha256']
                j3_tampered['steps'][idx]['producer_journal_sha256'] = j2_t_ref['sha256']
            j3_tampered['steps'][4]['outputs'][str(iv1_runner)] = bad_rec_sha
            j3_t_ref = _write_json(j3_path.with_name('j3_t_rec.json'), j3_tampered)
            rc_tr, out_tr = _run_direct_cont(j3_t_ref['path'], j3_t_ref['sha256'], 'tampered_receipt_id')
            self.assertEqual(rc_tr, 1, out_tr)
            self.assertEqual(out_tr['status'], 'STOPPED')
            self.assertIn('runtime_identity differs from its producer proof', out_tr['stop'])
        finally:
            iv1_runner.write_bytes(iv1_orig)

        # 5e) Relative '..' / junction reused_from ancestor paths fail closed (even if p_sha is in lineage),
        #     while clean external-home ordinary absolute paths are allowed for --target-home continuations
        rel_j1_ref = {'path': '../' + j1_path.parent.parent.name + '/journal/CHAIN-JOURNAL.json', 'sha256': j1_sha}
        j2_rel = copy.deepcopy(j2_legacy)
        j2_rel['resume']['from'] = rel_j1_ref
        j2_rel_ref = _write_json(j2_path.with_name('j2_relative_dotdot_from.json'), j2_rel)
        j3_rel = copy.deepcopy(j3)
        j3_rel['resume']['from'] = j2_rel_ref
        for idx in range(12):
            j3_rel['steps'][idx]['reused_from'] = j2_rel_ref['sha256']
        j3_rel_ref = _write_json(j3_path.with_name('j3_relative_dotdot_from.json'), j3_rel)
        rc_rel, out_rel = _run_direct_cont(j3_rel_ref['path'], j3_rel_ref['sha256'], 'relative_dotdot_from')
        self.assertEqual(rc_rel, 1, out_rel)
        self.assertEqual(out_rel['status'], 'STOPPED', out_rel)
        self.assertIn('must be absolute', out_rel['stop'], out_rel)

        junc_dir = env['home'] / 'attempts' / 'junc_ancestor'
        junc_created = False
        try:
            if os.name == 'nt':
                import _winapi
                _winapi.CreateJunction(str(j1_path.parent), str(junc_dir))
                junc_created = True
            else:
                os.symlink(j1_path.parent, junc_dir)
                junc_created = True
            junc_ref = {'path': str(junc_dir / j1_path.name), 'sha256': j1_sha}
            j2_junc = copy.deepcopy(j2_legacy)
            j2_junc['resume']['from'] = junc_ref
            j2_junc_ref = _write_json(j2_path.with_name('j2_junc_from.json'), j2_junc)
            j3_junc = copy.deepcopy(j3)
            j3_junc['resume']['from'] = j2_junc_ref
            for idx in range(12):
                j3_junc['steps'][idx]['reused_from'] = j2_junc_ref['sha256']
            j3_junc_ref = _write_json(j3_path.with_name('j3_junc_from.json'), j3_junc)
            rc_jc, out_jc = _run_direct_cont(j3_junc_ref['path'], j3_junc_ref['sha256'], 'junc_from')
            self.assertEqual(rc_jc, 1, out_jc)
            self.assertEqual(out_jc['status'], 'STOPPED')
            self.assertIn('reparse point' if os.name == 'nt' else 'not regular', out_jc['stop'])

            # Even when j1_sha is already seeded in lineage (via MixedRestart.origin), relative/junction paths fail closed,
            # whereas a clean absolute external-home ancestor path (as under --target-home) resolves validly.
            with _fast_chain_patches(env):
                for label, bad_from, expect_msg in (
                    ('cached_relative', rel_j1_ref, 'must be absolute'),
                    ('cached_junction', junc_ref, 'reparse point' if os.name == 'nt' else 'not regular'),
                ):
                    j2_c = copy.deepcopy(j2_legacy)
                    j2_c['resume']['from'] = bad_from
                    j2_c_ref = _write_json(j2_path.with_name(f'j2_{label}.json'), j2_c)
                    j3_c = copy.deepcopy(j3)
                    j3_c['resume']['from'] = j2_c_ref
                    for idx in range(12):
                        j3_c['steps'][idx]['reused_from'] = j2_c_ref['sha256']
                    j3_c_ref = _write_json(j3_path.with_name(f'j3_{label}.json'), j3_c)
                    c_doc_c = copy.deepcopy(cfg_mix_doc)
                    c_doc_c['resume_from'] = j3_c_ref
                    c_doc_c['journal_directory'] = str(env['home'] / 'attempts' / f'neg_{label}' / 'journal')
                    c_ref_c = _write_json(self.root / f'neg_{label}.json', c_doc_c)
                    loaded_c, sha_c = iv1_chain.load_config(c_ref_c['path'], c_ref_c['sha256'])
                    _, prof_c, sel_c = iv1_chain.load_home_owner(loaded_c)
                    c_obj_c = iv1_chain.Chain(loaded_c, sha_c, c_ref_c['path'], checked_profile=(prof_c, sel_c))
                    mix_c = iv1_chain.MixedRestart(
                        c_obj_c, env['home'] / 'aside_unused', {}, [], {'path': str(j1_path), 'sha256': j1_sha}, j1,
                    )
                    c_obj_c.mixed_restart = mix_c
                    with self.assertRaisesRegex(iv1_chain.ChainStop, expect_msg):
                        mix_c.expected_proof('1-root-producer', j3_c['steps'][0], j3_c_ref['sha256'])

                j1_ext = copy.deepcopy(j1)
                j1_ext['ext_home'] = True
                outside_j1_ext = _write_json(self.root / 'outside_j1_ext.json', j1_ext)
                j2_ext = copy.deepcopy(j2_legacy)
                j2_ext['resume']['from'] = outside_j1_ext
                for idx in range(8):
                    j2_ext['steps'][idx]['reused_from'] = outside_j1_ext['sha256']
                j2_ext_ref = _write_json(j2_path.with_name('j2_ext_home.json'), j2_ext)
                j3_ext = copy.deepcopy(j3)
                j3_ext['resume']['from'] = j2_ext_ref
                for idx in range(8):
                    j3_ext['steps'][idx]['reused_from'] = j2_ext_ref['sha256']
                    j3_ext['steps'][idx]['producer_journal_sha256'] = outside_j1_ext['sha256']
                for idx in range(8, 12):
                    j3_ext['steps'][idx]['reused_from'] = j2_ext_ref['sha256']
                    j3_ext['steps'][idx]['producer_journal_sha256'] = j2_ext_ref['sha256']
                j3_ext_ref = _write_json(j3_path.with_name('j3_ext_home.json'), j3_ext)
                c_doc_ext = copy.deepcopy(cfg_mix_doc)
                c_doc_ext['resume_from'] = j3_ext_ref
                c_doc_ext['journal_directory'] = str(env['home'] / 'attempts' / 'pos_ext_home' / 'journal')
                c_ref_ext = _write_json(self.root / 'pos_ext_home.json', c_doc_ext)
                loaded_ext, sha_ext = iv1_chain.load_config(c_ref_ext['path'], c_ref_ext['sha256'])
                _, prof_ext, sel_ext = iv1_chain.load_home_owner(loaded_ext)
                c_obj_ext = iv1_chain.Chain(loaded_ext, sha_ext, c_ref_ext['path'], checked_profile=(prof_ext, sel_ext))
                mix_ext = iv1_chain.MixedRestart(
                    c_obj_ext, env['home'] / 'aside_unused', {}, [], {'path': str(j1_path), 'sha256': j1_sha}, j1,
                )
                c_obj_ext.mixed_restart = mix_ext
                self.assertEqual(
                    mix_ext.expected_proof('1-root-producer', j3_ext['steps'][0], j3_ext_ref['sha256'])['execution_identity'],
                    exec1,
                )
        finally:
            if junc_created:
                if os.name == 'nt':
                    os.rmdir(junc_dir)
                else:
                    junc_dir.unlink(missing_ok=True)

        # 5f) Unbranded intermediate J_bridge (v2, steps=[]) bridging J1 (v1) to J2 (v2) refused fail-closed
        j_bridge = {
            'schema': iv1_chain.JOURNAL_SCHEMA,
            'profile_sha256': j2['profile_sha256'],
            'pre_checks': copy.deepcopy(j2['pre_checks']),
            'steps': [],
            'status': 'STOPPED',
            'resume': {'from': {'path': str(j1_path), 'sha256': j1_sha}, 'reused': []},
        }
        j_bridge_ref = _write_json(j2_path.with_name('j_bridge_unbranded.json'), j_bridge)
        j2_bridged_pinned = copy.deepcopy(j2)
        j2_bridged_pinned.pop('not_scientifically_permissible', None)
        j2_bridged_pinned['resume'] = {'from': j_bridge_ref, 'reused': [s['step'] for s in j2_bridged_pinned['steps'][:8]]}
        for idx in range(8):
            j2_bridged_pinned['steps'][idx]['reused_from'] = j1_sha
            j2_bridged_pinned['steps'][idx]['producer_journal_sha256'] = j1_sha
        j2_bridged_pinned_ref = _write_json(j2_path.with_name('j2_bridged_pinned.json'), j2_bridged_pinned)

        j2_bridged_legacy = copy.deepcopy(j2_bridged_pinned)
        for idx in range(8):
            j2_bridged_legacy['steps'][idx].pop('producer_journal_sha256', None)
        j2_bridged_legacy_ref = _write_json(j2_path.with_name('j2_bridged_legacy.json'), j2_bridged_legacy)

        j_bridge_holding = copy.deepcopy(j_bridge)
        j_bridge_holding['steps'] = copy.deepcopy(j2['steps'][:8])
        j_bridge_holding['resume']['reused'] = [s['step'] for s in j_bridge_holding['steps']]
        j_bridge_holding_ref = _write_json(j2_path.with_name('j_bridge_holding_unbranded.json'), j_bridge_holding)
        j2_over_unbranded_hop = copy.deepcopy(j2)
        j2_over_unbranded_hop['resume'] = {
            'from': j_bridge_holding_ref,
            'reused': [s['step'] for s in j2_over_unbranded_hop['steps'][:8]],
        }
        for idx in range(8):
            j2_over_unbranded_hop['steps'][idx]['reused_from'] = j_bridge_holding_ref['sha256']
            j2_over_unbranded_hop['steps'][idx]['producer_journal_sha256'] = j1_sha
        j2_over_unbranded_hop_ref = _write_json(
            j2_path.with_name('j2_over_unbranded_hop.json'), j2_over_unbranded_hop,
        )

        j2_empty_hop = copy.deepcopy(j2)
        j2_empty_hop['resume'] = {'from': j_bridge_ref, 'reused': [s['step'] for s in j2_empty_hop['steps'][:8]]}
        for idx in range(8):
            j2_empty_hop['steps'][idx]['reused_from'] = j_bridge_ref['sha256']
            j2_empty_hop['steps'][idx]['producer_journal_sha256'] = j1_sha
        j2_empty_hop_ref = _write_json(j2_path.with_name('j2_empty_hop.json'), j2_empty_hop)

        cfg_v2_cont = copy.deepcopy(cfg_v2_saved)
        cfg_v2_cont['intervals'] = 3
        cfg_v2_cont['bookings'] = {s: {'bytes': 1024, 'basis': 'test'} for s in iv1_chain.booking_stages(3)}
        shutil.rmtree(env['pkg'])
        shutil.copytree(pkg_v2, env['pkg'])
        try:
            brand_file.unlink()
            for tag, j_ref, expect_msg in (
                ('bridge_pinned', j2_bridged_pinned_ref, 'unbranded lineage'),
                ('bridge_legacy', j2_bridged_legacy_ref, 'unbranded lineage'),
                ('bridge_holding_unbranded', j2_over_unbranded_hop_ref, 'unbranded lineage'),
                ('bridge_empty_hop', j2_empty_hop_ref, 'lacks step entry'),
            ):
                c_b = copy.deepcopy(cfg_v2_cont)
                c_b['continuation'] = {'source_intervals': 2}
                c_b['resume_from'] = j_ref
                c_b['journal_directory'] = str(env['home'] / 'attempts' / f'neg_{tag}' / 'journal')
                c_b_ref = _write_json(self.root / f'neg_{tag}.json', c_b)
                rc_br, out_br = _run_chain_inprocess(c_b_ref, env)
                self.assertEqual(rc_br, 1, (tag, out_br))
                self.assertEqual(out_br['status'], 'STOPPED', (tag, out_br))
                self.assertIn(expect_msg, out_br['stop'], (tag, out_br))

            # retained_checks() also fails closed if self.journal holds a prior-package step without a valid brand
            with _fast_chain_patches(env):
                c_rc_doc = copy.deepcopy(cfg_v2_cont)
                c_rc_doc['continuation'] = {'source_intervals': 2}
                c_rc_doc['resume_from'] = j2_bridged_pinned_ref
                c_rc_doc['journal_directory'] = str(env['home'] / 'attempts' / 'neg_rc_unbranded' / 'journal')
                c_rc_ref = _write_json(self.root / 'neg_rc_unbranded.json', c_rc_doc)
                loaded_rc, sha_rc = iv1_chain.load_config(c_rc_ref['path'], c_rc_ref['sha256'])
                _, prof_rc, sel_rc = iv1_chain.load_home_owner(loaded_rc)
                c_rc = iv1_chain.Chain(loaded_rc, sha_rc, c_rc_ref['path'], checked_profile=(prof_rc, sel_rc))
                c_rc.earlier = j1
                c_rc.journal['pre_checks'] = copy.deepcopy(j2['pre_checks'])
                c_rc.journal['steps'] = [copy.deepcopy(j2['steps'][0])]
                c_rc.journal['steps'][0]['reused_from'] = j1_sha
                c_rc.journal['steps'][0]['producer_journal_sha256'] = j1_sha
                c_rc.journal['resume'] = {'from': {'path': str(j1_path), 'sha256': j1_sha}, 'reused': ['1-root-producer']}
                c_rc._lineage = None
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'unbranded lineage'):
                    c_rc.retained_checks()
        finally:
            brand_file.write_bytes(brand_backup)
            shutil.rmtree(env['pkg'])
            shutil.copytree(pkg_v3, env['pkg'])

        # 5g) Colliding normalized output keys with differing digests fail closed
        path_a = str(env['home'] / 'outputs' / 'run-root' / 'run.json')
        path_b = str(env['home'] / 'outputs' / 'run-root') + os.sep + '.' + os.sep + 'run.json'
        self.assertNotEqual(path_a, path_b)
        self.assertEqual(iv1_chain._norm_outputs({path_a: 'a' * 64, path_b: 'a' * 64}),
                         {iv1_chain._norm_path(path_a): 'a' * 64})
        with self.assertRaisesRegex(iv1_chain.ChainStop, 'colliding normalized path'):
            iv1_chain._norm_outputs({path_a: 'a' * 64, path_b: 'b' * 64})

        # 5h) Validly readable, branded intermediate journal J2 whose step 5-interval-producer records either
        #     (a) a differing output digest or (b) a differing producer_journal_sha256 / reused_from origin than
        #     the offered entry's explicit producer_journal_sha256 must both fail closed.
        j1_alt = copy.deepcopy(j1)
        j1_alt['resume'] = {'from': {'path': str(j1_path), 'sha256': j1_sha}, 'reused': []}
        j1_alt['alt_origin'] = True
        j1_alt_ref = _write_json(j1_path.with_name('j1_alt_origin.json'), j1_alt)
        j1_alt_sha = j1_alt_ref['sha256']

        def _offer_mid(tag, j2_doc):
            j2_m_ref = _write_json(j2_path.with_name(f'j2_{tag}.json'), j2_doc)
            j3_m = copy.deepcopy(j3)
            j3_m['resume']['from'] = j2_m_ref
            for idx in range(12):
                j3_m['steps'][idx]['reused_from'] = j2_m_ref['sha256']
            for idx in range(8, 12):
                j3_m['steps'][idx]['producer_journal_sha256'] = j2_m_ref['sha256']
            j3_m_ref = _write_json(j3_path.with_name(f'j3_{tag}.json'), j3_m)
            return _run_direct_cont(j3_m_ref['path'], j3_m_ref['sha256'], tag)

        # (a) Intermediate J2 has differing output digest on 5-interval-producer
        j2_mid_digest = copy.deepcopy(j2)
        runner_key = next(k for k in j2_mid_digest['steps'][4]['outputs'] if k.endswith('runner-record-interval-0001.json'))
        j2_mid_digest['steps'][4]['outputs'][runner_key] = 'a' * 64
        rc_md, out_md = _offer_mid('mid_diff_digest', j2_mid_digest)
        self.assertEqual(rc_md, 1, out_md)
        self.assertEqual(out_md['status'], 'STOPPED', out_md)
        self.assertIn('5-interval-producer: reused outputs differ', out_md['stop'], out_md)

        # (b1) Intermediate J2 attributes 5-interval-producer to a different reused_from/producer origin (j1_alt)
        j2_mid_alt = copy.deepcopy(j2)
        j2_mid_alt['resume'] = {'from': j1_alt_ref, 'reused': [s['step'] for s in j2_mid_alt['steps'][:8]]}
        j2_mid_alt['steps'][4]['reused_from'] = j1_alt_sha
        j2_mid_alt['steps'][4]['producer_journal_sha256'] = j1_alt_sha
        rc_ma, out_ma = _offer_mid('mid_alt_origin', j2_mid_alt)
        self.assertEqual(rc_ma, 1, out_ma)
        self.assertEqual(out_ma['status'], 'STOPPED', out_ma)
        self.assertIn('5-interval-producer: pinned producer journal', out_ma['stop'], out_ma)
        self.assertIn('did not produce this step', out_ma['stop'], out_ma)

        # (b2) Intermediate J2 has reused_from=j1_sha but explicit producer_journal_sha256=j1_alt_sha
        j2_mid_pin = copy.deepcopy(j2)
        j2_mid_pin['resume'] = {'from': j1_alt_ref, 'reused': [s['step'] for s in j2_mid_pin['steps'][:8]]}
        j2_mid_pin['steps'][4]['reused_from'] = j1_sha
        j2_mid_pin['steps'][4]['producer_journal_sha256'] = j1_alt_sha
        rc_mp, out_mp = _offer_mid('mid_pin_mismatch', j2_mid_pin)
        self.assertEqual(rc_mp, 1, out_mp)
        self.assertEqual(out_mp['status'], 'STOPPED', out_mp)
        self.assertIn('5-interval-producer: pinned producer journal', out_mp['stop'], out_mp)
        self.assertIn('did not produce this step', out_mp['stop'], out_mp)

        # (b3) Intermediate J2 claims native production of 5-interval-producer (omits reused_from/producer_journal_sha256)
        j2_mid_native = copy.deepcopy(j2)
        j2_mid_native['steps'][4].pop('reused_from', None)
        j2_mid_native['steps'][4].pop('producer_journal_sha256', None)
        rc_mn, out_mn = _offer_mid('mid_native_origin', j2_mid_native)
        self.assertEqual(rc_mn, 1, out_mn)
        self.assertEqual(out_mn['status'], 'STOPPED', out_mn)
        self.assertIn('5-interval-producer: pinned producer journal', out_mn['stop'], out_mn)
        self.assertIn('did not produce this step', out_mn['stop'], out_mn)

    def test_root_pause_heat_of_passed_step_and_failed_negative_control(self):
        """#91: a clean pause after Root keeps completed-heat unbranded (even with keep_query_leftovers=False);
        when a producer did not pass, completed-heat is branded."""
        def _pause_before_iv1(env):
            orig_pause_point = iv1_chain.Chain.pause_point

            def inject_pause(chain_self, name):
                if name == '5-interval-producer':
                    _write_json(chain_self.journal_dir / iv1_chain.PAUSE_REQUEST, {
                        'schema': iv1_chain.PAUSE_SCHEMA,
                        'reason': 'clean pause after root',
                        'utc': iv1_chain.utc(),
                    })
                return orig_pause_point(chain_self, name)

            with mock.patch.object(iv1_chain.Chain, 'pause_point', inject_pause):
                return _run_chain_inprocess(env['config_ref'], env)

        def _assert_clean_pause_resume(name, *, pause_kind):
            env = _build_home(self.root / name)
            if pause_kind == 'PAUSED':
                rc, out = _pause_before_iv1(env)
                self.assertEqual(rc, iv1_chain.PAUSED_EXIT, out)
                self.assertEqual(out['status'], 'PAUSED', out)
                earliest = '5-interval-producer'
            else:
                cfg_lim = copy.deepcopy(env['config'])
                cfg_lim['stop_after'] = '1-root-producer'
                cfg_lim_ref = _write_json(env['tmp'] / 'cfg_lim.json', cfg_lim)
                rc, out = _run_chain_inprocess(cfg_lim_ref, env)
                self.assertEqual(rc, 0, out)
                self.assertEqual(out['status'], 'STEP_LIMIT_REACHED', out)
                earliest = '2-root-reader'
            mesh_file = env['home'] / 'completed-heat' / f'{"a" * 64}.mesh-r1.json'
            _write_lf(mesh_file, '{"mesh":1}\n')
            resume_cfg_doc = copy.deepcopy(env['config'])
            resume_cfg_doc['keep_query_leftovers'] = False
            resume_cfg_ref = _write_json(env['tmp'] / 'cfg_resume_no_leftovers.json', resume_cfg_doc)
            _, rc_res, out_res = _stage_and_run_inprocess(
                env, journal_path=Path(out['journal']), config_ref=resume_cfg_ref,
                earlier_pkg=env['pkg'], earliest_step=earliest,
            )
            self.assertEqual(rc_res, 0, out_res)
            self.assertEqual(out_res['status'], 'PASS', out_res)
            self.assertTrue(mesh_file.is_file())
            self.assertFalse((env['home'] / 'a1' / 'completed-heat').exists())
            self.assertFalse((env['home'] / iv1_chain.BRAND_FILE).exists())
            j_res = json.loads(Path(out_res['journal']).read_bytes())
            self.assertNotIn('not_scientifically_permissible', j_res)
            self.assertNotIn('completed-heat', j_res['resume']['brand_rule']['taken'])
            self.assertTrue(j_res['resume']['brand_rule']['pause_proved_clean'])
            self.assertNotIn('partial_unit_ineligible', j_res['resume'])

        _assert_clean_pause_resume('root_pause_clean', pause_kind='PAUSED')
        _assert_clean_pause_resume('root_limit_clean', pause_kind='STEP_LIMIT_REACHED')

        def _assert_branded_heat(env, j_path, earliest, tag):
            mesh_file = env['home'] / 'completed-heat' / f'{"b" * 64}.mesh-r1.json'
            _write_lf(mesh_file, f'{{"mesh":"{tag}"}}\n')
            _, rc_res, out_res = _stage_and_run_inprocess(
                env, journal_path=j_path, config_ref=env['config_ref'],
                earlier_pkg=env['pkg'], earliest_step=earliest,
            )
            self.assertEqual(rc_res, 0, out_res)
            self.assertEqual(out_res['status'], 'PASS', out_res)
            self.assertTrue(mesh_file.is_file())
            j_res = json.loads(Path(out_res['journal']).read_bytes())
            self.assertIn('completed-heat', j_res['resume']['brand_rule']['taken'])
            self.assertFalse(j_res['resume']['brand_rule']['pause_proved_clean'])
            self.assertIn('not_scientifically_permissible', j_res)
            self.assertTrue((env['home'] / iv1_chain.BRAND_FILE).is_file())

        # Negative control 1: 1-root-producer did not pass (FAILED / STOPPED)
        env_rf = _build_home(self.root / 'root_fail_heat')
        rc_rf, out_rf = _run_chain_inprocess(
            env_rf['config_ref'], env_rf, env_override={'TEST_CHAIN_FAIL_STEP': '1-root-producer'},
        )
        self.assertEqual(rc_rf, 1, out_rf)
        self.assertEqual(out_rf['status'], 'STOPPED', out_rf)
        _assert_branded_heat(env_rf, Path(out_rf['journal']), '1-root-producer', 'root-fail')

        # Negative control 2: 5-interval-producer did not pass after 1-root-producer passed (FAILED / STOPPED)
        env_if = _build_home(self.root / 'iv_fail_heat')
        rc_if, out_if = _run_chain_inprocess(
            env_if['config_ref'], env_if, env_override={'TEST_CHAIN_FAIL_STEP': '5-interval-producer'},
        )
        self.assertEqual(rc_if, 1, out_if)
        self.assertEqual(out_if['status'], 'STOPPED', out_if)
        _assert_branded_heat(env_if, Path(out_if['journal']), '5-interval-producer', 'iv-fail')

        # Controls 1 and 2 are decided by stop_kind before the producer check; only control 3 fails if `all` becomes `any`.
        # Negative control 3: PAUSED journal where 1-root-producer passed and 5-interval-producer did not pass
        env_pf = _build_home(self.root / 'pause_iv_unpassed')
        rc_pf, out_pf = _pause_before_iv1(env_pf)
        self.assertEqual(rc_pf, iv1_chain.PAUSED_EXIT, out_pf)
        j_pf_path = Path(out_pf['journal'])
        j_pf = json.loads(j_pf_path.read_bytes())
        j_pf['steps'].append({'step': '5-interval-producer', 'exit': 1, 'status': 'STOPPED'})
        j_pf_ref = _write_json(j_pf_path.parent / 'CHAIN-JOURNAL-PAUSED-IV-FAIL.json', j_pf)
        _assert_branded_heat(env_pf, Path(j_pf_ref['path']), '5-interval-producer', 'pause-iv-fail')

class CarriedScripts(unittest.TestCase):
    def test_five_pinned_scripts_are_copied_into_the_save_and_named_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside, save = Path(tmp, 'outside'), Path(tmp, 'save')
            outside.mkdir(); (save / 'attempt').mkdir(parents=True)
            names = ('delivery.py', 'reader.py', 'layout.py', 'audit.py', 'earlier.py')
            pins = {name: _sha_file(_write_lf(outside / name, f'# {name}\n')) for name in names}
            kept = _write_lf(save / 'kept.py', '# already in the save\n')

            def config():
                return {'delivery': {'materialiser': {'path': str(outside / 'delivery.py'), 'sha256': pins['delivery.py']}},
                        'check3': {'reader': {'path': str(outside / 'reader.py'), 'sha256': pins['reader.py']}},
                        'layout_check': {'python': 'python', 'script': {'path': str(outside / 'layout.py'), 'sha256': pins['layout.py']},
                                         'args': ['--payload', str(outside), '--payload-audit', str(outside / 'audit.py'),
                                                  '--payload-audit-sha256', pins['audit.py'], '--materialiser',
                                                  str(outside / 'earlier.py'), '--materialiser-sha256', pins['earlier.py']]}}
            folder = save / 'attempt' / 'carried-scripts'
            cut = config()
            cut['layout_check']['args'] = cut['layout_check']['args'][-2:] + ['--materialiser']
            with self.assertRaises(iv1_chain.ChainStop):          # a flag with no value
                iv1_chain.carry_scripts(cut, folder, save)
            got = iv1_chain.carry_scripts(config(), folder, save)
            args = got['layout_check']['args']
            carried = {'delivery.py': got['delivery']['materialiser']['path'], 'reader.py': got['check3']['reader']['path'],
                       'layout.py': got['layout_check']['script']['path'], 'audit.py': args[3], 'earlier.py': args[7]}
            for name, path in carried.items():
                self.assertTrue(iv1_chain.inside(path, folder), name)
                self.assertEqual(_sha_file(Path(path)), pins[name])
            self.assertEqual(args[1], str(outside))                 # the payload folder is not a carried script
            self.assertEqual((got['delivery']['materialiser']['sha256'], args[5], args[9]),
                             (pins['delivery.py'], pins['audit.py'], pins['earlier.py']))
            # a second staging names the save's copies and copies nothing; a script already in the save stays
            again = iv1_chain.carry_scripts(json.loads(json.dumps(got)), save / 'attempt2' / 'carried-scripts', save)
            self.assertEqual(again, got)
            self.assertFalse((save / 'attempt2').exists())
            mixed = config()
            mixed['check3']['reader'] = {'path': str(kept), 'sha256': _sha_file(kept)}
            self.assertEqual(iv1_chain.carry_scripts(mixed, folder, save)['check3']['reader']['path'], str(kept))
            # a layout check that is off, and a damaged copy rewritten from its pinned original
            self.assertIsNone(iv1_chain.carry_scripts(dict(config(), layout_check=None), folder, save)['layout_check'])
            Path(carried['audit.py']).write_bytes(b'damaged')
            iv1_chain.carry_scripts(config(), folder, save)
            self.assertEqual(_sha_file(Path(carried['audit.py'])), pins['audit.py'])
            # the resume's one exception: a record naming the original accepts exactly its carried copy
            then = {'path': str(outside / 'reader.py'), 'sha256': pins['reader.py']}
            now = {'path': carried['reader.py'], 'sha256': pins['reader.py']}
            self.assertTrue(iv1_chain.carried_from(then, now, save))
            self.assertFalse(iv1_chain.carried_from(now, then, save))     # never the other way round
            elsewhere = _write_lf(save / 'other' / 'reader.py', '# reader.py\n')
            for not_bound in (None, {'sha256': pins['reader.py']}, dict(then, path=''), dict(then, path=None), dict(then, extra=1),
                              dict(then, sha256=pins['audit.py']), dict(then, path=str(outside / 'renamed.py')), dict(now)):
                self.assertFalse(iv1_chain.carried_from(not_bound, now, save), not_bound)
            self.assertFalse(iv1_chain.carried_from(then, now, save / 'attempt2'))   # a copy outside this save
            self.assertFalse(iv1_chain.carried_from(then, {'path': str(elsewhere), 'sha256': pins['reader.py']}, save))
            self.assertFalse(iv1_chain.carried_from(then, dict(now, path=carried['reader.py'].replace(pins['reader.py'][:16], '0' * 16)), save))
            # a staging tried again reuses its verified copy with the original gone; a changed original is refused,
            # and so is one that is absent and not carried
            (outside / 'reader.py').unlink()
            self.assertEqual(iv1_chain.carry_scripts(config(), folder, save), got)
            (outside / 'audit.py').write_bytes(b'changed')
            Path(carried['audit.py']).unlink()
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'differs from its pin'):
                iv1_chain.carry_scripts(config(), folder, save)
            (outside / 'audit.py').unlink()
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'neither carried in the save nor at its recorded place'):
                iv1_chain.carry_scripts(config(), folder, save)


class JournalEventsArchive(unittest.TestCase):
    def _make_chain(self, tmp, *, intervals=5, archive_disabled=False):
        root = Path(tmp)
        journal_dir = root / 'journal'
        journal_dir.mkdir(parents=True, exist_ok=True)
        c = object.__new__(iv1_chain.Chain)
        c.config = {
            'python': sys.executable,
            'environment': {},
            'capture': False,
            'intervals': intervals,
            'record_failed_steps': False,
        }
        c.profile = {}
        c.move = None
        c.home_admission = None
        c.attempt = root / 'attempt'
        c.store = root / 'store'
        c.queries = root / 'queries'
        c.journal_dir = journal_dir
        c.earlier = None
        c.launched = False
        c.source_selection = None
        c.package_change = None
        c.mixed_restart = None
        c.continuation = False
        c.source_intervals = None
        c.reusable = {}
        c.whole = None
        c.pause_proved = False
        c.brand_checked = False
        c.written = {}
        c.events = []

        class _Log:
            def event(self_log, level, event, *, utc=None, step=None, detail=None):
                c.events.append((level, event, step, detail))

        c.run_log = _Log()
        c._archived_through = -1
        c.archived_reused = []
        c._archive_disabled = archive_disabled
        c._events_stream = None
        c._events_hasher = None
        c._events_bytes = 0
        c.journal = {
            'schema': iv1_chain.JOURNAL_SCHEMA,
            'config_sha256': 'a' * 64,
            'profile_sha256': 'b' * 64,
            'intervals': intervals,
            'steps': [],
            'status': 'RUNNING',
            'driver_identity': {'pid': os.getpid()},
            'child_identities': [],
        }
        c.write_checkpoint = lambda entry: entry.setdefault('checkpoint', {'step': entry['step']})
        return c

    def _populate_interval(self, c, k, *, overlap=False, pad_bytes=0, reused=False):
        mode = iv1_chain.stage_name(k)
        pad = {'pad': 'x' * pad_bytes} if pad_bytes else {}
        if overlap:
            c.journal['steps'].append({'step': f'{k*4+1}-{mode}-overlap', 'wait_spec': {'interval': k}, **pad})
            if reused:
                c.journal['resume']['reused'].append(f'{k*4+1}-{mode}-overlap')
        for name in iv1_chain.interval_steps(k):
            entry = {'step': name, 'exit': 0, 'status': 'PASS', 'outputs': {}, **pad}
            c.journal['steps'].append(entry)
            if reused:
                c.journal['resume']['reused'].append(name)
            if name.endswith('-producer') and k >= 1:
                c.journal[iv1_chain.check3_key(k)] = {'status': 'RECORDED', 'k': k, 'heat_peak_below_reread_peak': True}
            if name.endswith('-reader'):
                # Simulate same-interval pair mutation of producer checkpoint before archiving.
                c.journal['steps'][-2]['checkpoint'] = {'interval': k, 'pair': True}
            c.passed(entry)

    def test_closing_receipt_check_covers_archived_intervals(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._make_chain(tmp, intervals=3)
            self.addCleanup(c._close_events)
            c.journal['pre_checks'] = {'execution_identity': {'execution_identity': 'now'}}
            path, digest, c.checkpoint = 'receipt.json', 'd' * 64, {}
            c.expected_proof = lambda name, old, sha: {('execution' if name == '1-root-producer' else 'runtime')+'_identity': 'root'}
            c.mixed_restart = types.SimpleNamespace(deferred=lambda name: True, checked_receipts={
                (path, digest, ((key, 'root'),)): {key: 1} for key in ('execution_identity', 'runtime_identity')})
            for name in iv1_chain.chain_steps(3):               # every step restored, none launched
                c.journal['steps'].append({'step': name, 'exit': 0, 'reused_from': 'c' * 64, 'outputs': {path: digest}})
                c.passed(c.journal['steps'][-1])
            self.assertEqual(iv1_chain.step_interval(c.journal['steps'][0]['step']), 2)
            c.retained_checks(checked_only=True)
            c._close_events()
            checked = c.journal['retained_checks']
            self.assertEqual((checked['identity'], checked['root_identities'], checked['proof_fields']['runtime_identity']),
                             ('root', 1, 15))

    def test_multi_interval_archive_overlap_resume_and_materialise(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._make_chain(tmp, intervals=5)
            c.journal['resume'] = {'from': {'path': str(c.journal_dir / 'prev.json'), 'sha256': 'c' * 64},
                                   'reused': [], 'rerun_from': '13-interval3-producer', 'reason': None}
            j_path = c.journal_dir / 'CHAIN-JOURNAL.json'
            ev_path = c.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            expected_steps = []
            expected_check3 = {}
            expected_reused = []

            for k in range(6):
                self._populate_interval(c, k, overlap=(k == 1), reused=(k in (0, 1)))
                mode = iv1_chain.stage_name(k)
                if k == 1:
                    expected_steps.append(f'{k*4+1}-{mode}-overlap')
                    expected_reused.append(f'{k*4+1}-{mode}-overlap')
                for name in iv1_chain.interval_steps(k):
                    expected_steps.append(name)
                    if k in (0, 1):
                        expected_reused.append(name)
                if k >= 1:
                    expected_check3[iv1_chain.check3_key(k)] = {'status': 'RECORDED', 'k': k, 'heat_peak_below_reread_peak': True}
                if k == 2:
                    head, _ = iv1_chain.read_json(j_path)
                    self.assertIn('events', head)
                    self.assertEqual(head['events']['name'], iv1_chain.JOURNAL_EVENTS_NAME)
                    live_ks = {iv1_chain.step_interval(s['step']) for s in head['steps']}
                    self.assertEqual(live_ks, {1, 2})
                    self.assertIn('check3', head)
                    self.assertIn('check3_interval2', head)
                    self.assertTrue(ev_path.is_file())
                    lines = ev_path.read_bytes().splitlines()
                    self.assertEqual(len(lines), 1)
                    self.assertEqual(json.loads(lines[0])['k'], 0)
                elif k == 3:
                    head, _ = iv1_chain.read_json(j_path)
                    live_ks = {iv1_chain.step_interval(s['step']) for s in head['steps']}
                    self.assertEqual(live_ks, {2, 3})
                    self.assertNotIn('check3', head)
                    self.assertIn('check3_interval2', head)
                    self.assertIn('check3_interval3', head)
                    ev_lines = [json.loads(line) for line in ev_path.read_bytes().splitlines()]
                    self.assertEqual([r['k'] for r in ev_lines], [0, 1])
                    self.assertEqual(len(ev_lines[1]['steps']), 5)
                    self.assertIn('check3', ev_lines[1])
                    full, _ = iv1_chain.read_journal(j_path)
                    self.assertNotIn('events', full)
                    self.assertEqual([s['step'] for s in full['steps']], expected_steps[:17])
                    self.assertEqual(full['resume']['reused'], expected_reused)
                    self.assertEqual(full['steps'][0]['checkpoint'], {'interval': 0, 'pair': True})

            # Exit materialisation via execute_admitted removes events pointer and writes canonical full r7 journal.
            c._close_events()
            c_exit = self._make_chain(Path(tmp) / 'exit_run', intervals=3)
            c_exit.journal['resume'] = {'from': {'path': str(c_exit.journal_dir / 'prev.json'), 'sha256': 'c' * 64},
                                        'reused': [], 'rerun_from': None, 'reason': None}
            c_exit.launched = True

            def fake_stage(mode, seed=None, parent=None):
                k = iv1_chain.stage_index(mode)
                self._populate_interval(c_exit, k, overlap=(k == 1), reused=(k == 0))
                if k == 0:
                    return {'published_root': {}, 'initial_measurement_store': {'sha256': 'd' * 64, 'filename': 'm'}}, 'e' * 64
                c_exit.store.mkdir(parents=True, exist_ok=True)
                (c_exit.store / f'adopted-interval-{k:04d}.json').write_bytes(b'{}')
                c_exit.journal['steps'][-1]['outputs'][str(c_exit.store / f'adopted-interval-{k:04d}.json')] = 'f' * 64
                return {}, 'e' * 64

            with (
                mock.patch.object(iv1_chain, 'install_checks', return_value={}),
                mock.patch.object(iv1_chain, 'child_environment', return_value={}),
                mock.patch.object(c_exit, 'stage', side_effect=fake_stage),
            ):
                rc = c_exit.execute_admitted('off')
            self.assertEqual(rc, 0)
            exit_j = c_exit.journal_dir / 'CHAIN-JOURNAL.json'
            raw_exit, _ = iv1_chain.read_json(exit_j)
            self.assertEqual(raw_exit['schema'], iv1_chain.JOURNAL_SCHEMA)
            self.assertNotIn('events', raw_exit)
            self.assertEqual(raw_exit['status'], 'PASS')
            self.assertEqual([s['step'] for s in raw_exit['steps']], expected_steps[:17])
            for ck, val in list(expected_check3.items())[:3]:
                self.assertEqual(raw_exit[ck], val)
            self.assertEqual(raw_exit['resume']['reused'], expected_reused[:4])

            # brand_resume archives reused intervals through first_k - 2 once before launching.
            c_br = self._make_chain(Path(tmp) / 'brand_resume', intervals=5)
            c_br.earlier = {'status': 'STOPPED', 'steps': []}
            c_br.journal['resume'] = {'from': {'path': str(c_br.journal_dir / 'prev.json'), 'sha256': 'c' * 64},
                                      'reused': [], 'rerun_from': '17-interval4-producer', 'reason': None}
            for k in range(4):
                mode = iv1_chain.stage_name(k)
                for name in iv1_chain.interval_steps(k):
                    c_br.journal['steps'].append({'step': name, 'exit': 0, 'status': 'PASS', 'outputs': {}})
                    c_br.journal['resume']['reused'].append(name)
                if k >= 1:
                    c_br.journal[iv1_chain.check3_key(k)] = {'status': 'RECORDED', 'k': k, 'heat_peak_below_reread_peak': True}
            with mock.patch.object(c_br, 'stop_kind', return_value='pause'):
                c_br.brand_resume()
            c_br._close_events()
            br_head, _ = iv1_chain.read_json(c_br.journal_dir / 'CHAIN-JOURNAL.json')
            self.assertEqual({iv1_chain.step_interval(s['step']) for s in br_head['steps']}, {3})
            self.assertEqual([iv1_chain.step_interval(n) for n in br_head['resume']['reused']], [3, 3, 3, 3])
            br_full, _ = iv1_chain.read_journal(c_br.journal_dir / 'CHAIN-JOURNAL.json')
            self.assertEqual(len(br_full['steps']), 16)
            self.assertEqual(len(br_full['resume']['reused']), 16)

            # Reused step in run() emits zero saves during replay.
            c_rep = self._make_chain(Path(tmp) / 'replay', intervals=2)
            with (
                mock.patch.object(c_rep, 'reuse', return_value={'step': '1-root-producer', 'exit': 0, 'outputs': {}}),
                mock.patch.object(c_rep, 'save') as mock_save,
            ):
                c_rep.run('1-root-producer', ['x'], [])
            mock_save.assert_not_called()

    def test_synthetic_byte_reduction_matches_n_minus_2_design(self):
        orig_save = iv1_chain.save_journal
        n_intervals = 20

        def measure(archive_enabled):
            head_bytes = [0]
            with tempfile.TemporaryDirectory() as tmp:
                c = self._make_chain(tmp, intervals=n_intervals, archive_disabled=not archive_enabled)
                c.journal['header_pad'] = 'h' * 17000

                def counting_save(path, journal, replace):
                    orig_save(path, journal, replace)
                    head_bytes[0] += Path(path).stat().st_size

                with mock.patch.object(iv1_chain, 'save_journal', side_effect=counting_save):
                    for k in range(n_intervals):
                        for name in iv1_chain.interval_steps(k):
                            entry = {'step': name, 'exit': 0, 'status': 'PASS', 'outputs': {}, 'pad': 'x' * 3000}
                            c.journal['steps'].append(entry)
                            c.save()  # launch
                            c.save()  # identity
                            c.save()  # end
                            if name.endswith('-producer'):
                                if k >= 1:
                                    c.save()  # entry check3
                                    c.journal[iv1_chain.check3_key(k)] = {'status': 'RECORDED', 'k': k}
                                    c.save()  # journal check3
                                    if not archive_enabled:
                                        c.save()  # old duplicate save before fix
                                else:
                                    c.save()
                            c.passed(entry)
                    c._close_events()
                    if 'events' in c.journal:
                        c.journal = iv1_chain._replay_events(c.journal_dir / 'CHAIN-JOURNAL.json', c.journal, save=None)
                        c.save()
                ev_path = c.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
                ev_bytes = ev_path.stat().st_size if ev_path.is_file() else 0
                return head_bytes[0], ev_bytes

        r6_head, r6_ev = measure(False)
        r7_head, r7_ev = measure(True)
        self.assertEqual(r6_ev, 0)
        self.assertGreater(r7_ev, 0)
        self.assertLess(r7_head + r7_ev, r6_head // 3)

    def test_torn_tail_ignored_tamper_refused_and_legacy_schemas_open(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._make_chain(tmp, intervals=3)
            for k in range(3):
                self._populate_interval(c, k)
            c._close_events()
            j_path = c.journal_dir / 'CHAIN-JOURNAL.json'
            ev_path = c.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            base_bytes = ev_path.read_bytes()
            base_head, base_sha = iv1_chain.read_json(j_path)
            expected_full, _ = iv1_chain.read_journal(j_path, base_sha)

            # Torn UTF-8 + complete uncommitted line past events.bytes are ignored read-only.
            extra_line = b'{"k":99,"steps":[{"step":"397-interval99-producer"}]}\n'
            ev_path.write_bytes(base_bytes + b'{"k":1,\xff' + extra_line)
            after_bytes = ev_path.read_bytes()
            got_full, got_sha = iv1_chain.read_journal(j_path, base_sha)
            self.assertEqual(got_sha, base_sha)
            self.assertEqual(got_full, expected_full)
            self.assertEqual(ev_path.read_bytes(), after_bytes)

            # Flip 1 byte inside committed prefix -> refused.
            flipped = bytearray(base_bytes)
            flipped[0] ^= 0x01
            ev_path.write_bytes(bytes(flipped))
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'sha256'):
                iv1_chain.read_journal(j_path, base_sha)

            # Truncate below events.bytes -> refused.
            ev_path.write_bytes(base_bytes[:-1])
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'shorter'):
                iv1_chain.read_journal(j_path, base_sha)

            # Delete events log -> ChainStop naming CHAIN-JOURNAL.events.jsonl.
            ev_path.unlink()
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'CHAIN-JOURNAL\\.events\\.jsonl'):
                iv1_chain.read_journal(j_path, base_sha)

            # chain_restart._launch_staged_chain degrades ChainStop to journal_data=None.
            fake_proc = types.SimpleNamespace(returncode=1, stdout='{"status":"STOPPED","stop":"from-stdout"}\n', stderr='')
            with mock.patch.object(chain_restart.subprocess, 'run', return_value=fake_proc):
                res = {'journal': str(j_path)}
                chain_restart._launch_staged_chain(
                    {'python': sys.executable}, {'path': 'cfg', 'sha256': '0' * 64}, res, '1-root-producer',
                )
            self.assertEqual(res['status'], 'STOPPED')
            self.assertEqual(res['reason'], 'from-stdout')

            # Tampered events.name and bool events.bytes -> refused.
            ev_path.write_bytes(base_bytes)
            bad_name = copy.deepcopy(base_head)
            bad_name['events']['name'] = '../other.jsonl'
            bad_name_p = _write_json(c.journal_dir / 'bad_name.json', bad_name)['path']
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'invalid events reference'):
                iv1_chain.read_journal(bad_name_p)

            bad_bool = copy.deepcopy(base_head)
            bad_bool['events']['bytes'] = True
            bad_bool_p = _write_json(c.journal_dir / 'bad_bool.json', bad_bool)['path']
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'invalid events reference'):
                iv1_chain.read_journal(bad_bool_p)

            # Missing trailing newline and duplicate JSON key inside log (even when SHA-256 matches head).
            no_nl = base_bytes.rstrip(b'\n')
            ev_path.write_bytes(no_nl)
            no_nl_head = copy.deepcopy(base_head)
            no_nl_head['events'] = {'name': iv1_chain.JOURNAL_EVENTS_NAME, 'bytes': len(no_nl),
                                    'sha256': hashlib.sha256(no_nl).hexdigest()}
            no_nl_p = _write_json(c.journal_dir / 'no_nl.json', no_nl_head)['path']
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'newline'):
                iv1_chain.read_journal(no_nl_p)

            dup_line = b'{"k":0,"k":0,"steps":[]}\n'
            ev_path.write_bytes(dup_line)
            dup_head = copy.deepcopy(base_head)
            dup_head['events'] = {'name': iv1_chain.JOURNAL_EVENTS_NAME, 'bytes': len(dup_line),
                                  'sha256': hashlib.sha256(dup_line).hexdigest()}
            dup_p = _write_json(c.journal_dir / 'dup.json', dup_head)['path']
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'duplicate JSON member names'):
                iv1_chain.read_journal(dup_p)

            # A record that cannot be read is refused, even when the file matches its recorded hash.
            for idx, bad_line in enumerate((b'{}\n', b'[]\n', b'{"k":0,"steps":null}\n', b'{"steps":[],"check3":{}}\n')):
                ev_path.write_bytes(bad_line)
                bad_rec_head = copy.deepcopy(base_head)
                bad_rec_head['events'] = {'name': iv1_chain.JOURNAL_EVENTS_NAME, 'bytes': len(bad_line),
                                          'sha256': hashlib.sha256(bad_line).hexdigest()}
                bad_rec_p = _write_json(c.journal_dir / f'bad_rec_{idx}.json', bad_rec_head)['path']
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'a record in its events file cannot be read'):
                    iv1_chain.read_journal(bad_rec_p)

            # Legacy r4-r6 single-file journals return directly without touching any events log.
            ev_path.unlink()
            for schema in ('atlas.iv1-chain-journal.r4', 'atlas.iv1-chain-journal.r5', 'atlas.iv1-chain-journal.r6'):
                leg = {'schema': schema, 'steps': [{'step': '1-root-producer'}], 'status': 'PASS'}
                leg_ref = _write_json(c.journal_dir / f'{schema}.json', leg)
                got, sha = iv1_chain.read_journal(leg_ref['path'], leg_ref['sha256'])
                self.assertEqual(got, leg)
                self.assertEqual(sha, leg_ref['sha256'])

    def test_oserror_mid_append_fallback_keeps_all_intervals_inline(self):
        with tempfile.TemporaryDirectory() as tmp:
            # 1) open('xb') raises OSError on first archive -> no events key, everything stays inline.
            c_open = self._make_chain(Path(tmp) / 'open_fail', intervals=4)
            real_open = Path.open

            def fail_events_open(path_self, *args, **kwargs):
                if path_self.name == iv1_chain.JOURNAL_EVENTS_NAME:
                    raise OSError('disk full')
                return real_open(path_self, *args, **kwargs)

            with mock.patch.object(Path, 'open', autospec=True, side_effect=fail_events_open):
                for k in range(3):
                    self._populate_interval(c_open, k)
            self.assertTrue(c_open._archive_disabled)
            self.assertNotIn('events', c_open.journal)
            self.assertEqual({iv1_chain.step_interval(s['step']) for s in c_open.journal['steps']}, {0, 1, 2})
            self.assertTrue(any(ev == 'journal_archive_disabled' and lvl == 'WARNING' for lvl, ev, _, _ in c_open.events))

            # 2) k=0 succeeds, fsync fails on k=1 -> k=0 stays pinned, k=1..3 stay inline, log untouched after failure.
            c = self._make_chain(Path(tmp) / 'fsync_fail', intervals=4)
            ev_path = c.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            j_path = c.journal_dir / 'CHAIN-JOURNAL.json'
            for k in range(3):
                self._populate_interval(c, k)
            bytes_after_k0 = ev_path.read_bytes()
            events_after_k0 = copy.deepcopy(c.journal['events'])
            real_fsync = os.fsync

            def fail_events_fsync(fd):
                if c._events_stream is not None and fd == c._events_stream.fileno():
                    raise OSError('I/O error')
                return real_fsync(fd)

            with mock.patch.object(os, 'fsync', side_effect=fail_events_fsync):
                self._populate_interval(c, 3)
            self.assertTrue(c._archive_disabled)
            self.assertIsNone(c._events_stream)
            self.assertEqual(c.journal['events'], events_after_k0)
            bytes_after_fail = ev_path.read_bytes()
            self.assertTrue(bytes_after_fail.startswith(bytes_after_k0))
            self.assertGreater(len(bytes_after_fail), len(bytes_after_k0))
            self.assertEqual({iv1_chain.step_interval(s['step']) for s in c.journal['steps']}, {1, 2, 3})

            # Subsequent intervals stay inline without touching events.jsonl; replay ignores the uncommitted tail.
            self._populate_interval(c, 4)
            self.assertEqual(ev_path.read_bytes(), bytes_after_fail)
            full, _ = iv1_chain.read_journal(j_path)
            self.assertEqual({iv1_chain.step_interval(s['step']) for s in full['steps']}, {0, 1, 2, 3, 4})
            self.assertEqual(len(full['steps']), 20)

    def test_exit_fallback_preserves_final_status_when_log_unreadable(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self._make_chain(tmp, intervals=3)
            ev_path = c.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            j_path = c.journal_dir / 'CHAIN-JOURNAL.json'

            def fake_stage(mode, seed=None, parent=None):
                for k in range(3):
                    self._populate_interval(c, k)
                self.assertTrue(ev_path.is_file())
                c._close_events()
                ev_path.unlink()
                raise iv1_chain.ChainStop('synthetic stop after archive')

            with (
                mock.patch.object(iv1_chain, 'install_checks', return_value={}),
                mock.patch.object(iv1_chain, 'child_environment', return_value={}),
                mock.patch.object(c, 'stage', side_effect=fake_stage),
            ):
                rc = c.execute_admitted('off')
            self.assertEqual(rc, 1)
            saved, _ = iv1_chain.read_json(j_path)
            self.assertEqual(saved['status'], 'STOPPED')
            self.assertEqual(saved['stop'], 'synthetic stop after archive')
            self.assertIn('ended_utc', saved)
            self.assertIn('events', saved)
            self.assertTrue(any(ev == 'journal_materialise_failed' and lvl == 'WARNING' for lvl, ev, _, _ in c.events))
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'CHAIN-JOURNAL\\.events\\.jsonl'):
                iv1_chain.read_journal(j_path)

    def test_recover_accepts_r6_unchanged_and_preserves_r7_events(self):
        class _RecoveryRequired(Exception):
            pass

        class _FakeAccess:
            def __init__(self, ref):
                self._ref = ref

            def pending(self):
                return self._ref

            def require_exclusive(self):
                pass

            def clear_pending(self):
                self._ref = None

        class _FakeCtx:
            def __init__(self, store, access):
                self._store = store
                self._access = access

            def __enter__(self):
                return {self._store: self._access}

            def __exit__(self, *args):
                return False

        class _FakeModule:
            RecoveryRequired = _RecoveryRequired

            def __init__(self, store, access):
                self._store = store
                self._access = access
                self.shared_entered = False

            def canonical_store(self, store):
                return Path(store).resolve()

            def durable_replace(self, src, dst):
                os.replace(src, dst)

            def admitted(self, stores, *, exclusive=False, recovery=False):
                if not exclusive and not self.shared_entered:
                    self.shared_entered = True
                    raise _RecoveryRequired()
                return _FakeCtx(self._store, self._access)

        def _fake_owner(access, journal_path, journal, intent, begin, *, check_receipt=None):
            begin()
            return {'checkpoint': 'ok'}

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            store = (root / 'store').resolve()
            store.mkdir()

            # 1) Interrupted r6 rollback finishes and keeps schema == r6.
            j6_path = (root / 'r6' / 'CHAIN-JOURNAL.json').resolve()
            j6_path.parent.mkdir()
            intent6 = {
                'action': 'park', 'store': str(store), 'journal': str(j6_path),
                'disposition': {'interval': 2}, 'step': '9-interval2-producer',
            }
            j6_doc = {
                'schema': 'atlas.iv1-chain-journal.r6',
                'steps': [{'step': '1-root-producer'}],
                'status': 'RUNNING',
                'protected_transition': {'intent': intent6, 'phase': 'pending'},
                'resume': {'mixed': {'committed': []}},
            }
            j6_ref = _write_json(j6_path, j6_doc)
            ref6 = {'journal': str(j6_path), 'intent_sha256': iv1_chain.intent_digest(intent6), 'store': str(store)}
            mod6 = _FakeModule(store, _FakeAccess(ref6))
            adm6 = iv1_chain.DriverHomeAdmission(mod6, store, _fake_owner)
            got_path, before, after = adm6.recover({'resume_from': j6_ref})
            self.assertEqual(got_path, j6_path)
            self.assertEqual(before, j6_ref['sha256'])
            self.assertNotEqual(before, after)
            rec6, _ = iv1_chain.read_json(j6_path)
            self.assertEqual(rec6['schema'], 'atlas.iv1-chain-journal.r6')
            self.assertEqual(rec6['protected_transition']['phase'], 'complete')
            self.assertEqual(len(rec6['resume']['mixed']['committed']), 1)

            # 2) Live r7 journal with events + torn trailing bytes leaves events log untouched and preserves pointer.
            c7 = self._make_chain(root / 'r7', intervals=3)
            for k in range(3):
                self._populate_interval(c7, k)
            c7._close_events()
            j7_path = (c7.journal_dir / 'CHAIN-JOURNAL.json').resolve()
            ev7_path = c7.journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            torn_bytes = ev7_path.read_bytes() + b'{"k":99,\xff'
            ev7_path.write_bytes(torn_bytes)
            j7_doc, _ = iv1_chain.read_json(j7_path)
            intent7 = {
                'action': 'park', 'store': str(store), 'journal': str(j7_path),
                'disposition': {'interval': 2}, 'step': '9-interval2-producer',
            }
            j7_doc['protected_transition'] = {'intent': intent7, 'phase': 'pending'}
            j7_doc['resume'] = {'mixed': {'committed': []}}
            j7_ref = _write_json(j7_path, j7_doc)
            events_pointer = copy.deepcopy(j7_doc['events'])
            ref7 = {'journal': str(j7_path), 'intent_sha256': iv1_chain.intent_digest(intent7), 'store': str(store)}
            mod7 = _FakeModule(store, _FakeAccess(ref7))
            adm7 = iv1_chain.DriverHomeAdmission(mod7, store, _fake_owner)
            adm7.recover({'resume_from': j7_ref})
            self.assertEqual(ev7_path.read_bytes(), torn_bytes)
            rec7_head, _ = iv1_chain.read_json(j7_path)
            self.assertEqual(rec7_head['events'], events_pointer)
            self.assertEqual(rec7_head['protected_transition']['phase'], 'complete')
            rec7_full, _ = iv1_chain.read_journal(j7_path)
            self.assertEqual(len(rec7_full['steps']), 12)

    def test_imported_save_ordinary_file_containment_on_events_log(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            save_root = root / 'save'
            journal_dir = save_root / 'attempts' / 'a1' / 'journal'
            outside_dir = root / 'outside'
            outside_dir.mkdir()
            c = self._make_chain(save_root / 'attempts' / 'a1', intervals=3)
            self.assertEqual(c.journal_dir, journal_dir)
            for k in range(3):
                self._populate_interval(c, k)
            c._close_events()
            j_path = journal_dir / 'CHAIN-JOURNAL.json'
            ev_path = journal_dir / iv1_chain.JOURNAL_EVENTS_NAME
            _, j_sha = iv1_chain.read_json(j_path)

            # Normal imported read inside save_root succeeds.
            full, _ = iv1_chain.read_journal(j_path, j_sha, save=save_root)
            self.assertEqual(len(full['steps']), 12)

            # Wrong save root refuses containment.
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'not inside'):
                iv1_chain.read_journal(j_path, j_sha, save=outside_dir)

            # Replace events log with a symlink or directory junction pointing outside save_root -> refused.
            ev_bytes = ev_path.read_bytes()
            outside_ev = outside_dir / iv1_chain.JOURNAL_EVENTS_NAME
            outside_ev.write_bytes(ev_bytes)
            ev_path.unlink()
            created = False
            try:
                os.symlink(outside_ev, ev_path)
                created = True
            except OSError:
                if os.name == 'nt':
                    import _winapi
                    _winapi.CreateJunction(str(outside_dir), str(ev_path))
                    created = True
            self.assertTrue(created)
            try:
                with self.assertRaisesRegex(iv1_chain.ChainStop, 'reparse point'):
                    iv1_chain.read_journal(j_path, j_sha, save=save_root)
            finally:
                if os.name == 'nt' and ev_path.is_dir():
                    os.rmdir(ev_path)
                else:
                    ev_path.unlink(missing_ok=True)


class AdoptedScratchRetirement(unittest.TestCase):
    def _make_chain(self, root: Path, *, intervals: int = 2):
        journal_dir = root / 'journal'
        journal_dir.mkdir(parents=True, exist_ok=True)
        c = object.__new__(iv1_chain.Chain)
        c.config = {
            'python': sys.executable,
            'environment': {},
            'capture': False,
            'intervals': intervals,
            'record_failed_steps': False,
        }
        c.profile = {}
        c.move = None
        c.home_admission = None
        c.attempt = root / 'attempt'
        c.store = root / 'store'
        c.queries = root / 'queries'
        c.attempt.mkdir(parents=True, exist_ok=True)
        c.store.mkdir(parents=True, exist_ok=True)
        c.queries.mkdir(parents=True, exist_ok=True)
        c.trees = {'attempt': c.attempt, 'store': c.store, 'queries': c.queries}
        c.journal_dir = journal_dir
        c.earlier = None
        c.launched = False
        c.source_selection = None
        c.package_change = None
        c.mixed_restart = None
        c.continuation = False
        c.source_intervals = None
        c.reusable = {}
        c.whole = None
        c.pause_proved = False
        c.brand_checked = False
        c.written = {}
        c.checkpoint = None
        c.checkpoint_cost = None
        c.key_differs = False
        c.torn = False
        c.run_log = None
        c._archived_through = -1
        c.archived_reused = []
        c._archive_disabled = True
        c._events_stream = None
        c._events_hasher = None
        c._events_bytes = 0
        c.journal = {'schema': iv1_chain.JOURNAL_SCHEMA, 'started_utc': '2026-12-25T00:00:00Z', 'steps': []}
        c.save_points_module = lambda: SP
        return c

    def test_retire_adopted_interval_scratch_across_root_iv1_iv2(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=2)
            heat = root / 'completed-heat'
            heat.mkdir()

            k_root = '1' * 64
            k_iv1 = '2' * 64
            k_iv2 = '3' * 64
            k_iface = '4' * 64
            k_carry = '5' * 64
            k_q1 = '6' * 64
            k_p1 = '7' * 64
            k_t1 = '8' * 64
            k_w1 = '9' * 64
            k_e1, k_s1, k_pr1, k_tr1 = 'a' * 64, 'b' * 64, 'c' * 64, 'd' * 64
            k_e2, k_s2, k_pr2, k_tr2 = 'e' * 64, 'f' * 64, '0' * 64, '10' * 32

            # Root produces start mesh; 4-root-adopt must KEEP it so interval 1 can restore it.
            (heat / f'{k_root}.mesh-r1.z').write_bytes(b'root-mesh')
            root_entry = {'step': '4-root-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(root_entry)
            c.retire_adopted_interval_scratch('root', {'mesh_saves': [{'key': k_root, 'status': 'saved'}]}, root_entry)
            c.passed(root_entry)
            self.assertTrue((heat / f'{k_root}.mesh-r1.z').is_file())
            self.assertNotIn('retired_queries', root_entry)

            # Interval 1 writes b2frames, numbered family logs, end-carry.0001, interfaces, and end mesh.
            (heat / f'{k_iv1}.mesh-r1.json').write_bytes(b'iv1-mesh')
            for fname in (
                f'{k_e1}.enclosure-bounds.b2frame', f'{k_e1}.enclosure-index.b2frame',
                f'{k_s1}.solution-graph.b2frame', f'{k_s1}.solution-index.b2frame',
                f'{k_pr1}.pressure-data.b2frame', f'{k_pr1}.pressure-index.b2frame',
                f'{k_tr1}.transport-data.b2frame', f'{k_tr1}.transport-index.b2frame',
                f'{k_q1}.0001.queries.log', f'{k_p1}.0001.psup.log',
                f'{k_t1}.0001.trace.log', f'{k_w1}.0001.walls.log',
                f'{k_carry}.0001.end-carry.log', f'{k_iface}.interfaces.log', 'owner.lock',
            ):
                (c.queries / fname).write_bytes(b'payload:' + fname.encode('ascii'))
            # Checkpoint at producer/finalise (simulating mid-interval pause before adopt): everything still present.
            prod1 = {'step': '5-interval-producer', 'status': 'SEALED'}
            c.journal['steps'].append(prod1)
            c.passed(prod1)
            self.assertEqual(len(list(c.queries.iterdir())), 15)
            self.assertEqual(len(list(heat.iterdir())), 2)

            # Interval 1 adopts: retires b2frames, queries/psup/trace/walls/interfaces logs, and both meshes; keeps end-carry.0001 + owner.lock.
            receipt1 = {
                'completed_queries': {'enclosure': k_e1, 'solution': k_s1, 'pressure': k_pr1, 'transport': k_tr1},
                'mesh_saves': [{'key': k_root, 'status': 'restored'}, {'key': k_iv1, 'status': 'saved'}],
            }
            adopt1 = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt1)
            c.retire_adopted_interval_scratch('interval', receipt1, adopt1)
            c.passed(adopt1)
            self.assertFalse(heat.exists())
            self.assertEqual(sorted(p.name for p in c.queries.iterdir()),
                             sorted([f'{k_carry}.0001.end-carry.log', 'owner.lock']))
            self.assertEqual(len(adopt1['retired_queries']), 13)
            adopt1_trees = iv1_chain.read_checkpoint(adopt1['checkpoint'])
            self.assertEqual(sorted(adopt1_trees['queries']),
                             sorted([f'{k_carry}.0001.end-carry.log', 'owner.lock']))

            # Interval 2 writes new b2frames, seq-reset 0001 family logs, interfaces.log, end-carry.0002, and new compressed mesh.
            heat.mkdir()
            (heat / f'{k_iv2}.mesh-r1.z').write_bytes(b'iv2-mesh')
            for fname in (
                f'{k_e2}.enclosure-bounds.b2frame', f'{k_s2}.solution-graph.b2frame',
                f'{k_pr2}.pressure-data.b2frame', f'{k_tr2}.transport-data.b2frame',
                f'{k_q1}.0001.queries.log', f'{k_p1}.0001.psup.log',
                f'{k_iface}.interfaces.log', f'{k_carry}.0002.end-carry.log',
            ):
                (c.queries / fname).write_bytes(b'iv2:' + fname.encode('ascii'))
            receipt2 = {
                'completed_queries': {'enclosure': k_e2, 'solution': k_s2, 'pressure': k_pr2, 'transport': k_tr2},
                'mesh_saves': [{'key': k_iv2, 'status': 'saved'}],
            }
            adopt2 = {'step': '12-interval2-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt2)
            c.retire_adopted_interval_scratch('interval2', receipt2, adopt2)
            c.passed(adopt2)
            self.assertFalse(heat.exists())
            # Only interval 2's end-carry.0002 and owner.lock remain (strictly O(1)).
            self.assertEqual(sorted(p.name for p in c.queries.iterdir()),
                             sorted([f'{k_carry}.0002.end-carry.log', 'owner.lock']))
            self.assertIn(f'{k_carry}.0001.end-carry.log', adopt2['retired_queries'])

    def test_shared_pycache_command_and_legacy_compatibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pkg = root / 'pkg'
            (pkg / 'atlas_tectonics' / '_private').mkdir(parents=True)
            shutil.copyfile(TECTONICS_SRC / 'atlas_tectonics' / '_private' / 'numba_cache.py',
                            pkg / 'atlas_tectonics' / '_private' / 'numba_cache.py')

            c = self._make_chain(root / 'run1', intervals=1)
            c.config['package'] = {'root': str(pkg)}
            c.config['routes'] = {'producer': {'entry': 'prod', 'words': ['--w']}}
            c.config['entries'] = {'prod': {'path': str(pkg / 'atlas_tectonics' / 'a.py')}}
            c.profile_path = str(root / 'profile.json')
            c.profile_sha = 'a' * 64
            c.resume_dir = root / 'run1' / 'attempts' / 'a0' / 'journal'

            with mock.patch.dict(os.environ, {'LOCALAPPDATA': str(root / 'localappdata')}):
                expected_shared = (root / 'localappdata' / 'atlas' / 'pycache').resolve()
                self.assertEqual(c.shared_pycache_dir(), expected_shared)
                self.assertEqual(c.bytecode_words(), ['-X', f'pycache_prefix={expected_shared}'])
                cmd = c.command('producer', 'root')
                self.assertEqual(cmd[1:3], ['-X', f'pycache_prefix={expected_shared}'])
                self.assertNotIn(str(c.journal_dir / 'pycache'), cmd[2])

                # same_command() accepts legacy journal/pycache, cross-user atlas/pycache, and legacy -B, while rejecting unrelated_cache.
                legacy_cmd = [cmd[0], '-X', f'pycache_prefix={c.resume_dir / "pycache"}', *cmd[3:]]
                self.assertTrue(c.same_command('1-root-producer', legacy_cmd, cmd))
                other_user_cmd = [cmd[0], '-X', f'pycache_prefix={root / "other" / "atlas" / "pycache"}', *cmd[3:]]
                self.assertTrue(c.same_command('1-root-producer', other_user_cmd, cmd))
                b_cmd = [cmd[0], '-B', *cmd[3:]]
                self.assertTrue(c.same_command('1-root-producer', b_cmd, cmd))
                bad_cmd = [cmd[0], '-X', f'pycache_prefix={root / "unrelated_cache"}', *cmd[3:]]
                self.assertFalse(c.same_command('1-root-producer', bad_cmd, cmd))

                # shared_pycache_dir() is cached per Chain (does not reload numba_cache.py on repeated calls).
                with mock.patch.object(iv1_chain, 'load_module', side_effect=AssertionError('reloaded')):
                    self.assertEqual(c.shared_pycache_dir(), expected_shared)
                    self.assertTrue(c.same_command('1-root-producer', legacy_cmd, c.command('producer', 'root')))

    def test_reused_locked_cache_allows_clean_extension_and_refuses_missing_unretired(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=2)
            k_w, k_carry, k_mesh = '9' * 64, '5' * 64, '2' * 64
            walls = c.queries / f'{k_w}.0002.walls.cache'
            carry = c.queries / f'{k_carry}.0002.end-carry.cache'
            heat = root / 'completed-heat'
            heat.mkdir()
            mesh_z = heat / f'{k_mesh}.mesh-r1.z'
            mesh_other = heat / f'{k_mesh}.mesh-other.tmp'
            walls.write_bytes(b'iv1-walls')
            carry.write_bytes(b'iv1-carry')
            mesh_z.write_bytes(b'mesh-z')
            mesh_other.write_bytes(b'keep-non-owned')

            # Interval 1 adopts and retires walls + owned .mesh-r1.z (leaving non-owned .mesh-other.tmp untouched).
            adopt1 = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt1)
            c.retire_adopted_interval_scratch('interval', {'mesh_saves': [{'key': k_mesh, 'status': 'saved'}]}, adopt1)
            c.passed(adopt1)
            self.assertFalse(walls.exists())
            self.assertFalse(mesh_z.exists())
            self.assertTrue(mesh_other.is_file())
            self.assertIn(walls.name, adopt1['retired_queries'])

            # Interval 2 recreates the exact same walls name, and it is transiently locked during 12-interval2-adopt.
            walls.write_bytes(b'iv2-walls-recreated')
            real_unlink = Path.unlink

            def lock_walls(self_path, missing_ok=False):
                if self_path == walls:
                    raise PermissionError('transient lock')
                return real_unlink(self_path, missing_ok=missing_ok)

            adopt2 = {'step': '12-interval2-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt2)
            with mock.patch.object(Path, 'unlink', lock_walls):
                c.retire_adopted_interval_scratch('interval2', {}, adopt2)
            c.passed(adopt2)
            self.assertTrue(walls.is_file())

            # Clean PASS extension (--extend-to 3): final checkpoint includes walls; settle() must accept it cleanly.
            c_ext = self._make_chain(root / 'ext', intervals=3)
            c_ext.attempt, c_ext.store, c_ext.queries = c.attempt, c.store, c.queries
            c_ext.trees = {'attempt': c_ext.attempt, 'store': c_ext.store, 'queries': c_ext.queries}
            c_ext.source_intervals = 2
            c_ext.earlier = {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'PASS', 'steps': [adopt1, adopt2]}
            c_ext.journal['steps'] = [dict(adopt2, reused_from={'path': 'earlier', 'sha256': 'a' * 64})]
            c_ext.checkpoint = adopt2['checkpoint']
            c_ext.journal['resume'] = {'rerun_from': '13-interval3-producer'}
            c_ext.settle()

            # MixedRestart.park() respects checkpoint order too: walls in adopt2's checkpoint is NOT parked as leftover.
            c_mix = self._make_chain(root / 'mix', intervals=3)
            c_mix.attempt, c_mix.store, c_mix.queries = c.attempt, c.store, c.queries
            c_mix.trees = {'attempt': c_mix.attempt, 'store': c_mix.store, 'queries': c_mix.queries}
            c_mix.package_change = {'keeps_heat_faces': True, 'keeps_queries': False, 'keeps_enclosure': False}
            c_mix.earlier = {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'PASS', 'steps': [adopt1, adopt2]}
            c_mix.journal['resume'] = {}
            mr = object.__new__(iv1_chain.MixedRestart)
            mr.chain = c_mix
            mr.aside = root / 'mix_aside'
            mr.origin = {'path': str(c.journal_dir / 'CHAIN-JOURNAL.json'), 'sha256': 'a' * 64}
            mr.groups, mr.intervals, mr.trailing = {}, [], {}
            mr.original_doc = c_mix.earlier
            mr.resuming = False
            mr.deferred = lambda step_name: False
            mr.park()
            self.assertTrue(walls.is_file())
            self.assertFalse((mr.aside / 'queries' / walls.name).exists())

            # Negative control: missing unretired file (or missing locked walls from final checkpoint) is refused.
            walls.unlink()
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'queries files changed or vanished'):
                c_ext.settle()

    def test_shared_pycache_real_reuse_invalidation_and_concurrency(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {'PYTHONDONTWRITEBYTECODE': '1'}):
            root = Path(tmp)
            src = root / 'pkg'
            src.mkdir()
            mod = src / 'sample_mod.py'
            mod.write_text('VALUE = 1\n', encoding='utf-8')
            shared = root / 'localappdata' / 'atlas' / 'pycache'
            probe = f'import sys; sys.path.insert(0, {str(src)!r}); import sample_mod; print(sample_mod.VALUE)'
            base_cmd = [sys.executable, '-X', f'pycache_prefix={shared}', '-s', '-c', probe]
            child_env = iv1_chain.child_environment({})

            # Attempt 1 writes .pyc once into shared cache (0 __pycache__ inside src), even when host sets PYTHONDONTWRITEBYTECODE=1.
            r1 = subprocess.run(base_cmd, env=child_env, capture_output=True, text=True, check=True)
            self.assertEqual(r1.stdout.strip(), '1')
            self.assertFalse((src / '__pycache__').exists())
            pycs_1 = list(shared.rglob('sample_mod.*.pyc'))
            self.assertEqual(len(pycs_1), 1)
            st1 = pycs_1[0].stat()

            # Attempt 2 reuses the exact same .pyc without rewriting or duplicating bytes.
            r2 = subprocess.run(base_cmd, env=child_env, capture_output=True, text=True, check=True)
            self.assertEqual(r2.stdout.strip(), '1')
            pycs_2 = list(shared.rglob('sample_mod.*.pyc'))
            self.assertEqual(len(pycs_2), 1)
            st2 = pycs_2[0].stat()
            self.assertEqual((st2.st_size, st2.st_mtime_ns), (st1.st_size, st1.st_mtime_ns))

            # Source invalidation: editing sample_mod.py transparently recompiles and returns the new value.
            mod.write_text('VALUE = 42  # updated source\n', encoding='utf-8')
            os.utime(mod, (st1.st_mtime + 5, st1.st_mtime + 5))
            r3 = subprocess.run(base_cmd, env=child_env, capture_output=True, text=True, check=True)
            self.assertEqual(r3.stdout.strip(), '42')

            # Concurrent attempts sharing the same pycache_prefix both succeed with zero corruption.
            procs = [subprocess.Popen(base_cmd, env=child_env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                     for _ in range(2)]
            for proc in procs:
                out, err = proc.communicate(timeout=30)
                self.assertEqual(proc.returncode, 0, err)
                self.assertEqual(out.strip(), '42')
            self.assertEqual(len(list(shared.rglob('sample_mod.*.pyc'))), 1)

    def test_settle_allows_retired_queries_on_reader_rollback_and_rejects_unretired(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=2)
            k_e1, k_q1, k_carry = 'a' * 64, 'b' * 64, 'c' * 64
            b2 = f'{k_e1}.enclosure-bounds.b2frame'
            qlog = f'{k_q1}.0001.queries.log'
            carry = f'{k_carry}.0001.end-carry.log'
            (c.queries / b2).write_bytes(b'old-b2frame')
            (c.queries / qlog).write_bytes(b'old-qlog')
            (c.queries / carry).write_bytes(b'kept-end-carry')

            # Producer checkpoint recorded before adopt (lists b2, qlog, carry).
            prod_step = {'step': '5-interval-producer', 'status': 'SEALED'}
            c.journal['steps'].append(prod_step)
            c.passed(prod_step)

            # Later adopt retired b2 and qlog; interval 2 even recreated qlog with a different size.
            (c.queries / b2).unlink()
            (c.queries / qlog).write_bytes(b'new-interval2-qlog-different-size')
            adopt_step = {
                'step': '8-interval-adopt',
                'status': iv1_chain.ADOPTED,
                'checkpoint': prod_step['checkpoint'],
                'retired_queries': [b2, qlog],
            }
            c.earlier = {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'PASS', 'steps': [prod_step, adopt_step]}
            c.checkpoint = prod_step['checkpoint']
            c.journal['resume'] = {'rerun_from': '6-interval-reader'}
            c.settle()  # Must not raise 'queries files changed or vanished'

            # Multi-hop crashed rollback: j2 stopped before re-adopting; j3 resumes from j2 and still settles cleanly.
            self.assertEqual(c.journal['resume']['retired_queries'], sorted([b2, qlog]))
            c3 = self._make_chain(root / 'hop3', intervals=2)
            c3.attempt, c3.store, c3.queries = c.attempt, c.store, c.queries
            c3.trees = {'attempt': c3.attempt, 'store': c3.store, 'queries': c3.queries}
            c3.earlier = {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'STOPPED',
                          'steps': [prod_step], 'resume': copy.deepcopy(c.journal['resume'])}
            c3.checkpoint = prod_step['checkpoint']
            c3.journal['resume'] = {'rerun_from': '6-interval-reader'}
            c3.settle()

            # Negative control: vanishing an UNRETIRED file (end-carry.log) still raises ChainStop.
            (c.queries / carry).unlink()
            with self.assertRaisesRegex(iv1_chain.ChainStop, 'queries files changed or vanished'):
                c.settle()

    def test_end_carry_framed_log_entries_survive_adoption_retirement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=2)
            k_carry, k_q1, k_iface = '5' * 64, '6' * 64, '4' * 64
            carry_path = c.queries / f'{k_carry}.0001.end-carry.log'
            qlog_path = c.queries / f'{k_q1}.0001.queries.log'
            iface_path = c.queries / f'{k_iface}.interfaces.log'
            marks = dict(magic=b'ATEC001\n', commit_magic=b'ATCCMT1\n',
                         max_binding=4096, max_payload=65536)
            expected = {
                f'{{"carry":{idx}}}'.encode('ascii'): (f'{{"value":{idx}}}'.encode('ascii') * 200)
                for idx in range(12)
            }
            log = SP.FramedLog(carry_path, **marks).open()
            try:
                for binding, payload in expected.items():
                    log.append(binding, payload)
                log.flush()
            finally:
                log.close()
            qlog_path.write_bytes(b'within-interval-queries')
            iface_path.write_bytes(b'within-interval-interfaces')

            adopt1 = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt1)
            c.retire_adopted_interval_scratch('interval', {}, adopt1)
            c.passed(adopt1)

            self.assertFalse(qlog_path.exists())
            self.assertFalse(iface_path.exists())
            self.assertTrue(carry_path.is_file())
            found = {}
            count, _, tail = SP.FramedLog.scan_entries(
                carry_path, on_entry=lambda key, *place: found.update({key: place}), **marks)
            self.assertEqual(count, len(expected))
            self.assertEqual(tail, 0)
            for binding, payload in expected.items():
                key = hashlib.sha256(binding).digest()
                self.assertEqual(
                    SP.FramedLog.read_entry(carry_path, *found[key], binding, key, verify=True, **marks),
                    payload,
                )

    def test_retire_leaves_locked_file_without_failing_adopted_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=1)
            k_q1, k_iface = '6' * 64, '4' * 64
            locked = c.queries / f'{k_q1}.0001.queries.log'
            unlocked = c.queries / f'{k_iface}.interfaces.log'
            locked.write_bytes(b'locked')
            unlocked.write_bytes(b'unlocked')
            real_unlink = Path.unlink

            def flaky_unlink(self_path, missing_ok=False):
                if self_path == locked:
                    raise PermissionError('transient lock')
                return real_unlink(self_path, missing_ok=missing_ok)

            adopt1 = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt1)
            with mock.patch.object(Path, 'unlink', flaky_unlink):
                c.retire_adopted_interval_scratch('interval', {}, adopt1)
            c.passed(adopt1)
            self.assertTrue(locked.is_file())
            self.assertFalse(unlocked.exists())
            self.assertEqual(adopt1['retired_queries'], [unlocked.name])

            # Transient lock clears before interval 2 adopts: next-adopt sweep retries and removes it.
            adopt2 = {'step': '12-interval2-adopt', 'status': iv1_chain.ADOPTED}
            c.journal['steps'].append(adopt2)
            c.retire_adopted_interval_scratch('interval2', {}, adopt2)
            c.passed(adopt2)
            self.assertFalse(locked.exists())
            self.assertIn(locked.name, adopt2['retired_queries'])

    def test_interruption_just_after_adopt_mid_cleanup_resumes_and_completes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            c = self._make_chain(root, intervals=1)
            k_q1, k_p1, k_carry = '6' * 64, '7' * 64, '5' * 64
            f1 = c.queries / f'{k_q1}.0001.queries.cache'
            f2 = c.queries / f'{k_p1}.0001.psup.log'
            carry = c.queries / f'{k_carry}.0001.end-carry.cache'
            f1.write_bytes(b'cache-1')
            f2.write_bytes(b'legacy-log-2')
            carry.write_bytes(b'keep-carry')

            # Finalise checkpoint before adopt lists all three files.
            fin_step = {'step': '7-interval-finalise', 'status': 'PASS_INTERVAL_INDEPENDENT_REOPEN'}
            c.journal['steps'].append(fin_step)
            c.passed(fin_step)

            # Simulate crash right after durable pre-unlink save + unlinking f1, BEFORE f2 unlinked & BEFORE passed().
            f1.unlink()
            crashed_adopt = {
                'step': '8-interval-adopt',
                'status': iv1_chain.ADOPTED,
                'retired_queries': [f1.name, f2.name],
            }
            c2 = self._make_chain(root / 'resume', intervals=1)
            c2.attempt, c2.store, c2.queries = c.attempt, c.store, c.queries
            c2.trees = {'attempt': c2.attempt, 'store': c2.store, 'queries': c2.queries}
            c2.earlier = {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'INTERRUPTED',
                          'steps': [fin_step, crashed_adopt]}
            c2.checkpoint = fin_step['checkpoint']
            c2.journal['resume'] = {'rerun_from': '8-interval-adopt'}
            c2.settle()  # Must allow f1 already unlinked

            # Resume finishes retiring f2 and preserves both f1 & f2 in adopt['retired_queries'].
            adopt_resume = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c2.journal['steps'].append(adopt_resume)
            c2.retire_adopted_interval_scratch('interval', {}, adopt_resume)
            c2.passed(adopt_resume)
            self.assertFalse(f1.exists())
            self.assertFalse(f2.exists())
            self.assertTrue(carry.is_file())
            self.assertEqual(adopt_resume['retired_queries'], sorted([f1.name, f2.name]))

            # Multi-hop carry across a STOPPED intermediate restart followed by a PASS journal:
            # 1) c_stop settles from crashed_adopt and stops before re-adopting (carrying f1, f2 in resume.retired_queries),
            # 2) c_pass settles from c_stop, runs adopt (f1/f2 already gone), and finishes with status='PASS',
            # 3) a later restart c_late from fin_step against that PASS journal must still settle cleanly.
            def _linked(sub_dir, earlier_doc):
                ch = self._make_chain(root / sub_dir, intervals=1)
                ch.attempt, ch.store, ch.queries = c.attempt, c.store, c.queries
                ch.trees = {'attempt': ch.attempt, 'store': ch.store, 'queries': ch.queries}
                ch.earlier = earlier_doc
                ch.checkpoint = fin_step['checkpoint']
                ch.journal['steps'] = [dict(fin_step, reused_from={'path': 'earlier', 'sha256': 'a' * 64})]
                ch.journal['resume'] = {'rerun_from': '8-interval-adopt'}
                return ch

            c_stop = _linked('hop_stop', {'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'STOPPED',
                                          'steps': [fin_step, crashed_adopt]})
            c_stop.settle()
            j_stop = {**c_stop.journal, 'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'STOPPED'}
            c_pass = _linked('hop_pass', j_stop)
            c_pass.settle()
            adopt_pass = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c_pass.journal['steps'].append(adopt_pass)
            c_pass.retire_adopted_interval_scratch('interval', {}, adopt_pass)
            j_pass = {**c_pass.journal, 'schema': iv1_chain.JOURNAL_SCHEMA, 'status': 'PASS'}
            c_late = _linked('hop_late', j_pass)
            c_late.settle()

    def test_retire_adopted_aside_scratch_keeps_guards_rollback_and_unique_failures(self):
        """#147: adopting an interval retires bulky scratch & duplicate failure dumps in recorded set-aside
        folders while preserving run/reopen guard records (#145), unique failure records, and stray folders."""
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            c1 = self._make_chain(root / 'run1', intervals=1)
            save = root
            c1.attempt, c1.store, c1.queries = save / 'outputs', save / 'store', save / 'queries'
            for d in (c1.attempt, c1.store, c1.queries):
                d.mkdir(parents=True, exist_ok=True)
            c1.profile['output_directory'] = str(c1.attempt)
            c1.profile['store_directory'] = str(c1.store)

            def _seed_aside(name, *, parent_rss, uniq_fail_bytes, dup_fail_bytes):
                aside = save / name
                for rel, data in (
                    ('completed-heat/mesh.mesh-r1.json', b'mesh-scratch'),
                    ('queries/q.end-carry.cache', b'query-scratch'),
                    ('store/interval-0001.sqlite', b'old-sqlite'),
                    ('store/interval-0001.sqlite-wal', b'old-wal'),
                    ('store/reader-verdict-interval-0001.json', b'{"verdict": "kept"}'),
                    ('attempt/run-interval/initial-measurements.sqlite', b'meas-scratch'),
                    ('attempt/run-interval/dev-stage-timing.jsonl', b'timing-scratch'),
                    ('attempt/run-interval/run.check3-samples.jsonl', b'samples-scratch'),
                    ('attempt/run-interval/run.guard.json',
                     json.dumps({'sampled_peak_bytes': {'parent_rss': parent_rss}}).encode('utf-8')),
                    ('attempt/reader-interval/reopen.guard.json',
                     json.dumps({'sampled_peak_bytes': {'parent_rss': 2222}}).encode('utf-8')),
                    ('attempt/run-interval/joint-advance-failure-01.json.gz', uniq_fail_bytes),
                    ('attempt/run-interval/thermal-mesh-failure-01.json.gz', dup_fail_bytes),
                ):
                    p = aside / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(data)
                return aside

            a1 = _seed_aside('a1', parent_rss=5000, uniq_fail_bytes=b'fail-A', dup_fail_bytes=b'dup-X')
            a2 = _seed_aside('a2', parent_rss=4000, uniq_fail_bytes=b'fail-B', dup_fail_bytes=b'dup-X')
            stray = _seed_aside('a99', parent_rss=9000, uniq_fail_bytes=b'fail-Z', dup_fail_bytes=b'dup-X')
            mix_a = save / 'a_mix'
            mix_fail = mix_a / 'trailing' / 'attempt' / 'run-interval' / 'joint-advance-failure-01.json.gz'
            mix_fail.parent.mkdir(parents=True, exist_ok=True)
            mix_fail.write_bytes(b'sole-reopened-mixed-fail')
            mix_prot = mix_a / 'protected-0001' / 'interval-0001.sqlite'
            mix_prot.parent.mkdir(parents=True, exist_ok=True)
            mix_prot.write_bytes(b'rollback-protected')

            j1_path = save / 'attempts' / 'one' / 'journal' / 'CHAIN-JOURNAL.json'
            j1_ref = _write_json(j1_path, {
                'schema': iv1_chain.JOURNAL_SCHEMA,
                'status': 'STOPPED',
                'steps': [],
                'resume': {
                    'leftovers': {'aside': str(a1), 'moved': True},
                    'mixed': {'archive': str(mix_a)},
                },
            })
            c1.earlier = json.loads(j1_path.read_bytes())
            c1.journal['resume'] = {
                'from': {'path': j1_ref['path'], 'sha256': j1_ref['sha256']},
                'leftovers': {'aside': str(a2), 'moved': True},
                'mixed': {'archive': str(mix_a)},
            }

            adopt_entry = {'step': '8-interval-adopt', 'status': iv1_chain.ADOPTED}
            c1.journal['steps'].append(adopt_entry)
            c1.retire_adopted_interval_scratch('interval', {}, adopt_entry)

            for aside in (a1, a2):
                self.assertFalse((aside / 'completed-heat').exists())
                self.assertFalse((aside / 'queries').exists())
                self.assertFalse((aside / 'store' / 'interval-0001.sqlite').exists())
                self.assertFalse((aside / 'store' / 'interval-0001.sqlite-wal').exists())
                self.assertTrue((aside / 'store' / 'reader-verdict-interval-0001.json').is_file())
                self.assertFalse((aside / 'attempt' / 'run-interval' / 'initial-measurements.sqlite').exists())
                self.assertFalse((aside / 'attempt' / 'run-interval' / 'dev-stage-timing.jsonl').exists())
                self.assertFalse((aside / 'attempt' / 'run-interval' / 'run.check3-samples.jsonl').exists())
                self.assertTrue((aside / 'attempt' / 'run-interval' / 'run.guard.json').is_file())
                self.assertTrue((aside / 'attempt' / 'reader-interval' / 'reopen.guard.json').is_file())
            # Both unique failure dumps kept; duplicate in a2 retired while original in a1 stays
            self.assertTrue((a1 / 'attempt' / 'run-interval' / 'joint-advance-failure-01.json.gz').is_file())
            self.assertTrue((a2 / 'attempt' / 'run-interval' / 'joint-advance-failure-01.json.gz').is_file())
            self.assertTrue((a1 / 'attempt' / 'run-interval' / 'thermal-mesh-failure-01.json.gz').is_file())
            self.assertFalse((a2 / 'attempt' / 'run-interval' / 'thermal-mesh-failure-01.json.gz').exists())
            # Reopened mixed restart sharing mix_a across both journals keeps its sole failure dump & rollback archive
            self.assertEqual(mix_fail.read_bytes(), b'sole-reopened-mixed-fail')
            self.assertEqual(mix_prot.read_bytes(), b'rollback-protected')
            # Stray unreferenced folder completely untouched
            self.assertTrue((stray / 'completed-heat' / 'mesh.mesh-r1.json').is_file())
            self.assertTrue((stray / 'store' / 'interval-0001.sqlite').is_file())
            # dev786 booking lookup still reads the preserved guard records across a1 and a2
            attempts = chain_restart._saved_attempts(c1.journal, c1.profile, None)
            booking = chain_restart._saved_peak_booking(attempts, str(save), 1, 'run')
            self.assertEqual(booking['bytes'], 5000)

            # Windows junctions (top-level or nested inside a set-aside tree) must never be traversed or delete outside files
            if os.name == 'nt':
                outside = Path(tempfile.mkdtemp())
                try:
                    keep = outside / 'keep.txt'
                    keep.write_text('do-not-delete', encoding='utf-8')
                    # 1) queries itself is a junction pointing outside the save
                    j1_dir = save / 'a_j1'
                    j1_dir.mkdir()
                    subprocess.run(['cmd', '/c', 'mklink', '/J', str(j1_dir / 'queries'), str(outside)],
                                   check=True, stdout=subprocess.DEVNULL)
                    iv1_chain._retire_tree(j1_dir / 'queries', str(save))
                    self.assertTrue(keep.is_file())
                    # 2) a junction sits inside queries alongside a regular file
                    j2_q = save / 'a_j2' / 'queries'
                    j2_q.mkdir(parents=True)
                    (j2_q / 'local.cache').write_bytes(b'retire-me')
                    subprocess.run(['cmd', '/c', 'mklink', '/J', str(j2_q / 'nested'), str(outside)],
                                   check=True, stdout=subprocess.DEVNULL)
                    iv1_chain._retire_tree(j2_q, str(save))
                    self.assertTrue(keep.is_file())
                    self.assertFalse((j2_q / 'local.cache').exists())
                finally:
                    for j in (save / 'a_j1' / 'queries', save / 'a_j2' / 'queries' / 'nested'):
                        if os.path.lexists(j):
                            os.rmdir(j)
                    shutil.rmtree(outside, ignore_errors=True)


if __name__ == '__main__':
    unittest.main()
