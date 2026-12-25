"""CollarWorkflow reads each saved interval once: it walks on from the head it holds."""
import importlib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from atlas_tectonics._private.integration import workflow_transfer
from atlas_tectonics.integration.coupling import regional_workflow as W
from atlas_tectonics.integration.resources import canonical_json

# Loaded first so it keeps the real snapshot class; setUp's mock would otherwise stay in it for later tests.
importlib.import_module('atlas_tectonics.regional.collar3d')


class Store:
    """Immutable records behind a change token, as ArrayStore gives them."""

    def __init__(self, count, kind='root'):
        self.rows, self.keys, self.looked = {}, [], []
        self.add(kind)
        for _ in range(count):
            self.add()

    def add(self, kind='successor'):
        key = 'root' if not self.keys else W.CollarWorkflow._key('successor', self.keys[-1])
        self.rows[key] = dict(key=key, kind=kind, sequence=len(self.keys), state=len(self.keys),
                              source_audit={}, workflow_id='w')
        self.keys.append(key)

    def change_token(self):
        return len(self.keys)

    def metadata(self, key):
        self.looked.append(key)
        return self.rows.get(key)


class CollarRefresh(unittest.TestCase):
    def setUp(self):
        self.read = []
        for patcher in (patch.object(W._COMPACT_PARTITION, 'workflow_arrays',
                                     side_effect=lambda store, key, budget: self.read.append(key) or {}),
                        patch('atlas_tectonics.regional.execution.RegionalMechanicalSnapshot'),
                        patch.object(W.CollarWorkflow, '_is_differential', return_value=False)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def workflow(self, store):
        made = object.__new__(W.CollarWorkflow)
        made._store, made._budget, made._exterior_owner = store, None, None
        made._collar = SimpleNamespace(restore=lambda state, arrays: state)
        made._root, made._head, made._token = canonical_json(store.rows['root']), None, None
        return made

    def test_a_new_workflow_restores_its_root_once(self):
        store = Store(0)
        flow = self.workflow(store)
        self.assertEqual((flow.state, flow.state), (0, 0))
        self.assertEqual(self.read, ['root'])

    def test_a_long_history_opens_at_its_last_interval_and_follows_another_writer(self):
        store = Store(300)
        flow = self.workflow(store)
        self.assertEqual(flow.state, 300)
        self.assertEqual(self.read, store.keys[-1:])
        store.looked.clear()
        store.add()
        store.add()
        self.assertEqual(flow.state, 302)
        self.assertEqual(self.read, [store.keys[300], store.keys[302]])
        self.assertEqual(len(store.looked), 3)

    def test_an_unrelated_write_does_not_restore_the_same_head(self):
        store = Store(2)
        flow = self.workflow(store)
        self.assertEqual(flow.state, 2)
        store.looked.clear()
        with patch.object(store, 'change_token', return_value='other'):
            self.assertEqual((flow.state, flow.state), (2, 2))
        self.assertEqual((len(self.read), len(store.looked)), (1, 1))

    def test_a_transferred_root_is_restored_from_its_base(self):
        store = Store(0, 'migrated-root')
        flow = self.workflow(store)

        def restore(workflow, root, token):
            workflow._head, workflow._state, workflow._token = root, 'base', token

        with patch.object(workflow_transfer, 'restore_migrated_root', side_effect=restore) as restored:
            self.assertEqual((flow.state, flow.state), ('base', 'base'))
        self.assertEqual((restored.call_count, self.read), (1, []))
        store.add()
        self.assertEqual(flow.state, 1)


if __name__ == '__main__':
    unittest.main()
