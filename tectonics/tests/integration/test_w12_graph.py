"""Public graph adapter guards with a tiny fake plan; no physical solves."""
from copy import deepcopy
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'tools'))
import tectonics.tools.run.w12_graph as w12_graph


class FakePlan:
    def __init__(self):
        self.plan_id = '1'*64
        self.context = dict(world_id='SYNTHETIC', snapshot_id='fake-final',
            calendar_id='seconds-from-test-epoch', spatial_frame_id='test-strip',
            vertical_reference='test-depth-datum', scenario_id='fake-plan')
        self.field = np.frombuffer(np.array([1., 2., 4.], dtype='<f8').tobytes(), dtype='<f8')
        self.product = dict(schema='atlas.fake-tectonics-product.v1', plan_id=self.plan_id,
            context=deepcopy(self.context), source_status='WORKING NON-CANON',
            data_id=hashlib.sha256(self.field.tobytes()).hexdigest(),
            accounts=dict(physical_owner='supplied synthetic test', unknown_heat=True),
            limitations=['No physical acceptance'], restart=dict(checkpoint_id='2'*64))
        self.run_count = self.read_count = 0

    def run(self, output_index=None):
        if output_index is not None:
            raise AssertionError('adapter must request the declared final output')
        self.run_count += 1
        return deepcopy(self.product)

    def read_fields(self, value):
        self.read_count += 1
        return {'displacement_m': self.field}

    def statistics(self):
        return dict(computed_outputs=self.run_count)


class W12GraphTests(unittest.TestCase):
    def test_explicit_dependency_consumes_fields_and_preserves_provenance(self):
        plan = FakePlan()
        before = set(sys.modules)
        result = w12_graph.run_graph(plan)
        self.assertEqual(result['graph']['status'], 'EXECUTED')
        self.assertEqual(result['execution']['computed_stage_ids'], ['tectonics', 'inspect'])
        self.assertEqual(result['product'], plan.product)
        self.assertEqual(result['inspection']['source_product'], plan.product)
        field = result['inspection']['fields']['displacement_m']
        self.assertEqual(field, dict(dtype='<f8', shape=[3], nbytes=24,
                                     sha256=plan.product['data_id']))
        self.assertEqual((plan.run_count, plan.read_count), (1, 1))
        self.assertFalse(result['physical_acceptance'])
        self.assertFalse(result['graph']['production_authorised'])
        self.assertFalse(result['graph']['category_closure']['plate_tectonics']['domain_acceptance_declared'])
        added = set(sys.modules)-before
        self.assertFalse(any(name == 'work' or name.startswith('work.') for name in added))

    def test_warm_restore_reuses_both_stages_without_physics(self):
        plan = FakePlan()
        with tempfile.TemporaryDirectory() as directory:
            first = w12_graph.run_graph(plan, graph_cache_root=Path(directory)/'cache')
            warm = w12_graph.run_graph(plan, graph_cache_root=Path(directory)/'cache')
        self.assertEqual(first['graph'], warm['graph'])
        self.assertEqual(first['binding'], warm['binding'])
        self.assertEqual(warm['execution']['reused_stage_ids'], ['tectonics', 'inspect'])
        self.assertEqual(warm['execution']['computed_stage_ids'], [])
        self.assertEqual((plan.run_count, plan.read_count), (1, 1))


if __name__ == '__main__':
    unittest.main()
