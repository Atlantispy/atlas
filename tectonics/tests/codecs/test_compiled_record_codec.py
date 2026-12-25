"""Regression checks for compiled_record_codec disk-cache loading and numba_cache error reasons."""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from atlas_tectonics._private import numba_cache
from atlas_tectonics._private.codecs import compiled_record_codec as CODEC
from atlas_tectonics.integration.parallel import worker_bootstrap as WB


_COLD_INSTALL_PROBE = """
import sys
from hashlib import sha256

sys.path[:0] = {search_paths!r}
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import compiled_record_codec as CODEC
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.record_views import stream_digest

cache_dir = {cache_dir!r}
try:
    route = CODEC.install(cache_dir, lock=True)
    assert route == 'compiled:numba-canonical-bytes', f'unexpected route: {{route!r}}'
    raw = b'{{"a":1,"b":[true,null,"ok"]}}'
    scope = create_retained_scope(WorkBudget(8 << 20), process_epoch='codec-install-test')
    try:
        rec, widths, _, _ = CODEC.pack_canonical_bytes(raw, record_schema='test.codec', scope=scope)
        try:
            assert widths is None
            assert stream_digest(rec) == (sha256(raw).hexdigest(), len(raw))
        finally:
            rec.close()
    finally:
        scope.close()
finally:
    CODEC.uninstall()
"""


class CompiledRecordCodecLoadTests(unittest.TestCase):
    def test_cold_install_and_pack(self) -> None:
        with tempfile.TemporaryDirectory(prefix='atlas-rec-codec-') as tmp:
            cache_dir, _ = CODEC.ensure_warm_cache(tmp)
            self.assertTrue(Path(cache_dir, numba_cache.PROVENANCE_FILENAME).is_file())
            env = WB.clean_child_env()
            env['NUMBA_NUM_THREADS'] = '1'
            script = _COLD_INSTALL_PROBE.format(
                search_paths=numba_cache.package_search_paths(),
                cache_dir=cache_dir,
            )
            proc = subprocess.run(
                [sys.executable, '-B', '-s', '-P', '-c', script],
                env=env,
                capture_output=True,
                text=True,
                timeout=120,
            )
            self.assertEqual(proc.returncode, 0, msg=f'stdout={proc.stdout!r}\nstderr={proc.stderr!r}')

    def test_loader_error_preserves_reason(self) -> None:
        dummy = SimpleNamespace(__name__='dummy', _compiler=object(), signatures=('sig',), enable_caching=lambda: None, disable_compile=lambda: None)
        numba_cfg = SimpleNamespace(DISABLE_JIT=False)
        with tempfile.TemporaryDirectory(prefix='atlas-numba-err-') as tmp:
            with (
                mock.patch.object(numba_cache, '_numba_config', return_value=numba_cfg),
                mock.patch.object(numba_cache, 'rebind_cache_dir'),
            ):
                cleared: list[str] = []

                def _fail_type() -> None:
                    raise TypeError('warm-up arity mismatch')

                with self.assertRaises(TypeError) as ctx:
                    numba_cache.install_cached_route(
                        cache_dir=tmp,
                        env_cache_var='ATLAS_TEST_CACHE',
                        env_key_var=None,
                        dispatchers=(dummy,),
                        entrypoints=(dummy,),
                        load_entrypoints=_fail_type,
                        label='test-loader',
                        route_name='compiled:test',
                        lock=True,
                        apply_hook=lambda: None,
                        clear_hook=lambda: cleared.append('type'),
                    )
                self.assertEqual(numba_cache.fallback_route_reason(ctx.exception), 'unavailable:TypeError')
                self.assertEqual(cleared, ['type'])

                def _fail_miss() -> None:
                    raise FileNotFoundError('test-loader cache miss for fn')

                with self.assertRaises(numba_cache.RouteError) as miss_ctx:
                    numba_cache.install_cached_route(
                        cache_dir=tmp,
                        env_cache_var='ATLAS_TEST_CACHE',
                        env_key_var=None,
                        dispatchers=(dummy,),
                        entrypoints=(dummy,),
                        load_entrypoints=_fail_miss,
                        label='test-loader',
                        route_name='compiled:test',
                        lock=True,
                        apply_hook=lambda: None,
                        clear_hook=lambda: cleared.append('miss'),
                    )
                self.assertEqual(numba_cache.fallback_route_reason(miss_ctx.exception), 'unavailable:cache_miss')
                self.assertEqual(cleared, ['type', 'miss'])


if __name__ == '__main__':
    unittest.main()
