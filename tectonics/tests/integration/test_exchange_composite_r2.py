"""Run-exact R-2: the exchange composite identity is hashed in the pack pass (stage 1) and the
packer hashes and checks once a block (stage 2); ids equal the streamed composite identity.
  python -B -I test_exchange_composite_r2.py <package parent folder>"""
import sys
import unittest
from hashlib import sha256
from types import SimpleNamespace

if __name__ == '__main__':
    sys.path.insert(0, sys.argv.pop(1))

from atlas_tectonics._private.codecs.content_cache import create_retained_scope  # noqa: E402
from atlas_tectonics._private.codecs.record_tables import RecordCodec  # noqa: E402
from atlas_tectonics._private.codecs.record_views import LogicalExchange  # noqa: E402
from atlas_tectonics._private.integration.geometry import exchange_record_patch as XP  # noqa: E402
from atlas_tectonics.integration.resources import WorkBudget  # noqa: E402

BODY = {'graph': {'nodes': [{'id': 'n%d' % i, 'x': i/7} for i in range(400)]},
        'transport': ['t'*300, 'u'*70000, 12, None, True], 'note': 'exchange'}
STATE_ID, OTHER_ID = 'a'*64, 'b'*64


class ExchangeComposite(unittest.TestCase):
    def setUp(self):
        self.scope = create_retained_scope(WorkBudget(256*1024**2), process_epoch='exchange-composite-r2')

    def pack(self, also=None):
        return RecordCodec().pack_record(BODY, record_schema=XP.BODY_SCHEMA, scope=self.scope,
                                         check=lambda: None, also=also)

    def streamed(self, record, state_id):
        body = LogicalExchange(record, record._root)
        try:
            return body.composite_identity(state_id).sha256
        finally:
            body.close()

    def composite(self, state_id):
        return XP._pack_with_composite(BODY, state_id, self.scope, lambda: None)

    def holder(self, record):
        state = SimpleNamespace(state_id=STATE_ID, _budget=self.scope.run_budget)
        return SimpleNamespace(_record=record, state=state)

    def test_e1_second_hash_leaves_body_identity(self):
        plain, fed = self.pack(), self.pack(sha256())
        self.assertEqual(plain.identity(), fed.identity())

    def test_e2_result_id_from_pack_pass(self):
        record = self.composite(STATE_ID)
        self.assertEqual(record._composite[1], self.streamed(record, STATE_ID))
        holder = self.holder(record)
        XP.initialise(holder)
        self.assertEqual(holder._result_id, self.streamed(record, STATE_ID))

    def test_e3_other_state_is_computed(self):
        record = self.composite(OTHER_ID)
        holder = self.holder(record)
        XP.initialise(holder)
        self.assertEqual(holder._result_id, self.streamed(record, STATE_ID))
        self.assertNotEqual(holder._result_id, record._composite[1])
    def test_e5_block_hash_equals_canonical_bytes(self):
        from atlas_tectonics.integration.resources import canonical_json
        record = self.pack()
        self.assertEqual(record.identity().sha256, sha256(canonical_json(BODY)).hexdigest())
        self.assertEqual(record.identity().canonical_bytes, len(canonical_json(BODY)))

    def test_e6_graph_proof_matches_canonical_bytes_and_releases_weakref(self):
        import gc
        from atlas_tectonics._private.integration import width_gate as WG
        from atlas_tectonics.integration.resources import canonical_json

        graph = {'cells': [{'id': 'c%d' % i, 'spatial_graph': i} for i in range(600)], 'blob': 'x'*70000}
        exchange = {'spatial_graph': graph, 'note': 'exchange'}
        store = object()
        with WG.collect_proofs(store) as proofs:
            packed = XP._pack_with_composite(exchange, STATE_ID, self.scope, lambda: None)
            entry = proofs.packed_graph
            self.assertIsNotNone(entry)
            raw = canonical_json(graph)
            expected_scan = WG.OptionalScan()
            expected_scan.feed(raw)
            self.assertIs(entry[0](), packed)
            self.assertEqual(entry[2], {'bytes': len(raw), 'sha256': sha256(raw).hexdigest()})
            self.assertEqual(entry[3], expected_scan.result())
            packed.close()
            del packed
            gc.collect()
            self.assertIsNone(entry[0]())

        with WG.collect_proofs(store) as proofs:
            packed = XP._pack_with_composite(BODY, STATE_ID, self.scope, lambda: None)
            self.assertIsNone(proofs.packed_graph)
            packed.close()

    def test_e7_publish_records_reuses_graph_proof_and_isolates_fallbacks(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from atlas_tectonics._private.codecs.interval_store_set import IntervalStoreSet
        from atlas_tectonics._private.codecs.record_views import RecordRef
        from atlas_tectonics._private.integration import width_gate as WG
        from atlas_tectonics._private.integration.geometry import (
            spatial_record_recipes as RECIPES,
            spatial_records_patch as SRP,
        )

        graph = {'cells': [{'id': 'c%d' % i, 'v': i} for i in range(300)], 'blob': ['y'*1024]*4500}
        exchange = {'spatial_graph': graph, 'other': {'k': 1}}
        producer = {'execution_identity': 'b'*64, 'role': 'synthetic graph-proof test'}
        with tempfile.TemporaryDirectory() as tmp:
            dir_a, dir_b = Path(tmp) / 'a', Path(tmp) / 'b'
            dir_a.mkdir()
            dir_b.mkdir()
            stores_a = IntervalStoreSet.create_migration(str(dir_a / 'catalog.json'),
                                                         workflow_id='1'*64, scope=self.scope)
            stores_b = IntervalStoreSet.create_migration(str(dir_b / 'catalog.json'),
                                                         workflow_id='4'*64, scope=self.scope)
            store = other_store = None
            try:
                store = stores_a.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)
                other_store = stores_b.begin_interval(None, producer_identity='2'*64, runtime_identity='3'*64)
                with WG.collect_proofs(store) as proofs:
                    packed = XP._pack_with_composite(exchange, STATE_ID, self.scope, lambda: None)
                    ref = filtered = None
                    try:
                        ref = packed.root().field('spatial_graph')
                        self.assertIs(type(ref), RecordRef)
                        calls = []
                        orig = RECIPES.value_identity

                        def spy(*args, **kwargs):
                            calls.append(args[0])
                            return orig(*args, **kwargs)

                        with patch.object(RECIPES, 'value_identity', side_effect=spy):
                            out = SRP.publish_records(store, {'graph': ref}, budget=self.scope.run_budget,
                                                      source_producer=producer, scope=self.scope)
                        self.assertEqual(calls, [])
                        self.assertIn(WG.Proofs._key(out['graph']), proofs._proved)

                        # Different store must not reuse proofs from `store`.
                        with patch.object(RECIPES, 'value_identity', side_effect=spy):
                            out_other = SRP.publish_records(other_store, {'graph': ref}, budget=self.scope.run_budget,
                                                            source_producer=producer, scope=self.scope)
                        self.assertEqual(len(calls), 1)
                        self.assertEqual(out['graph']['sha256'], out_other['graph']['sha256'])
                        self.assertEqual(out['graph']['bytes'], out_other['graph']['bytes'])

                        # Filtered view must fall back to value_identity.
                        filtered = ref.without('cells')
                        with patch.object(RECIPES, 'value_identity', side_effect=spy):
                            SRP.publish_records(store, {'graph': filtered}, budget=self.scope.run_budget,
                                                source_producer=producer, scope=self.scope)
                        self.assertEqual(len(calls), 2)
                    finally:
                        if filtered is not None:
                            filtered.close()
                        if ref is not None:
                            ref.close()
                        packed.close()
            finally:
                for obj in (store, other_store, stores_a, stores_b):
                    if obj is not None:
                        obj.close()


class IdSpillTierTests(unittest.TestCase):
    def test_id_spill_parity_cleared_weakref_and_cross_budget_object_ref(self):
        import gc
        from atlas_tectonics._private.codecs import record_tables as RT
        from atlas_tectonics._private.codecs.record_views import _ObjectRecordRef
        from atlas_tectonics.integration.resources import canonical_json

        ids = ['%064x' % (i + 1) for i in range(4200)]
        payload = {'ids': ids, 'repeat': ids[:64]}
        budget = WorkBudget(64 * 1024**2)
        scope = create_retained_scope(budget, process_epoch='id-spill-tier-test')
        packed = RecordCodec().pack_record(payload, record_schema=XP.BODY_SCHEMA,
                                           scope=scope, check=lambda: None)
        try:
            raw = canonical_json(payload)
            self.assertEqual(packed.identity().sha256, sha256(raw).hexdigest())
            self.assertEqual(packed.identity().canonical_bytes, len(raw))
        finally:
            packed.close()

        # Cleared weakref in _Live.take must not raise AttributeError.
        live = RT._Live(budget)
        try:
            spill = RT._IdSpill(live, budget)
            spill.write(b'\x01' * RT.CHUNK)
            self.assertEqual(len(spill.pages), 1)
            self.assertIsNotNone(live.id_spill)
            spill.leases.close()
            spill.file.close()
            del spill
            gc.collect()
            live.take(RT.CHUNK)
            self.assertIsNone(live.id_spill)
        finally:
            live.close()

        # Cross-budget _ObjectRecordRef (disjoint base, shared override/overlay) must drop pages.
        other_budget = WorkBudget(64 * 1024**2)
        other_scope = create_retained_scope(other_budget, process_epoch='id-spill-other')
        base_rec = RecordCodec().pack_record({'a': 1}, record_schema=XP.BODY_SCHEMA,
                                             scope=other_scope, check=lambda: None)
        over_rec = RecordCodec().pack_record({'b': 2}, record_schema=XP.BODY_SCHEMA,
                                             scope=scope, check=lambda: None)
        disjoint_obj = shared_overlay = shared_override = None
        try:
            disjoint_obj = _ObjectRecordRef(base_rec.root(), overlay=base_rec.root())
            shared_overlay = _ObjectRecordRef(base_rec.root(), overlay=over_rec.root())
            shared_override = _ObjectRecordRef(base_rec.root(), overrides={'k': over_rec.root()})
            builder = RT._Builder(scope, check=lambda: None)
            try:
                builder.id_bytes.write(b'\x02' * RT.CHUNK)
                self.assertEqual(len(builder.id_bytes.pages), 1)
                self.assertFalse(builder._shares_reader_budget(disjoint_obj))
                self.assertTrue(builder._shares_reader_budget(shared_overlay))
                self.assertTrue(builder._shares_reader_budget(shared_override))
                builder.add({'obj': shared_override})
                self.assertEqual(len(builder.id_bytes.pages), 0)
                self.assertFalse(builder.id_bytes.admitting)
            finally:
                builder.close()
        finally:
            for ref_obj in (shared_override, shared_overlay, disjoint_obj):
                if ref_obj is not None:
                    ref_obj.close()
            over_rec.close()
            base_rec.close()


if __name__ == '__main__':
    unittest.main()
