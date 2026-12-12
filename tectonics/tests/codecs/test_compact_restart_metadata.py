"""Metadata of a snapshot with externalised root fields (wave 5-6 unit T-3).

`metadata` returns the bounded fields plus each external field read against its own reference hash; the rebuilt
native manifest (`_manifest`, which keeps its identity test) must give the same metadata.
"""
import gc
import json
import os
import stat
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np

from atlas_tectonics.codecs import storage as N
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._private.codecs import compact_restart_store as CRS
from atlas_tectonics._private.codecs.content_cache import create_retained_scope


def key(text):
    return sha256(text.encode()).hexdigest()


def descriptor(name, size):
    rows, total, i = [], 0, 0
    while total < size:
        row = {'id': f'{name}:{i}', 'value': i * 0.125 + 1e-9 * i, 'count': i, 'nested': {'y': [i, None, True]}}
        total += len(json.dumps(row, separators=(',', ':')))
        rows.append(row)
        i += 1
    return {'schema': f'synthetic.{name}.v1', 'rows': rows}


def root_metadata():
    return {'schema': 'atlas.private.collar-workflow.r1', 'workflow_id': key('workflow'), 'key': key('root'),
            'kind': 'root', 'sequence': 0, 'funding': descriptor('funding', 40_000),
            'exterior_owner': descriptor('exterior-owner', 30_000), 'collar_plan': descriptor('collar-plan', 20_000),
            'exterior_remainder': descriptor('exterior-remainder', 8_000), 'state': {'small': [1, 2, 3]}}


class CaptureLibraryTests(unittest.TestCase):
    def test_foreign_mapping_refused_before_binding(self):
        from atlas_shared.exact import exact_arithmetic
        from atlas_tectonics._private.codecs.storage_zstd_backend import ZstdBackend

        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder) / 'wp10_zstd.dll'
            library.write_bytes(b'fixture')
            with (patch.object(exact_arithmetic, '_mapped_file', side_effect=['', __file__]),
                  patch('ctypes.CDLL'), self.assertRaisesRegex(ValueError, 'mapping mismatch')):
                ZstdBackend(library, expected_sha256=key('fixture'))

    def test_auto_mi_refuses_dangling_library(self):
        from atlas_tectonics._private.codecs import compact_restart_patch as capture
        from atlas_tectonics._private.integration.geometry import mi_native_loader as mi

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'atlas_mi_kernel.dll'
            lstat = Path.lstat
            def dangling(item):
                if item == path:
                    return os.stat_result((stat.S_IFLNK,) + (0,) * 9)
                return lstat(item)
            with (patch.dict(os.environ, ATLAS_MI_NATIVE='auto'),
                  patch.object(Path, 'lstat', dangling),
                  patch.object(mi.sysconfig, 'get_platform', return_value='win-amd64'),
                  patch.object(capture, 'native_library', return_value=path),
                  self.assertRaisesRegex(mi.MIKernelPinError, 'link')):
                mi.selected.__wrapped__()

    def test_wrong_wp10_digest_refused_before_load(self):
        from atlas_tectonics._private.codecs.storage_zstd_backend import ZstdBackend

        with tempfile.TemporaryDirectory() as folder:
            library = Path(folder) / 'wp10_zstd.dll'
            library.write_bytes(b'not a library')
            with self.assertRaisesRegex(ValueError, 'WP10 Zstandard library SHA-256 mismatch'):
                ZstdBackend(library, expected_sha256=key('expected library'))


class ExternalMetadataTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='crs-metadata-')
        self.budget = WorkBudget(768 << 20)
        self.scope = create_retained_scope(self.budget, process_epoch='crs-metadata')
        self.store = CRS.CompactRestartStore.create_migration(
            Path(self.temp.name) / 'catalog.json', workflow_id=key('workflow'), scope=self.scope,
            producer_identity=key('producer'), runtime_identity=key('runtime'))
        self.metadata = root_metadata()
        self.store.put(self.metadata['key'], {'values': np.arange(900, dtype='<i8')}, self.metadata)

    def tearDown(self):
        self.store.close()
        gc.collect()
        self.scope.close()
        self.assertEqual(self.budget.reserved_bytes, 0)
        self.temp.cleanup()

    def test_metadata_equals_the_rebuilt_manifest_metadata(self):
        with self.store._read_scope(), self.store._segment(self.metadata['key']) as view:
            self.assertEqual(view._owner.value['representation_profile'], CRS.EXTERNAL_PROFILE)
        direct = self.store.metadata(self.metadata['key'])
        self.assertEqual(direct, self.store._manifest(self.metadata['key'])['metadata'])
        self.assertEqual(N._json(direct), N._json(self.metadata))


if __name__ == '__main__':
    unittest.main()
