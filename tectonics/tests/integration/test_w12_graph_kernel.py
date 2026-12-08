"""Focused regressions for the W12 graph kernel's inline cache and identity checks."""
from copy import deepcopy
import hashlib
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tectonics.tools.run import w12_executor as executor, w12_graph, w12_snapshot as s, w12_store
import tectonics.tools.run.tectonics_job as jobs

H = 'a' * 64
E = 'SYNTHETIC TEST; exact integer graph oracle, not world validation'
NAMESPACE = hashlib.sha256(b'exact producer/runtime namespace').hexdigest()
OTHER_NAMESPACE = hashlib.sha256(b'changed producer/runtime namespace').hexdigest()
KEY = hashlib.sha256(b'complete invocation').hexdigest()


def fixture():
    ctx = dict(zip(s.FRAME_FIELDS, ('world', 'snapshot', 'calendar', 'frame', 'datum', 'scenario')))
    port = {'quantity': 'integer test quantity', 'unit': 'count',
            'support_id': 'cell', 'temporal_support': 'calendar'}
    calls = []

    def producer(context, inputs, incoming):
        calls.append(inputs['tag'])
        return s.emission(context, {'value': port},
            {'value': inputs['base'] + sum(incoming.values())}, evidence=E, status='MODELLED')

    registry = {'sum': {'sha256': H, 'run': producer, 'verify': lambda: None}}
    stages = []
    for ident, category, parents in (
            ('a', 'precipitation', ()), ('b', 'geology', ()),
            ('c', 'hydrology', ('a',)), ('d', 'settlements', ('b', 'c'))):
        stages.append({'stage_id': ident, 'category': category, 'producer_id': 'sum',
            'producer_sha256': H, 'inputs': {'base': 1, 'tag': ident},
            'dependencies': {parent: {'stage_id': parent, 'output': 'value',
                                     'port': deepcopy(port)} for parent in parents},
            'outputs': {'value': deepcopy(port)}, 'missing_inputs': [], 'mode': 'GENERATED',
            'acceptance': {'status': 'BOUNDED_REFERENCE_VERIFIED', 'evidence': E}})
    return {'schema': 'diadem.snapshot-graph-recipe.r11', 'context': ctx,
        'stages': stages, 'required_categories': ['precipitation', 'hydrology',
        'settlements', 'geology'], 'evidence': E}, registry, calls


class MemoryStore:
    """Returns whatever was saved: isolates the executor's own row validation."""
    def __init__(self):
        self.records = {}

    def get(self, key):
        return deepcopy(self.records.get(key))

    def put(self, key, value):
        self.records[key] = deepcopy(value)


class KernelTests(unittest.TestCase):
    def test_corrupt_cached_rows_are_never_silently_recomputed(self):
        for field in ('invocation_sha256', 'product_sha256', 'producer_executed',
                      'extra', 'context', 'mode', 'row_extra', 'extras_type'):
            with self.subTest(field=field):
                recipe, registry, calls = fixture()
                store = MemoryStore()
                first = executor.run(s, recipe, registry, store=store)
                record = store.records[first['state']['rows']['a']['invocation_sha256']]
                if field in ('invocation_sha256', 'product_sha256'):
                    record['row'][field] = '0' * 64
                elif field == 'producer_executed':
                    record['row'][field] = 1
                elif field == 'extra':
                    record['extra'] = None
                elif field == 'row_extra':
                    record['row']['extra'] = None
                elif field == 'extras_type':
                    record['artifacts'] = []
                elif field == 'context':
                    record['row']['product']['context']['world_id'] = 'wrong'
                    record['row']['product_sha256'] = s.sha(record['row']['product'])
                else:
                    record['row']['product']['status'] = 'SUPPLIED_CONSTRAINT'
                    record['row']['product_sha256'] = s.sha(record['row']['product'])
                calls.clear()
                stats = {}
                with self.assertRaises(ValueError):
                    executor.run(s, recipe, registry, store=store, stats=stats)
                self.assertEqual(calls, [])
                self.assertFalse(stats['completed'])

    def test_producer_source_drift_does_not_commit(self):
        recipe, registry, _ = fixture()
        store = MemoryStore()
        original = registry['sum']['run']
        drifted = [False]

        def producer(*args):
            value = original(*args)
            drifted[0] = True
            return value

        def verify():
            if drifted[0]:
                raise ValueError('source changed mid-call')

        registry['sum'].update(run=producer, verify=verify)
        with self.assertRaisesRegex(ValueError, 'mid-call'):
            executor.run(s, recipe, registry, store=store)
        self.assertEqual(store.records, {})

    def test_distinct_namespace_cannot_reuse(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'cache'
            w12_store.Store(root, NAMESPACE).put(KEY, {'n': 1})
            changed = w12_store.Store(root, OTHER_NAMESPACE)
            self.assertIsNone(changed.get(KEY))
            changed.put(KEY, {'n': 2})
            self.assertEqual(w12_store.Store(root, NAMESPACE).get(KEY), {'n': 1})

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
        names = {path.name for path in w12_graph._KERNEL}
        self.assertEqual(names, {'w12_snapshot.py', 'w12_executor.py', 'w12_store.py'})
        plan = Plan()
        binding = w12_graph._Binding(plan, s)
        before = w12_graph._source_records(), jobs._sources()
        read = Path.read_bytes

        def edited(path):
            data = read(path)
            return data + b'# kernel-only edit' if path.name == 'w12_executor.py' else data

        with patch.object(Path, 'read_bytes', edited):
            after = w12_graph._source_records(), jobs._sources()
            binding.verify()  # bound once: per-stage verify does not re-read the kernel
            rebound = w12_graph._Binding(plan, s)
        self.assertNotEqual(before[0], after[0])
        self.assertNotEqual(binding.identity, rebound.identity)  # Store namespace changes
        self.assertNotEqual(before[1], after[1])  # job resume -> SOURCE_MISMATCH
        plan.plan_id = 'b' * 64  # live plan/context check stays per stage
        with self.assertRaisesRegex(ValueError, 'identity/context changed'):
            binding.verify()


class Plan:
    def __init__(self):
        self.plan_id = H
        self.context = dict(zip(s.FRAME_FIELDS, ('w', 's', 'c', 'f', 'd', 'x')))

    def verify(self):
        pass

    run = verify_product = read_fields = statistics = verify


if __name__ == '__main__':
    unittest.main()
