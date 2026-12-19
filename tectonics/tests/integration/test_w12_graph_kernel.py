"""Focused regressions for the W12 graph kernel's cache authentication and identity."""
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tectonics.tools.run import w12_graph, w12_snapshot as s, w12_store
import tectonics.tools.run.tectonics_job as jobs

NAMESPACE = hashlib.sha256(b'exact producer/runtime namespace').hexdigest()
KEY = hashlib.sha256(b'complete invocation').hexdigest()


class KernelTests(unittest.TestCase):
    def test_wrong_mac_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'cache'
            cache = w12_store.Store(root, NAMESPACE)
            cache.put(KEY, {})
            path = root / NAMESPACE / (KEY + '.json')
            record = w12_store._decode(path.read_bytes())
            record['mac'] = '0' * 64
            path.write_bytes(w12_store._encode(record))
            with self.assertRaises(w12_store.CacheError):
                cache.get(KEY)

    def test_kernel_only_edit_changes_cache_namespace_and_job_sources(self):
        plan = Plan()
        binding = w12_graph._Binding(plan, s)
        before = jobs._sources()
        read = Path.read_bytes
        for name in ('w12_snapshot.py', 'w12_executor.py', 'w12_store.py'):
            def edited(path, name=name):
                data = read(path)
                return data + b'# kernel-only edit' if path.name == name else data

            with self.subTest(kernel=name), patch.object(Path, 'read_bytes', edited):
                after = jobs._sources()
                rebound = w12_graph._Binding(plan, s)
                self.assertNotEqual(binding.identity, rebound.identity)  # Store namespace changes
                self.assertNotEqual(before, after)  # mid-execution drift -> SOURCE_MISMATCH; cross-version resume -> continued_sources


class Plan:
    def __init__(self):
        self.plan_id = 'a' * 64
        self.context = dict(zip(s.FRAME_FIELDS, ('w', 's', 'c', 'f', 'd', 'x'), strict=True))

    def verify(self):
        pass

    run = verify_product = read_fields = statistics = verify


if __name__ == '__main__':
    unittest.main()
