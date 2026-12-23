"""Fresh interval compiler admission and ordering, without compiling kernels."""
import os
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from atlas_shared.machine.resources_gate import ResourcesRefused
from atlas_tectonics._private.integration import run_fresh_interval as run
from atlas_tectonics._private.integration import geometry


class PrewarmTest(unittest.TestCase):
    def setUp(self):
        self.start = threading.Event()
        self.done = threading.Event()
        self.events = []
        self.main = threading.current_thread()
        self.leaf = SimpleNamespace(default_cache_root=lambda: 'root', ensure_warm_cache=self.prepare,
                                    install=self.install, installed_generation=lambda: 'key',
                                    fallback_route_reason=lambda error: 'unavailable:' + type(error).__name__)
        self.enterContext(patch.object(geometry, 'compiled_leaf_jets', self.leaf, create=True))
        self.enterContext(patch.dict(os.environ, ATLAS_J3_COMPILED_CACHE='', NUMBA_DISABLE_JIT='0',
                                     ATLAS_RESOURCES='adaptive', RUNQ_TICKET_CORES='4'))
        machine = dict(physical_cores=4, busy_cores=0, available_bytes=4 << 30, total_bytes=8 << 30)
        self.enterContext(patch.object(run.MONITOR, 'reading', return_value=machine))
        # Deterministic 300 MiB tree RSS: adaptive 4 GiB free admits 2 x 386 MiB, while manual memory_gib=1 refuses (724 < 772 MiB).
        self.enterContext(patch.object(run.MONITOR, 'process_rss', return_value=(300 << 20, 300 << 20)))
        for key in ('clip', 'record_codec', 'record_emitter', 'width_scan', 'heat_support'):
            self.enterContext(patch.object(run, '_compiled_'+key+'_route',
                                           lambda key=key, **kw: self.events.append(key) or key))

    def prepare(self, root, *, source_identity):
        self.events.append('serial' if threading.current_thread() is self.main else 'parallel')
        self.start.set()
        return 'warm', 'key'

    def install(self, path=None):
        self.events.append(('leaf', path, threading.current_thread() is self.main))
        return 'compiled'

    def test_overlap_and_join(self):
        def prepare(*args, **kwargs):
            result = self.prepare(*args, **kwargs)
            if not self.done.wait(5):
                raise RuntimeError('no overlap')
            self.events.append('finished')
            return result

        def codec(**kwargs):
            self.assertTrue(self.start.wait(5))
            self.done.set()

        self.leaf.ensure_warm_cache = prepare
        with patch.object(run, '_compiled_record_codec_route', codec):
            result = run._install_compiled_routes('source')
        self.assertEqual(tuple(result), ('compiled_clip', 'compiled_leaf_jets', 'compiled_record_codec',
                                         'compiled_record_emitter', 'compiled_width_scan', 'compiled_heat_support'))
        self.assertIn('parallel', self.events)
        self.assertIn('finished', self.events)
        self.assertEqual(self.events[-2:], [('leaf', 'warm', True), 'heat_support'])

    def test_failed_prewarm_leaves_siblings_available(self):
        def failed(*args, **kwargs):
            if self.main is threading.current_thread():
                return 'unwanted retry', 'key'
            raise RuntimeError('compiler unavailable')

        self.leaf.ensure_warm_cache = failed
        result = run._install_compiled_routes('source')
        self.assertEqual(result['compiled_leaf_jets']['route'], 'unavailable:RuntimeError')
        self.assertEqual(self.events, ['clip', 'record_codec', 'record_emitter', 'width_scan', 'heat_support'])

    def test_serial_and_disabled(self):
        for env in (dict(RUNQ_TICKET_CORES='2'), dict(ATLAS_RESOURCES='manual,cores=4,memory_gib=1'),
                    dict(NUMBA_DISABLE_JIT='1'), dict(ATLAS_J3_COMPILED_CACHE='off'),
                    dict(ATLAS_J3_COMPILED_CACHE='custom')):
            with self.subTest(env=env), patch.dict(os.environ, env):
                self.events.clear()
                result = run._install_compiled_routes('source')
                self.assertNotIn('parallel', self.events)
                expected = 'disabled' if env.get('ATLAS_J3_COMPILED_CACHE') == 'off' else 'compiled'
                self.assertEqual(result['compiled_leaf_jets']['route'], expected)

    def test_pool_unavailable_and_invalid_setting(self):
        with patch.object(run, 'ThreadPoolExecutor', side_effect=RuntimeError('thread unavailable')):
            run._install_compiled_routes('source')
        self.assertIn('serial', self.events)
        with patch.dict(os.environ, ATLAS_RESOURCES='manual'), self.assertRaises(ResourcesRefused):
            run._install_compiled_routes('source')
