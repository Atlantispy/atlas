"""Metadata of a snapshot with externalised root fields (wave 5-6 unit T-3).

`metadata` returns the bounded fields plus each external field read against its own reference hash; the rebuilt
native manifest (`_manifest`, which keeps its identity test) must give the same metadata.
"""
import gc
import json
import os
import sqlite3
import stat
import tempfile
import unittest
from contextlib import closing, nullcontext
from dataclasses import replace
from hashlib import sha256
from functools import partial
from pathlib import Path
from unittest.mock import patch

import numpy as np

from atlas_tectonics.codecs import storage as N
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._private.codecs import compact_restart_store as CRS, interval_catalog as IC, interval_store_set as IS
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

    def test_a_large_successor_comes_back_exactly(self):
        # Over 64 KiB of metadata, a 1 MiB manifest, and the store's array and chunk limits at once.
        metadata = dict(root_metadata(), key=key('successor'), kind='successor', sequence=1,
                        source_audit=descriptor('source-audit', 1_200_000))
        values = np.arange(20_000, dtype='<i8')
        limits = replace(CRS.LIMITS, max_array_bytes=CRS.LIMITS.chunk_bytes, max_chunks=1)
        with patch.object(self.store, 'limits', limits):
            self.store.put(metadata['key'], {'values': values}, metadata)
            with patch.object(self.store, '_workspace', wraps=self.store._workspace) as booked:
                manifest = N._json(self.store._manifest(metadata['key']))
            self.assertGreater(len(manifest), limits.max_manifest_bytes)
            self.assertIn(8 * len(manifest), [call.args[0] for call in booked.call_args_list])
            with self.store._read_scope(), self.store._segment(metadata['key']) as view:
                self.assertEqual(view._owner.value['representation_profile'], CRS.EXTERNAL_PROFILE)
                self.assertEqual(view._owner.value['identity']['sha256'], sha256(manifest).hexdigest())
            self.assertEqual(N._json(self.store.metadata(metadata['key'])), N._json(metadata))
            self.assertEqual(self.store.get(metadata['key'])['values'].tobytes(), values.tobytes())


class EarlierBlockTests(unittest.TestCase):
    def test_put_rollback_with_and_without_a_live_transaction(self):
        def refuse():
            raise RuntimeError('publication refused')

        run = dict(producer_identity=key('producer'), runtime_identity=key('runtime'))
        first, second = key('first'), key('second')
        values = np.arange(8, dtype='<i8')
        with tempfile.TemporaryDirectory(prefix='crs-full-') as folder, \
                closing(create_retained_scope(WorkBudget(512 << 20), process_epoch='crs-full')) as scope:
            path = Path(folder) / 'catalog.json'
            with CRS.CompactRestartStore.create_migration(
                    path, workflow_id=key('workflow'), scope=scope, **run) as store:
                with self.assertRaisesRegex(RuntimeError, 'publication refused'):
                    store.put(first, {'a': values}, publication_check=refuse)
                self.assertFalse(store.contains(first))
                store.put(first, {'a': values})
                entry = store.seal_and_promote(first)
                catalog = path.read_bytes()

                with store.begin_interval(**run) as later:
                    candidate = later.candidate
                    stats, references = dict(candidate._stats), set(candidate._references)
                    # Freeze at the current page count. Reuse a chunk, add a small one, then force growth.
                    candidate._db.execute('PRAGMA max_page_count=1').fetchone()
                    payload = np.random.default_rng(0).integers(256, size=65536, dtype=np.uint8)
                    with self.assertRaisesRegex(sqlite3.OperationalError, 'database or disk is full'):
                        later.put(second, {'a': values, 'b': values + 1, 'c': payload})
                    self.assertEqual(candidate._stats, stats)
                    self.assertEqual(candidate._references, references)
                    with self.assertRaisesRegex(CRS.ContractError, 'not a usable writer'):
                        candidate.seal(entry.head)
                    with self.assertRaises((sqlite3.OperationalError, CRS.ContractError)):
                        later.put(second, {})

            self.assertEqual(path.read_bytes(), catalog)
            with CRS.CompactRestartStore.open_catalog(path, scope=scope) as reader:
                np.testing.assert_array_equal(reader.get(first)['a'], values)
            for file in Path(folder).iterdir():
                os.chmod(file, stat.S_IWRITE | stat.S_IREAD)

    def test_a_saved_block_is_found_in_its_earliest_file_whatever_memory_allows(self):
        """Find the earliest owner with the mapped index or by asking the files."""
        block, admit = N._json({'count': 64, 'dtype': '|u1'}), WorkBudget.try_reserve
        run = dict(producer_identity=key('producer'), runtime_identity=key('runtime'))

        def reserve(budget, count, *, category='work'):
            if category == 'interval-saved-ids' and name == 'direct':
                return nullcontext(False)
            return admit(budget, count, category=category)

        def listed_bytes(budget):
            return budget.statistics()['categories'].get('interval-saved-ids', 0)

        for name in ('indexed', 'direct'):
            budget = WorkBudget(768 << 20)
            with self.subTest(name), tempfile.TemporaryDirectory(prefix='crs-earlier-') as folder, \
                    closing(create_retained_scope(budget, process_epoch='crs-earlier')) as scope, \
                    closing(CRS.CompactRestartStore.create_migration(
                        Path(folder) / 'catalog.json', workflow_id=key('workflow'), scope=scope, **run)) as store:
                for interval in range(3):
                    later = store
                    if interval:
                        before = scope.stats().retained_bytes
                        handles = set(store.store_set._handles)
                        if interval == 2 and name == 'indexed':
                            with patch.object(IS._SavedIdsIndex, '_table', side_effect=OSError('reading ids')), \
                                    self.assertRaises(OSError):
                                store.begin_interval(**run)
                            self.assertEqual(scope.stats().retained_bytes, before)
                            self.assertEqual(set(store.store_set._handles), handles)
                            self.assertFalse((Path(folder) / 'interval-0002.sqlite').exists())
                            self.assertEqual(listed_bytes(budget), 0)
                        with patch.object(WorkBudget, 'try_reserve', reserve):
                            later = store.begin_interval(**run)
                    candidate = later.candidate
                    self.assertEqual(candidate._saved_index is not None, bool(interval and name == 'indexed'))
                    if interval < 2:
                        candidate.put_manifest(key('twice'), {'at': 0})
                    owners = [candidate.put_chunk(block, bytes([i]) * 64, np.dtype('|u1'))[0] for i in range(interval + 1)]
                    self.assertEqual(owners, list(range(interval + 1)))
                    if interval == 2:
                        found = [candidate.find_manifest(key(k)) for k in ('record0', 'record1', 'twice', 'new')]
                        self.assertEqual([f and f.interval for f in found], [0, 1, 0, None])
                    if interval and name == 'indexed':
                        charged = scope.stats().retained_bytes
                        if interval == 1:
                            need = IS.LIMITS.codec_workspace_bytes + 32 * IS.NATIVE_CHUNK_BYTES
                            with budget.reserve(budget.available_bytes - need + 1):
                                self.assertEqual(candidate.put_chunk(block, b'n' * 64, np.dtype('|u1'))[0], interval)
                        else:
                            resize = CRS._ResizableLease.resize

                            def short(lease, count):
                                if candidate._saved_index is not None:
                                    with IS._workspace(budget, budget.available_bytes, 'refused'):
                                        raise MemoryLimitError('one byte short')
                                return resize(lease, count)

                            with patch.object(CRS._ResizableLease, 'resize', short):
                                later.put(key('short'), {'values': np.arange(5)}, {})
                            self.assertEqual(candidate.find_manifest(key('short')).interval, interval)
                        self.assertIsNone(candidate._saved_index)
                        self.assertEqual(listed_bytes(budget), 0)
                        if interval == 1:
                            self.assertEqual(charged - scope.stats().retained_bytes,
                                             IS.MAPPED_INDEX_CHARGE + IS.OWNER_BYTES)
                        self.assertEqual(candidate.put_chunk(block, bytes([0]) * 64, np.dtype('|u1'))[0], 0)
                    later.put(key('record%d' % interval), {'values': np.arange(9 + interval)}, {'at': interval})
                    entry = later.seal_and_promote(key('record%d' % interval))
                    self.assertEqual(set(entry.reference_intervals()), set(range(interval)))
                    self.assertEqual(listed_bytes(budget), 0)
                    self.assertIsNone(candidate._saved_index)
                    if interval:
                        later.close()
                listed = store.store_set        # each interval books only itself; the total stays close to a full count
                booked = listed._owner.charged_bytes - IS.OWNER_BYTES
                self.assertLess(abs(booked-IS.catalog_retained_charge(listed._catalog)), 1024)
                with closing(CRS.CompactRestartStore.open_catalog(Path(folder) / 'catalog.json', scope=scope)) as reader, \
                        patch.object(reader, '_put', side_effect=MemoryLimitError('full')), \
                        self.assertRaises(MemoryLimitError):        # it has no interval in the making to free memory
                    reader.put(key('refused'), {})
                for file in Path(folder).iterdir():
                    os.chmod(file, stat.S_IWRITE | stat.S_IREAD)


class PendingSealTests(unittest.TestCase):
    def test_a_sealed_interval_is_adopted_from_either_record(self):
        """Earlier intervals saved as ranges with a gap, or, as before dev717, each with its seal."""
        def pairs(entry, workflow_id):
            return {'schema': 'atlas.interval-seal.v1', 'workflow_id': workflow_id, 'interval': entry.interval,
                    'logical_seal': entry.logical_seal, 'parent_seal': entry.parent_seal,
                    'references': [list(p) for p in entry.references]}
        run = dict(producer_identity=key('producer'), runtime_identity=key('runtime'))
        block = N._json({'count': 64, 'dtype': '|u1'})
        for name, saved in (('ranges', IS._seal_metadata), ('pairs', pairs)):
            with self.subTest(name), tempfile.TemporaryDirectory(prefix='crs-pending-') as folder, \
                    closing(create_retained_scope(WorkBudget(512 << 20), process_epoch='crs-pending')) as scope, \
                    closing(CRS.CompactRestartStore.create_migration(
                        Path(folder) / 'catalog.json', workflow_id=key('workflow'), scope=scope, **run)) as store:
                later = store
                for interval in range(5):
                    if interval:
                        later = store.begin_interval(**run)
                    for reused in ((), (), (), (), (0, 1, 3))[interval]:       # not interval 2
                        later.candidate.put_chunk(block, bytes([reused]) * 64, np.dtype('|u1'))
                    later.candidate.put_chunk(block, bytes([interval]) * 64, np.dtype('|u1'))
                    later.put(key('record%d' % interval), {}, {'at': interval})
                    if interval < 4:
                        later.seal_and_promote(key('record%d' % interval))
                        if interval:
                            later.close()
                with patch.object(IS, '_seal_metadata', saved):
                    sealed = later.seal_pending(key('record4'), record_head=lambda head: None)
                entry = IS.CatalogEntry.from_wire(sealed['entry'])
                self.assertEqual([i for i, _ in entry.references], [0, 1, 3])
                for one in (entry, replace(entry, references=entry.references[:1]), replace(entry, references=())):
                    self.assertEqual(IS.pending_view_digest('d', one), IS.tagged(IS.PENDING_VIEW_SCHEMA, {
                        'accepted_catalog_digest': 'd', 'entry': one.to_wire()}))
                with patch.object(IS, 'extended', wraps=IS.extended) as extended:
                    adopted = later.store_set.adopt_and_promote(
                        expected_sha256=entry.file_sha256, expected_logical_seal=entry.logical_seal, head=entry.head,
                        expected_catalog_digest=sealed['expected_catalog_digest'], **run)
                # A record holding ranges is never written out interval by interval.
                self.assertIs(type(extended.call_args.args[3].references), IS.References if name == 'ranges' else tuple)
                self.assertEqual(adopted.to_wire(), sealed['entry'])
                later.close()
                for file in Path(folder).iterdir():
                    os.chmod(file, stat.S_IWRITE | stat.S_IREAD)

    def test_one_open_store_adopts_two_intervals_in_either_catalogue_format(self):
        run = dict(producer_identity=key('producer'), runtime_identity=key('runtime'))
        block = N._json({'count': 64, 'dtype': '|u1'})
        create = IS.IntervalStoreSet.create_migration
        for schema in (IC.CATALOG_SCHEMA, IC.RANGE_SCHEMA):
            with self.subTest(schema), tempfile.TemporaryDirectory(prefix='crs-adopt-') as folder, \
                    closing(create_retained_scope(WorkBudget(512 << 20), process_epoch='crs-adopt')) as scope, \
                    patch.object(IS.IntervalStoreSet, 'create_migration', partial(create, schema=schema)), \
                    closing(CRS.CompactRestartStore.create_migration(
                        Path(folder) / 'catalog.json', workflow_id=key('workflow'), scope=scope, **run)) as store:
                store.candidate.put_chunk(block, bytes(64), np.dtype('|u1'))
                store.put(key('record0'), {}, {'at': 0})
                store.seal_and_promote(key('record0'))
                for at in (1, 2):
                    with closing(CRS.CompactRestartStore.open_catalog(Path(folder) / 'catalog.json', scope=scope)) as own:
                        later = own.begin_interval(**run)
                        for value in (at - 1, at):              # the first is the previous interval's
                            later.candidate.put_chunk(block, bytes([value]) * 64, np.dtype('|u1'))
                        later.put(key('record%d' % at), {}, {'at': at})
                        sealed = later.seal_pending(key('record%d' % at), record_head=lambda head: None)
                        later.close()
                    entry = IS.CatalogEntry.from_wire(sealed['entry'])
                    adopted = store.store_set.adopt_and_promote(
                        expected_sha256=entry.file_sha256, expected_logical_seal=entry.logical_seal, head=entry.head,
                        expected_catalog_digest=sealed['expected_catalog_digest'], **run)
                    self.assertEqual(adopted.to_wire(), sealed['entry'])
                for file in Path(folder).iterdir():
                    os.chmod(file, stat.S_IWRITE | stat.S_IREAD)


class ReadArraysTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='crs-arrays-')
        self.budget = WorkBudget(768 << 20)
        self.scope = create_retained_scope(self.budget, process_epoch='crs-arrays')
        self.store = CRS.CompactRestartStore.create_migration(
            Path(self.temp.name) / 'catalog.json', workflow_id=key('workflow'), scope=self.scope,
            producer_identity=key('producer'), runtime_identity=key('runtime'))
        # Name order is read order: empty, one chunk, then three chunks (the last one short).
        self.arrays = {'a': np.empty((0, 3), dtype='<i4'), 'b': np.arange(900, dtype='<i8'),
                       'c': np.arange(20_000, dtype='<f8').reshape(100, 200)}
        self.store.put(key('arrays'), self.arrays)
        self.baseline = self.reserved()

    def reserved(self):
        gc.collect()
        return self.budget.reserved_bytes, self.scope.stats().retained_bytes

    def tearDown(self):
        self.store.close()
        gc.collect()
        self.scope.close()
        self.assertEqual(self.budget.reserved_bytes, 0)
        self.temp.cleanup()

    def check(self, result):
        self.assertEqual(list(result), list(self.arrays))
        for name, expected in self.arrays.items():
            actual = result[name]
            self.assertEqual((actual.dtype, actual.shape), (expected.dtype, expected.shape))
            self.assertEqual(actual.tobytes(), expected.tobytes())
            self.assertEqual(actual.tobytes(), b''.join(
                chunk.tobytes() for _, chunk in self.store.iter_chunks(key('arrays'), name)))
            self.assertFalse(actual.flags.writeable)
            owner = actual.base
            while isinstance(owner, np.ndarray):
                owner = owner.base
            self.assertIs(type(owner), CRS._HeldBytes)

    def test_arrays_match_their_chunks_and_a_slice_keeps_its_charge(self):
        result = self.store.get(key('arrays'))
        self.check(result)
        part = result['c'][50:]
        del result
        held = self.reserved()
        self.assertGreater(held[0], self.baseline[0])
        self.assertGreater(held[1], self.baseline[1])
        self.assertEqual(part.tobytes(), self.arrays['c'][50:].tobytes())
        del part
        self.assertEqual(self.reserved(), self.baseline)

    def test_failed_chunk_escapes_and_the_next_read_succeeds(self):
        output = self.store._output

        def fail_on_the_short_chunk(raw):
            # The chunk read is still borrowed from the shared view here.
            if len(raw) == 160_000 - 2 * CRS.LIMITS.chunk_bytes:
                raise RuntimeError('chunk output failed')
            return output(raw)

        with (patch.object(self.store, '_output', fail_on_the_short_chunk),
              self.assertRaisesRegex(RuntimeError, 'chunk output failed')):
            self.store.get(key('arrays'))
        self.assertEqual(self.reserved(), self.baseline)
        self.check(self.store.get(key('arrays')))
        self.assertEqual(self.reserved(), self.baseline)


if __name__ == '__main__':
    unittest.main()
