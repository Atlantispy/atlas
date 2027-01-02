"""Shared process-wide Numba disk-cache lock and lifecycle helpers.

Serialises mutations to process-wide ``NUMBA_CACHE_DIR`` / ``numba.config.CACHE_DIR``
and load-only deserialisation across J-3 (``compiled_leaf_limbs`` / ``compiled_leaf_jets``),
the compiled record codec (``compiled_record_codec``), and the compiled record emitter
(``compiled_record_emitter``).

Plain import uses only standard-library modules and never imports ``numba``, ``llvmlite``,
``numpy``, or heavy codec/geometry modules.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Sequence
from concurrent.futures import CancelledError
from pathlib import Path
from typing import Any

from atlas_shared.errors import AtlasError
from atlas_shared.execution.budgets import MemoryLimitError

PROVENANCE_FILENAME = 'cache-provenance.json'
CACHE_LOCK = threading.RLock()


class RouteError(RuntimeError, AtlasError):
    """Internal marker carrying a stable, path-free fallback reason code."""

    def __init__(self, reason_code: str, detail: str = '') -> None:
        self.reason_code = reason_code
        super().__init__(detail or reason_code)


def raise_fatal(error: BaseException, *extra: type[BaseException]) -> None:
    """Do not turn cancellation or resource refusal into a second compilation."""
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        if isinstance(current, (MemoryError, MemoryLimitError, CancelledError, InterruptedError, *extra)):
            raise current
        seen.add(id(current))
        for linked in (current.__context__, current.__cause__):
            if linked is not None:
                pending.append(linked)


def fallback_route_reason(error: BaseException) -> str:
    """Return a stable, path-free ``unavailable:<code|Type>`` string for diagnostics."""
    if isinstance(error, RouteError):
        return f'unavailable:{error.reason_code}'
    return f'unavailable:{type(error).__name__}'


def _module_roots(mod: Any) -> tuple[Path, ...]:
    if mod_file := getattr(mod, '__file__', None):
        return (Path(mod_file).resolve().parent,)
    return tuple(Path(p).resolve() for p in (getattr(mod, '__path__', None) or ()))


def _package_roots() -> tuple[Path, ...]:
    import atlas_shared
    import atlas_tectonics

    return (*_module_roots(atlas_tectonics), *_module_roots(atlas_shared))


def protected_package_roots() -> tuple[Path, ...]:
    """Package and source roots where Numba disk caches must never be written."""
    return tuple(dict.fromkeys(
        root
        for pkg in _package_roots()
        for root in (pkg, pkg.parent)
    ))


def package_search_paths() -> list[str]:
    """Deduplicated import roots for isolated child prewarm subprocesses."""
    return list(dict.fromkeys((
        *(str(pkg.parent) for pkg in _package_roots()),
        *(p for p in sys.path if p),
    )))


def default_cache_root(name: str, *, env_var: str | None = None) -> Path:
    """User-owned shared cache root outside pinned/hashed package trees."""
    override = os.environ.get(env_var) if env_var else None
    if override:
        return Path(override).resolve()
    base = os.environ.get('LOCALAPPDATA') or os.environ.get('XDG_CACHE_HOME')
    root = Path(base) if base else (Path.home() / '.cache')
    return (root / 'atlas' / name).resolve()


def is_safe_cache_dir(cache_dir: str | os.PathLike[str]) -> bool:
    """True when ``cache_dir`` is an explicit directory outside pinned/hashed package trees."""
    try:
        resolved = Path(cache_dir).resolve()
    except (OSError, ValueError):
        return False
    if '__pycache__' in resolved.parts:
        return False
    for root in protected_package_roots():
        if resolved == root or resolved.is_relative_to(root):
            return False
    return True


def _numba_config() -> Any:
    import numba

    return numba.config


def rebind_cache_dir(dispatchers: Sequence[Any], cache_dir: str | os.PathLike[str]) -> str:
    """Bind only the requested locator, even when Numba cannot write there."""
    cfg = _numba_config()
    target = os.fspath(cache_dir)
    with CACHE_LOCK:
        saved_env = os.environ.get('NUMBA_CACHE_DIR')
        saved_cfg = cfg.CACHE_DIR
        saved_locators = cfg.CACHE_LOCATOR_CLASSES
        try:
            cfg.CACHE_LOCATOR_CLASSES = 'UserProvidedCacheLocator'
            os.environ['NUMBA_CACHE_DIR'] = target
            cfg.CACHE_DIR = target
            for fn in dispatchers:
                fn.enable_caching()
        except BaseException:
            if saved_env is None:
                os.environ.pop('NUMBA_CACHE_DIR', None)
            else:
                os.environ['NUMBA_CACHE_DIR'] = saved_env
            cfg.CACHE_DIR = saved_cfg
            raise
        finally:
            cfg.CACHE_LOCATOR_CLASSES = saved_locators
    return target


class _CacheOnlyCompilerProxy:
    """Compiler proxy that refuses JIT compilation so cache misses fail fast without writes."""

    def __init__(self, label: str, name: str) -> None:
        self._label = label
        self._name = name

    def compile(self, *args: Any, **kwargs: Any) -> Any:
        raise FileNotFoundError(f'{self._label} cache miss for {self._name}')


@contextlib.contextmanager
def cache_load_only(dispatchers: Sequence[Any], *, label: str):
    """Force every dispatcher to load from disk cache only under ``CACHE_LOCK``."""
    with CACHE_LOCK:
        saved = [(fn, fn._compiler) for fn in dispatchers]
        for fn, _ in saved:
            fn._compiler = _CacheOnlyCompilerProxy(label, fn.__name__)
        try:
            yield
        finally:
            for fn, orig in saved:
                fn._compiler = orig


def disable_compile(
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any] = (),
    *,
    label: str,
    require_entrypoints: bool = True,
) -> list[str]:
    """Lock compilation on every populated dispatcher after warmup/load under ``CACHE_LOCK``."""
    with CACHE_LOCK:
        if require_entrypoints:
            missing = [fn.__name__ for fn in entrypoints if not fn.signatures]
            if missing:
                raise RuntimeError(f'{label} entrypoints not warmed: {missing}')
        locked: list[str] = []
        for fn in dispatchers:
            if fn.signatures:
                fn.disable_compile()
                locked.append(fn.__name__)
        return locked


def _standalone_source_identity(paths: Sequence[Path]) -> str:
    parts = [hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]
    return hashlib.sha256(':'.join(parts).encode('ascii')).hexdigest()


def cache_provenance(
    *,
    schema: str,
    source_paths: Sequence[str | os.PathLike[str]],
    source_identity: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Return ``(cache_key, provenance_dict)`` bound to source location/stamp + toolchain + target."""
    import llvmlite
    import llvmlite.binding as llvm_binding
    import numba
    import numpy as np

    from atlas_tectonics.integration.reuse import ExecutionContext

    resolved_paths = [Path(p).resolve() for p in source_paths]
    if not resolved_paths:
        raise ValueError('source_paths must be non-empty')
    resolved_source = _standalone_source_identity(resolved_paths) if source_identity is None else str(source_identity)
    source_kind = 'standalone-sha256' if source_identity is None else 'explicit'
    sources_meta = []
    for p in resolved_paths:
        st = p.stat()
        sources_meta.append({
            'path': str(p),
            'mtime_ns': st.st_mtime_ns,
            'size': st.st_size,
        })
    exec_identity = ExecutionContext('numba').identity
    features = llvm_binding.get_host_cpu_features().flatten()
    config_flags = {
        'CPU_NAME': str(getattr(numba.config, 'CPU_NAME', '') or ''),
        'CPU_FEATURES': str(getattr(numba.config, 'CPU_FEATURES', '') or ''),
        'DISABLE_JIT': bool(getattr(numba.config, 'DISABLE_JIT', False)),
        'OPT': str(getattr(numba.config, 'OPT', '')),
        'DEBUG': bool(getattr(numba.config, 'DEBUG', False)),
        'BOUNDSCHECK': getattr(numba.config, 'BOUNDSCHECK', None),
        'ENABLE_AVX': bool(getattr(numba.config, 'ENABLE_AVX', True)),
        'DISABLE_INTEL_SVML': bool(getattr(numba.config, 'DISABLE_INTEL_SVML', False)),
    }
    meta: dict[str, Any] = {
        'schema': schema,
        'source_identity': resolved_source,
        'source_kind': source_kind,
        'sources': sources_meta,
        'execution_context': 'numba',
        'execution_identity': exec_identity,
        'python_version': list(sys.version_info[:3]),
        'python_implementation': sys.implementation.name,
        'sys_platform': sys.platform,
        'machine': platform.machine(),
        'numpy_version': np.__version__,
        'numba_version': numba.__version__,
        'llvmlite_version': llvmlite.__version__,
        'llvm_version': list(llvm_binding.llvm_version_info),
        'target_triple': llvm_binding.get_default_triple(),
        'host_cpu_name': llvm_binding.get_host_cpu_name(),
        'host_cpu_features': features if isinstance(features, str) else sorted(features.items()),
        'numba_config': config_flags,
    }
    encoded = json.dumps(meta, sort_keys=True, separators=(',', ':')).encode('utf-8')
    cache_key = hashlib.sha256(encoded).hexdigest()
    return cache_key, meta


def cache_generation(
    *,
    schema: str,
    source_paths: Sequence[str | os.PathLike[str]],
    source_identity: str | None = None,
) -> str:
    """Return only the 64-hex ``cache_key`` (without reading kernel files when ``source_identity`` is given)."""
    return cache_provenance(schema=schema, source_paths=source_paths, source_identity=source_identity)[0]


def validate_artifact_inventory(
    artifact_hashes: dict[str, Any],
    *,
    module_prefix: str,
    entrypoints: Sequence[Any],
    label: str,
) -> None:
    """Qualify the compiled .nbi/.nbc entrypoint coverage over an ``artifact_sha256`` map."""
    if len(artifact_hashes) < 2 * len(entrypoints):
        raise ValueError(f'{label} Numba cache provenance missing artifact_sha256 digest map')
    prefix = f'{module_prefix}.'
    nbi_names = {
        Path(rel).name.split('.', 2)[1].split('-', 1)[0]
        for rel in artifact_hashes
        if Path(rel).name.startswith(prefix) and rel.endswith('.nbi')
    }
    missing_nbi = [fn.__name__ for fn in entrypoints if fn.__name__ not in nbi_names]
    if missing_nbi:
        raise FileNotFoundError(f'Numba cache missing pre-warmed entrypoints: {missing_nbi}')
    nbc_count = sum(
        1 for rel in artifact_hashes
        if Path(rel).name.startswith(prefix) and rel.endswith('.nbc')
    )
    if nbc_count < len(entrypoints):
        raise FileNotFoundError(f'Numba cache missing .nbc machine objects ({nbc_count} < {len(entrypoints)})')


def verify_cache_dir(
    cache_dir: str | os.PathLike[str],
    *,
    schema: str,
    source_paths: Sequence[str | os.PathLike[str]],
    module_prefix: str,
    entrypoints: Sequence[Any],
    label: str,
    expected_key: str | None = None,
    source_identity: str | None = None,
    require_dir_name: bool = True,
) -> dict[str, Any]:
    """Offline build/qualification: verify ``cache_dir`` provenance and compiled artefacts."""
    path = Path(cache_dir)
    if not path.is_dir():
        raise FileNotFoundError(f'Numba cache directory does not exist: {path}')
    resolved = path.resolve()
    if not is_safe_cache_dir(resolved):
        raise PermissionError(f'Numba cache directory must stay outside package trees: {resolved}')
    expected, meta = cache_provenance(schema=schema, source_paths=source_paths, source_identity=source_identity)
    if require_dir_name and resolved.name != expected:
        raise ValueError(f'Numba cache directory name {resolved.name!r} != cache_key {expected!r}')
    if expected_key is not None and expected_key != expected:
        raise ValueError(f'Requested cache key {expected_key!r} != expected {expected!r}')
    prov_path = resolved / PROVENANCE_FILENAME
    if not prov_path.is_file():
        raise FileNotFoundError(f'Missing cache provenance file: {prov_path}')
    prov = json.loads(prov_path.read_text(encoding='utf-8'))
    if not isinstance(prov, dict) or prov.get('schema') != schema:
        raise ValueError(f'Invalid {label} Numba cache provenance schema')
    if prov.get('cache_key') != expected or prov.get('self_test_passed') is not True:
        raise ValueError(f'{label} Numba cache provenance key or self-test status mismatch')
    if prov.get('execution_identity') != meta['execution_identity']:
        raise ValueError(f'{label} Numba cache ExecutionContext identity mismatch')
    for key in ('source_identity', 'source_kind', 'sources',
                'numba_version', 'numpy_version', 'llvmlite_version', 'llvm_version',
                'target_triple', 'host_cpu_name', 'host_cpu_features', 'numba_config'):
        if prov.get(key) != meta[key]:
            raise ValueError(f'{label} Numba cache metadata mismatch for {key}')
    artifact_hashes = prov.get('artifact_sha256')
    if not isinstance(artifact_hashes, dict):
        raise TypeError(f'{label} Numba cache provenance missing artifact_sha256 digest map')
    validate_artifact_inventory(artifact_hashes, module_prefix=module_prefix, entrypoints=entrypoints, label=label)
    actual_files = {
        p.relative_to(resolved).as_posix(): p
        for p in resolved.rglob('*')
        if p.is_file() and p.name != PROVENANCE_FILENAME and not p.name.startswith(f'{PROVENANCE_FILENAME}.tmp.')
    }
    if set(actual_files) != set(artifact_hashes):
        raise ValueError(f'{label} Numba cache files do not match artifact_sha256 inventory')
    for rel, artifact_path in actual_files.items():
        expected_digest = artifact_hashes[rel]
        if not isinstance(expected_digest, str) or hashlib.sha256(artifact_path.read_bytes()).hexdigest() != expected_digest:
            raise ValueError(f'{label} Numba cache artifact SHA-256 mismatch for {rel}')
    return prov


def _publish_cache_dir(
    cache_dir: Path,
    *,
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any],
    compile_fn: Callable[[], None],
    build_marker: Callable[[Path], dict[str, Any]],
    label: str,
    staging_prefix: str,
    lock: bool,
    rebind_final: bool,
) -> tuple[str, dict[str, Any]]:
    """Publish one generation atomically, adopting a competing publisher's completed directory."""
    staging_dir = cache_dir.parent / f'.{staging_prefix}-{os.getpid()}-{uuid.uuid4().hex[:8]}'
    staging_dir.mkdir(parents=True, exist_ok=False)
    with CACHE_LOCK:
        try:
            rebind_cache_dir(dispatchers, staging_dir)
            compile_fn()
            marker = build_marker(staging_dir)
            (staging_dir / PROVENANCE_FILENAME).write_text(
                json.dumps(marker, indent=2, sort_keys=True),
                encoding='utf-8',
            )
            try:
                os.replace(staging_dir, cache_dir)
            except OSError:
                winner = cache_dir / PROVENANCE_FILENAME
                if not winner.is_file():
                    raise
                marker = json.loads(winner.read_text(encoding='utf-8'))
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
        if rebind_final:
            rebind_cache_dir(dispatchers, cache_dir)
        if lock:
            disable_compile(dispatchers, entrypoints, label=label, require_entrypoints=True)
    return str(cache_dir), marker


def _safe_generation_dir(root: Path, cache_key: str) -> Path:
    cache_dir = root / cache_key
    if not is_safe_cache_dir(cache_dir):
        raise RouteError('unsafe_cache_dir', f'Numba cache directory must stay outside package trees: {cache_dir}')
    return cache_dir


def prewarm_cache(
    cache_root: str | os.PathLike[str],
    *,
    schema: str,
    source_paths: Sequence[str | os.PathLike[str]],
    module_prefix: str,
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any],
    self_test: Callable[[], None],
    label: str,
    staging_prefix: str,
    lock: bool = False,
    source_identity: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build/qualification only: compile in private sibling staging dir, test, seal, and atomically rename."""
    if _numba_config().DISABLE_JIT:
        raise RouteError('jit_disabled', f'Cannot prewarm {label} Numba cache when NUMBA_DISABLE_JIT is enabled')
    cache_key, meta = cache_provenance(schema=schema, source_paths=source_paths, source_identity=source_identity)
    cache_dir = _safe_generation_dir(Path(cache_root).resolve(), cache_key)

    def build_marker(staging_dir: Path) -> dict[str, Any]:
        artifact_sha256 = {
            p.relative_to(staging_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(staging_dir.rglob('*'))
            if p.is_file() and p.name != PROVENANCE_FILENAME and not p.name.startswith(f'{PROVENANCE_FILENAME}.tmp.')
        }
        validate_artifact_inventory(artifact_sha256, module_prefix=module_prefix, entrypoints=entrypoints, label=label)
        return {
            **meta,
            'cache_key': cache_key,
            'self_test_passed': True,
            'entrypoints': [fn.__name__ for fn in entrypoints],
            'artifact_sha256': artifact_sha256,
        }

    return _publish_cache_dir(
        cache_dir, dispatchers=dispatchers, entrypoints=entrypoints, compile_fn=self_test,
        build_marker=build_marker, label=label, staging_prefix=staging_prefix, lock=lock, rebind_final=True,
    )


def ensure_warm_cache_with_key(
    cache_root: str | os.PathLike[str],
    *,
    cache_key_fn: Callable[[str | None], str],
    prewarm_module: str,
    prewarm_attr: str = 'prewarm_cache',
    label: str,
    source_identity: str | None = None,
    env_source_identity: str | None = None,
) -> tuple[str, str]:
    """Select immutable ``(cache_dir, cache_key)`` under ``cache_root``; warm in isolated subprocess if absent."""
    from atlas_tectonics.integration.parallel.worker_bootstrap import (
        bytecode_options,
        clean_child_env,
    )

    if _numba_config().DISABLE_JIT:
        raise RouteError('jit_disabled', f'Cannot prewarm {label} Numba cache when NUMBA_DISABLE_JIT is enabled')
    resolved_source = (
        source_identity if source_identity is not None
        else ((os.environ.get(env_source_identity) or None) if env_source_identity else None)
    )
    cache_key = cache_key_fn(resolved_source)
    root_path = Path(cache_root).resolve()
    cache_dir = _safe_generation_dir(root_path, cache_key)
    prov_path = cache_dir / PROVENANCE_FILENAME
    if prov_path.is_file():
        return str(cache_dir), cache_key

    search_paths = package_search_paths()
    script = (
        f'import importlib, sys\n'
        f'sys.path[:0] = {search_paths!r}\n'
        f'mod = importlib.import_module({prewarm_module!r})\n'
        f'getattr(mod, {prewarm_attr!r})({str(root_path)!r}, lock=False, source_identity={resolved_source!r})\n'
    )
    env = clean_child_env()
    env['NUMBA_NUM_THREADS'] = '1'
    subprocess.run(
        [sys.executable, *bytecode_options(protect_sources=True), '-s', '-P', '-c', script],
        env=env,
        check=True,
    )
    return str(cache_dir), cache_key


def ensure_warm_cache(
    cache_root: str | os.PathLike[str],
    *,
    schema: str,
    source_paths: Sequence[str | os.PathLike[str]],
    prewarm_module: str,
    prewarm_attr: str = 'prewarm_cache',
    label: str,
    source_identity: str | None = None,
    env_source_identity: str | None = None,
) -> tuple[str, str]:
    """Select immutable ``(cache_dir, cache_key)`` under ``cache_root``; warm in isolated subprocess if absent."""
    return ensure_warm_cache_with_key(
        cache_root,
        cache_key_fn=lambda src: cache_generation(
            schema=schema,
            source_paths=source_paths,
            source_identity=src,
        ),
        prewarm_module=prewarm_module,
        prewarm_attr=prewarm_attr,
        label=label,
        source_identity=source_identity,
        env_source_identity=env_source_identity,
    )


def _load_cached_route(
    cache_dir: Path,
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any],
    load_entrypoints: Callable[[], None],
    label: str,
    lock: bool,
) -> None:
    """Bind an already selected directory under the caller's CACHE_LOCK."""
    rebind_cache_dir(dispatchers, cache_dir)
    if lock:
        try:
            with cache_load_only(dispatchers, label=label):
                load_entrypoints()
        except FileNotFoundError as err:
            raise RouteError('cache_miss', f'{label} Numba cache miss during load') from err
        try:
            disable_compile(dispatchers, entrypoints, label=label, require_entrypoints=True)
        except Exception as err:
            raise RouteError('compile_lock_failed', f'{label} failed to lock Numba entrypoints') from err


def populate_cached_route(
    cache_root: str | os.PathLike[str],
    *,
    cache_key: str,
    meta: dict[str, Any],
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any],
    compile_entrypoints: Callable[[], None],
    label: str,
    staging_prefix: str,
) -> str:
    """Load or compile one generation under the caller's CACHE_LOCK with JIT enabled."""
    cfg = _numba_config()
    saved_env = os.environ.get('NUMBA_CACHE_DIR')
    saved_cfg = cfg.CACHE_DIR
    try:
        return _populate_route(cache_root, cache_key, meta, dispatchers, entrypoints,
                               compile_entrypoints, label, staging_prefix)
    finally:
        if saved_env is None:
            os.environ.pop('NUMBA_CACHE_DIR', None)
        else:
            os.environ['NUMBA_CACHE_DIR'] = saved_env
        cfg.CACHE_DIR = saved_cfg


def _populate_route(cache_root, cache_key, meta, dispatchers, entrypoints,
                    compile_entrypoints, label, staging_prefix):
    cache_dir = _safe_generation_dir(Path(cache_root), cache_key)
    if (cache_dir / PROVENANCE_FILENAME).is_file():
        _load_cached_route(cache_dir, dispatchers, entrypoints, compile_entrypoints, label, lock=True)
        return 'compiled:numba:disk-hit'

    def build_marker(_staging_dir: Path) -> dict[str, Any]:
        return {
            'schema': meta['schema'],
            'cache_key': cache_key,
            'compile_only': True,
            'self_test_passed': False,
            'entrypoints': [fn.__name__ for fn in entrypoints],
        }

    _publish_cache_dir(
        cache_dir, dispatchers=dispatchers, entrypoints=entrypoints, compile_fn=compile_entrypoints,
        build_marker=build_marker, label=label, staging_prefix=staging_prefix, lock=True, rebind_final=False,
    )
    return 'compiled:numba:disk-cold'


def install_cached_route(
    *,
    cache_dir: str | os.PathLike[str] | None,
    env_cache_var: str,
    env_key_var: str | None,
    dispatchers: Sequence[Any],
    entrypoints: Sequence[Any],
    load_entrypoints: Callable[[], None],
    label: str,
    route_name: str,
    lock: bool = True,
    require_cache_dir: bool = False,
    apply_hook: Callable[[], None],
    clear_hook: Callable[[], None],
) -> dict[str, Any]:
    """Deserialise disk cache under ``CACHE_LOCK`` + ``cache_load_only()`` and bind a route hook.

    When ``cache_dir`` is ``None`` and ``env_cache_var`` is unset (standalone/test mode with
    ``require_cache_dir=False``), installs the hook for JIT-in-memory execution without locking.
    Clears the hook via ``clear_hook()`` on any refusal or load failure.
    """
    if cache_dir is not None:
        target = os.fspath(cache_dir)
        if not target:
            clear_hook()
            raise RouteError('missing_cache_dir', f'{env_cache_var} or non-empty cache_dir is required')
    else:
        target = os.environ.get(env_cache_var) or None
    if _numba_config().DISABLE_JIT:
        clear_hook()
        raise RouteError('jit_disabled', f'{label} requires enabled Numba JIT')
    if not target:
        if require_cache_dir:
            clear_hook()
            raise RouteError('missing_cache_dir', f'{env_cache_var} or explicit cache_dir is required')
        with CACHE_LOCK:
            apply_hook()
            return {
                'route': route_name,
                'cache_dir': None,
                'generation': None,
                'locked': False,
            }
    resolved = Path(target).resolve()
    if not is_safe_cache_dir(resolved):
        clear_hook()
        raise RouteError('unsafe_cache_dir', f'Numba cache directory must stay outside package trees: {resolved}')
    if not resolved.is_dir():
        clear_hook()
        raise RouteError('missing_cache_dir', f'Numba cache directory does not exist: {resolved}')
    expected_key = (os.environ.get(env_key_var) or None) if env_key_var else None
    if expected_key is not None and resolved.name != expected_key:
        clear_hook()
        raise RouteError('generation_mismatch', f'Numba cache generation {resolved.name!r} != expected {expected_key!r}')
    try:
        with CACHE_LOCK:
            _load_cached_route(resolved, dispatchers, entrypoints, load_entrypoints, label, lock)
            apply_hook()
            return {
                'route': route_name,
                'cache_dir': str(resolved),
                'generation': resolved.name,
                'locked': bool(lock),
            }
    except Exception:
        clear_hook()
        raise
