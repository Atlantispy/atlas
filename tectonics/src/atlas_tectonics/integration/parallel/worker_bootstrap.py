"""Pressure worker start: the parent writes startup.json and starts the child; the child sets sys.path from it.

No scientific code is imported by this file's ordinary import.
"""
import json
import os
from pathlib import Path
import sys


MODULE = "atlas_tectonics.integration.parallel.worker_bootstrap"
WORKER = "atlas_tectonics.integration.parallel.worker"
SCHEMA = "atlas.private.pressure-worker-startup.r2"
MAX_STARTUP_BYTES = 1 << 20
PYTHON_ENV = {"PYTHONHASHSEED": "0"}
THREAD_ENV = {"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"}
# The child has no PYTHONPATH (the allow-list forbids it), so a stub sets sys.path from the record before
# anything of ours is imported. Arguments, including paths with spaces, stay individual Popen list elements.
ENTRY = (
    "import json,sys;"
    "len(sys.argv)==5 and sys.argv[2:4]==['-m',"
    f"'{WORKER}'] or sys.exit('worker supervision command marker mismatch');"
    "sys.path[:]=json.load(open(sys.argv[1],'rb'))['paths'];"
    f"import {MODULE} as m;"
    "m.run_worker(sys.argv[1],sys.argv[4])"
)


def _require(condition, message):
    if not condition:
        raise ValueError(message)


def _path(value):
    path = Path(value)
    return path.resolve()


def _ordinary(path):
    target = None
    for item in (path, *path.parents):
        info = item.lstat()
        if item == path:
            target = info
    return target


def _pairs(values):
    result = {}
    for key, value in values:
        result[key] = value
    return result


def _json(raw):
    def invalid(value):
        raise ValueError("non-finite worker startup JSON: " + value)
    return json.loads(raw, object_pairs_hook=_pairs, parse_constant=invalid)


def _encode(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    return raw


def _runtime():
    return {
        "executable": str(Path(sys.executable).resolve()),
        "version": sys.version,
        "flags": list(sys.flags),
        "xoptions": dict(sys._xoptions),
        "warnoptions": list(sys.warnoptions),
        "prefix": sys.prefix,
        "base_prefix": sys.base_prefix,
    }


def _validate_interpreter():
    _require(sys.flags.no_user_site and sys.flags.safe_path
             and not sys.flags.hash_randomization
             and not sys.flags.ignore_environment and not sys.flags.isolated,
             "worker startup requires -s -P and seed zero")
    present = {key: value for key, value in os.environ.items() if key.upper().startswith("PYTHON")}
    if present.get("PYTHONDONTWRITEBYTECODE") == "1":
        present.pop("PYTHONDONTWRITEBYTECODE")  # Legacy launches carried -B and this variable.
    _require(present == PYTHON_ENV, "worker startup Python environment differs from selected allowlist")
    _require(all(os.environ.get(key) == value for key, value in THREAD_ENV.items()),
             "worker startup requires single-threaded BLAS/OpenMP")


def _paths():
    # A non-existing absolute standard-library zip path is normal on Windows.
    # No empty/cwd/relative entry is admitted and order is retained exactly.
    return [str(_path(item)) for item in sys.path]


def bytecode_options(*, protect_sources=False):
    """Carry the interpreter cache selection to a child."""
    prefix = sys.pycache_prefix
    options = ["-B"] if sys.flags.dont_write_bytecode or (protect_sources and prefix is None) else []
    if prefix is not None:
        options.extend(("-X", f"pycache_prefix={prefix}"))
    return options


PIECE_TIMES = "ATLAS_PIECE_TIMES"    # tells a kept worker to report the time of each request of a batch


def clean_child_env(*, numba_cache_dir=None, j3_cache_key=None, piece_times=False):
    """Return a clean child environment, stripping ambient PYTHON*/NUMBA_*/ATLAS_J3_*/ATLAS_WIDTH_SCAN_*/ATLAS_PIECE_TIMES."""
    if j3_cache_key is not None and numba_cache_dir is None:
        raise ValueError("j3_cache_key requires an explicit numba_cache_dir")
    env = {
        key: value for key, value in os.environ.items()
        if not key.upper().startswith(("PYTHON", "NUMBA_", "ATLAS_J3_", "ATLAS_WIDTH_SCAN_", PIECE_TIMES))
    }
    env.update(PYTHON_ENV)
    env.update(THREAD_ENV)
    if piece_times:
        env[PIECE_TIMES] = "1"
    if numba_cache_dir is not None:
        cache_path = os.fspath(numba_cache_dir)
        if not cache_path or not os.path.isabs(cache_path) or not os.path.isdir(cache_path):
            raise ValueError("worker numba_cache_dir must be an existing absolute directory")
        env["NUMBA_CACHE_DIR"] = cache_path
        env["NUMBA_NUM_THREADS"] = "1"
        env["ATLAS_J3_COMPILED_CACHE"] = cache_path
        if j3_cache_key is not None:
            if not isinstance(j3_cache_key, str) or not j3_cache_key:
                raise ValueError("j3_cache_key must be a non-empty string")
            env["ATLAS_J3_CACHE_KEY"] = j3_cache_key
    return env


def launch(directory, *, numba_cache_dir=None, j3_cache_key=None, piece_times=False):
    """Create a bounded startup record and return command/env; never spawn."""
    _validate_interpreter()
    job = _path(str(directory))
    _ordinary(job)
    state = {"schema": SCHEMA, "paths": _paths(), "runtime": _runtime(), "directory": str(job)}
    startup = job / "startup.json"
    # Existing dispatch directories are one-shot. Never replace an old launch.
    with startup.open("xb") as stream:
        stream.write(_encode(state))
    # _Child._worker_record recognises exactly this last-three-argument marker, including the owned directory.
    return [sys.executable, *bytecode_options(), "-s", "-P", "-c", ENTRY,
            str(startup), "-m", WORKER, str(job)], clean_child_env(
                numba_cache_dir=numba_cache_dir, j3_cache_key=j3_cache_key, piece_times=piece_times)


def run_worker(startup_path, marker_directory):
    """Child entry, after the stub has set sys.path: check the record, then run the worker module."""
    startup = _path(startup_path)
    state = _json(startup.read_bytes())
    job = _path(state["directory"])
    import runpy
    sys.argv = [WORKER, str(job)]
    runpy.run_module(WORKER, run_name="__main__", alter_sys=True)
