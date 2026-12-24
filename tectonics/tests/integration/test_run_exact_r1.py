"""Run-exact speed plan r2, R-1: a recipe row's descriptor identity comes from the original's stream.

The rebuilt-record comparison at publish (C05430) is removed; the read path still rebuilds and proves it.
Synthetic inputs only.
SPDX-License-Identifier: AGPL-3.0-only
"""
import gc
from hashlib import sha256
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs.compact_contracts import ContractError
from atlas_tectonics._private.codecs.content_cache import create_retained_scope
from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
from atlas_tectonics._private.codecs.record_tables import RecordCodec, canonical
from atlas_tectonics._private.codecs.record_views import stream_digest
from atlas_tectonics._private.integration.geometry import live_finite_patch as LF
from atlas_tectonics._private.integration.geometry import spatial_record_recipes as RECIPES
from atlas_tectonics._private.integration.geometry import spatial_records_patch as SR
from atlas_tectonics._private.integration import width_gate as WG

PRODUCER = {'execution_identity': 'b'*64, 'role': 'synthetic run-exact R-1 fixture'}


class RecordLimitTests(unittest.TestCase):
    ROWS = [[10*i+j for j in range(8)] for i in range(4)]
    NODES = 32+4+1    # distinct integers, rows and the root

    def setUp(self):
        self.scope = create_retained_scope(WorkBudget(64 << 20), process_epoch='record-limits')
        self.addCleanup(self.scope.close)

    def _python(self):
        return RecordCodec().pack_record(self.ROWS, record_schema='test.limits', scope=self.scope, check=lambda: None)

    def _compiled(self):
        from atlas_tectonics._private.codecs.compiled_record_codec import _CompiledRecordBuilderBackend
        with patch.object(T, '_compiled_builder_factory', _CompiledRecordBuilderBackend):
            builder = T.RecordBuilder(scope=self.scope, pure_json=True)
        record = builder.finish(self.ROWS, record_schema='test.limits')
        self.assertTrue(builder._is_compiled)
        return record

    def _reads_back(self, pack):
        record = pack()
        raw = canonical(self.ROWS)
        self.assertEqual(stream_digest(record), (sha256(raw).hexdigest(), len(raw)))
        record.close()

    def test_both_builders_accept_the_node_limit_and_refuse_one_more(self):
        self.assertEqual(T.MAX_ITEMS, T._NONE)
        for pack in (self._python, self._compiled):
            with self.subTest(pack.__name__):
                with patch.object(T, 'MAX_ITEMS', self.NODES):
                    self._reads_back(pack)
                with patch.object(T, 'MAX_ITEMS', self.NODES-1), \
                        self.assertRaisesRegex(ContractError, 'count exceeds bound'):
                    pack()

    def test_a_large_field_is_limited_by_the_run_budget_alone(self):
        """500,000 numbers book about 70 MB and 15,000 long keys about 34 MB, past the old 64 and 32 MiB caps (#141)."""
        value = {'cells': list(range(500_000)), 'measures': {f'{i:064x}': i for i in range(15_000)}, 'other': [1, 2]}
        budget = WorkBudget(1 << 30)
        scope = create_retained_scope(budget, process_epoch='record-limits-large')
        record = RecordCodec().pack_record(value, record_schema='test.limits', scope=scope, check=lambda: None)
        root = record.root()
        copied = LF.clone_mutable(root, ('cells', 'measures'), budget=budget)
        self.assertEqual((copied['cells'], copied['measures']), (value['cells'], value['measures']))
        copied['other'].close()
        del copied
        gc.collect()
        with budget.reserve(budget.available_bytes-(48 << 20), category='test-other-work'), \
                self.assertRaises(MemoryLimitError):
            LF.clone_mutable(root, ('cells', 'measures'), budget=budget)
        root.close()
        record.close()
        scope.close()


class RecipeIdentityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='run-exact-r1-')
        self.budget = WorkBudget(2 << 30)
        self.scope = create_retained_scope(self.budget, process_epoch='run-exact-r1')
        self.stores = IntervalStoreSet.create_migration(str(Path(self.temp.name)/'catalog.json'),
            workflow_id='1'*64, scope=self.scope)
        self.candidate = self.stores.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)
        self.packed = RecordCodec().pack_record({'schema': 'x', 'blob': ['x'*1024]*5000},
            record_schema='atlas.spatial-working-record.v1', scope=self.scope, check=lambda: None)
        self.ref = self.packed.root()

    def tearDown(self):
        self.ref.close()
        self.packed.close()
        self.candidate.close()
        self.stores.close()
        gc.collect()
        self.scope.close()
        self.assertEqual(self.budget.reserved_bytes, 0)
        self.temp.cleanup()

    def _fed(self, value):
        seen = []
        got = RECIPES.value_identity(value, scope=self.scope, check=lambda: None, feed=seen.append)
        raw = b''.join(bytes(b) for b in seen)
        self.assertEqual(got, {'bytes': len(raw), 'sha256': sha256(raw).hexdigest()})
        return got, raw

    def test_recipe_descriptor_is_proved_by_the_rebuilt_record(self):
        rows = {'state': {'schema': 's', 'big': self.ref}}
        refs = SR.publish_records(self.candidate, rows, budget=self.budget, source_producer=PRODUCER)
        self.assertTrue(RECIPES.is_v2(refs['state']), 'fixture must take the recipe path')
        want, _ = self._fed(rows['state'])
        self.assertEqual({k: refs['state'][k] for k in ('bytes', 'sha256')}, want)
        # Open the rebuilt view and compare its identity explicitly below.
        # The publish scan now reads the original's stream; it must give the rebuilt record's scan result.
        original, rebuilt = WG.OptionalScan(), WG.OptionalScan()
        RECIPES.value_identity(rows['state'], scope=self.scope, check=lambda: None, feed=original.feed)
        with SR.open_records(self.candidate, refs, budget=self.budget, source_producer=PRODUCER) as children:
            got = RECIPES.stream_identity(children['state'], lambda: None, feed=rebuilt.feed)
            del children
        self.assertEqual(got, want)
        self.assertIsNotNone(original.result())
        self.assertEqual(original.result(), rebuilt.result())

    def test_feed_sees_each_branch_bytes_once(self):
        plain = {'schema': 's', 'n': [1, 2, 3]}
        self.assertEqual(self._fed(plain)[1], canonical(plain))
        self._fed(self.ref)
        self._fed({'schema': 's', 'big': self.ref})

    def test_recipe_streams_only_with_active_proof_collector(self):
        rows = {'state': {'schema': 's', 'big': self.ref}}
        refs = SR.publish_records(self.candidate, rows, budget=self.budget, source_producer=PRODUCER)
        self.assertTrue(RECIPES.is_v2(refs['state']), 'fixture must take the recipe path')
        want = {k: refs['state'][k] for k in ('bytes', 'sha256')}
        self.assertIsNone(WG.active(self.candidate))
        with patch.object(RECIPES, 'stream_identity', wraps=RECIPES.stream_identity) as stream:
            with SR.open_records(self.candidate, refs, budget=self.budget,
                                 source_producer=PRODUCER, prove=True) as children:
                self.assertEqual(stream.call_count, 0)
                self.assertEqual(RECIPES.stream_identity(children['state'], lambda: None), want)
                del children
            stream.reset_mock()
            with WG.collect_proofs(self.candidate) as proofs:
                with SR.open_records(self.candidate, refs, budget=self.budget,
                                     source_producer=PRODUCER, prove=True) as children:
                    self.assertEqual(stream.call_count, 1)
                    hit = proofs.get(refs['state'])
                    self.assertIsNotNone(hit)
                    self.assertEqual(dict(hit[0]), want)
                    self.assertIsNotNone(hit[1])
                    del children


if __name__ == '__main__':
    unittest.main()
