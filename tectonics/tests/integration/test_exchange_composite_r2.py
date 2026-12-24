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
from atlas_shared.execution.budgets import WorkBudget  # noqa: E402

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


class SizedSupportEmitterTests(unittest.TestCase):
    def setUp(self):
        self.budget = WorkBudget(64 * 1024**2)
        self.scope = create_retained_scope(self.budget, process_epoch='sized-support-emitter')
        self.addCleanup(self._close_scope)

    def _close_scope(self):
        self.scope.close()
        self.assertEqual(self.budget.reserved_bytes, 0)

    def _pack_supports(self):
        tiny = {'id': 's0', 'v': 1}
        small = {'id': 's1', 'big': 10**600, 'f': 1.25e-7, 'pad': 'a' * 500}
        mid = {'id': 's2', 'blob': 'x' * 20000, 'f': -3.5}
        payload = {'supports': [tiny, small, mid]}
        record = RecordCodec().pack_record(payload, record_schema=XP.BODY_SCHEMA,
                                           scope=self.scope, check=lambda: None)
        return record, (tiny, small, mid)

    def _make_support(self, ref, support_id, size):
        from atlas_tectonics._private.integration.geometry import partition_routing_patch as PR
        support = object.__new__(PR.CompactSupport)
        for name, value in (('support_id', support_id), ('_ref', ref),
                            ('encoded_size', size), ('_resource', self.budget)):
            object.__setattr__(support, name, value)
        return support

    def _make_v2_view(self, record, ids, sizes):
        from types import MappingProxyType
        from atlas_tectonics._private.codecs.compact_contracts import LogicalIdentity
        from atlas_tectonics._private.codecs.content_cache import ChargeSpec
        from atlas_tectonics._private.integration.geometry import partition_adapter as PA
        with record.root() as root, root.field('supports') as arr:
            nodes = []
            for idx in range(len(ids)):
                with arr.at(idx) as ref:
                    nodes.append(ref.index)
        lookup = MappingProxyType({sup_id: pos for pos, sup_id in enumerate(ids)})
        identities = tuple(
            LogicalIdentity('t', sup_id, size)
            for sup_id, size in zip(ids, sizes, strict=True)
        )
        view = object.__new__(PA.PartitionV2)
        view._record, view._segment_ref, view._sealed = record, None, True
        view._index = self.scope.reserve(ChargeSpec('partition-support-index', 64)).commit(
            (tuple(ids), lookup, identities, tuple(nodes)),
        )
        return view, tuple(nodes)

    def test_sized_non_root_dispatch_parity_callers_and_teardown(self):
        from unittest.mock import patch
        from atlas_tectonics._private.codecs import record_tables as RT
        from atlas_tectonics._private.codecs import record_views as RV
        from atlas_tectonics._private.integration.geometry import (
            partition_native_patch as PN,
            partition_routing_patch as PR,
        )
        from atlas_tectonics.integration.coupling import routing_views as RVC
        from atlas_tectonics.integration.resources import canonical_json

        record, items = self._pack_supports()
        expected = [canonical_json(item) for item in items]
        sizes = [len(raw) for raw in expected]
        ids = tuple(sha256(raw).hexdigest() for raw in expected)
        self.assertLess(sizes[0], 256)
        self.assertTrue(256 <= sizes[1] < 16384)
        self.assertTrue(16384 <= sizes[2] < RT.CHUNK)

        view, nodes = self._make_v2_view(record, ids, sizes)
        base_reserved = self.budget.reserved_bytes
        by_node = dict(zip(nodes, expected, strict=True))
        calls = []

        def fake_emit(_view, node_index, out, limit, write, check):
            hit = limit < RT.CHUNK and len(by_node[node_index]) >= limit
            calls.append((node_index, limit, hit))
            if not hit:
                return False
            if out:
                check()
                write(out)
                out.clear()
            raw = by_node[node_index]
            for at in range(0, len(raw), limit):
                check()
                write(raw[at:at + limit])
            return True

        def feed(idx, *, limit=None):
            buf = bytearray()
            with record.root() as root, root.field('supports') as arr, arr.at(idx) as ref:
                ref._feed_json(buf.extend, raw=True, limit=limit)
            return bytes(buf)

        try:
            # Reference Python _renderer bytes (hook disabled).
            with patch.object(RV, '_compiled_memory_emitter', None):
                py_bytes = [feed(i, limit=sizes[i]) for i in range(3)]
            self.assertEqual(py_bytes, expected)

            with patch.object(RV, '_compiled_memory_emitter', fake_emit):
                # Direct sized support feeds pass exact size for >=256B and RT.CHUNK for <256B.
                calls.clear()
                got = [feed(i, limit=sizes[i]) for i in range(3)]
                self.assertEqual(got, expected)
                self.assertEqual([(lim, hit) for _, lim, hit in calls],
                                 [(RT.CHUNK, False), (sizes[1], True), (sizes[2], True)])

                # Default non-support caller (limit=None) and direct _feed_ref_json prefix stay at RT.CHUNK.
                calls.clear()
                self.assertEqual(feed(1), expected[1])
                prefixed = bytearray()
                with record.root() as root, root.field('supports') as arr, arr.at(1) as ref:
                    out = bytearray(b'{"p":')
                    RV._feed_ref_json(ref, out, prefixed.extend, lambda: None, limit=RT.CHUNK)
                    if out:
                        prefixed.extend(out)
                self.assertEqual(bytes(prefixed), b'{"p":' + expected[1])
                self.assertEqual([(lim, hit) for _, lim, hit in calls],
                                 [(RT.CHUNK, False), (RT.CHUNK, False)])

                # compact_screen_bytes returns mutable bytearray with sized dispatch.
                for idx, expect_hit in ((0, False), (1, True), (2, True)):
                    with record.root() as root, root.field('supports') as arr, arr.at(idx) as ref:
                        sup = self._make_support(ref, ids[idx], sizes[idx])
                        calls.clear()
                        screened = PR.compact_screen_bytes(sup, RT.CHUNK)
                        self.assertIs(type(screened), bytearray)
                        self.assertEqual(bytes(screened), expected[idx])
                        self.assertEqual([hit for _, _, hit in calls], [expect_hit])

                # Budget/emitter refusal fallback returns exact bytes from Python _renderer.
                refused = []

                def refuse_emit(_view, node_index, _out, limit, _write, _check):
                    refused.append((node_index, limit))
                    return False

                with record.root() as root, root.field('supports') as arr, arr.at(1) as ref:
                    sup = self._make_support(ref, ids[1], sizes[1])
                    with patch.object(RV, '_compiled_memory_emitter', refuse_emit):
                        fallback = PR.compact_screen_bytes(sup, RT.CHUNK)
                    self.assertIs(type(fallback), bytearray)
                    self.assertEqual(bytes(fallback), expected[1])
                    self.assertEqual(refused, [(nodes[1], sizes[1])])

                # InputMap.add on RecordRef dispatches with exact size limit.
                imap = PR.InputMap(RT.CHUNK, 1 << 30)
                try:
                    with record.root() as root, root.field('supports') as arr, arr.at(1) as ref:
                        sup = self._make_support(ref, ids[1], sizes[1])
                        calls.clear()
                        imap.add('in1', sup)
                        self.assertEqual(imap['in1'], expected[1])
                        self.assertEqual([(lim, hit) for _, lim, hit in calls], [(sizes[1], True)])
                finally:
                    imap.clear()
                    imap._owners.clear()

                # SupportRoutingRows.__init__ on a real PartitionV2-backed _Supports view.
                calls.clear()
                with RVC.RoutingArena(self.budget) as arena:
                    rows = RVC.SupportRoutingRows(PN._Supports(view), self.budget, arena)
                    self.assertEqual(list(rows._compact_lengths), sizes)
                    self.assertEqual(list(rows._compact_capacities),
                                     [RVC._decoded_json_capacity(raw) for raw in expected])
                self.assertEqual([(lim, hit) for _, lim, hit in calls],
                                 [(RT.CHUNK, False), (sizes[1], True), (sizes[2], True)])

                # Mid-emit cancellation releases emitter and scratch bookings.
                ticks = 0

                def cancel():
                    nonlocal ticks
                    ticks += 1
                    if ticks == 2:
                        raise RuntimeError('cancelled')

                with record.root() as root, root.field('supports') as arr, arr.at(1) as ref:
                    with self.assertRaisesRegex(RuntimeError, 'cancelled'):
                        ref._feed_json(lambda _piece: None, check=cancel, raw=True, limit=sizes[1])
                self.assertEqual(self.budget.reserved_bytes, base_reserved)
        finally:
            view._index.close()
            record.close()

    def test_copy_ref_bytes_failure_releases_buffer_and_keeps_inputmap_legacy_iter(self):
        from atlas_tectonics._private.integration.geometry import partition_routing_patch as PR

        base_reserved = self.budget.reserved_bytes
        # Failing write() while traceback remains live must not retain raw/buf/write or an unreleased memoryview.
        def bad_parts(_ref):
            yield b'ab'
            yield object()

        exc = None
        try:
            PR._copy_ref_bytes(SimpleNamespace(), 16, legacy_iter=bad_parts)
        except TypeError as error:
            exc = error
        self.assertIsNotNone(exc)
        tb = exc.__traceback__
        saw_helper = saw_write = False
        while tb is not None:
            name = tb.tb_frame.f_code.co_name
            if name == '_copy_ref_bytes':
                saw_helper = True
                self.assertFalse({'raw', 'buf', 'write'} & tb.tb_frame.f_locals.keys())
            elif name == 'write':
                saw_write = True
                mv = tb.tb_frame.f_locals['raw']
                self.assertIsInstance(mv, memoryview)
                with self.assertRaises(ValueError):
                    _ = mv.nbytes
            tb = tb.tb_next
        self.assertTrue(saw_helper and saw_write)
        del tb, exc
        self.assertEqual(self.budget.reserved_bytes, base_reserved)

        # InputMap.add on legacy non-RecordRef must use _view._iter directly, not iter_legacy_json.
        class _LegacyView:
            _max_scalar = 0

            def _iter(self, _index):
                yield b'{"ok":1}'

            def iter_legacy_json(self, _ref):
                raise AssertionError('must not route InputMap legacy fallback through iter_legacy_json')

        support = self._make_support(SimpleNamespace(_view=_LegacyView(), index=0), 'leg', 8)
        imap = PR.InputMap(1024, 1 << 30)
        try:
            imap.add('leg', support)
            self.assertEqual(imap['leg'], b'{"ok":1}')
        finally:
            imap.clear()
            imap._owners.clear()
        self.assertEqual(self.budget.reserved_bytes, base_reserved)


if __name__ == '__main__':
    unittest.main()
