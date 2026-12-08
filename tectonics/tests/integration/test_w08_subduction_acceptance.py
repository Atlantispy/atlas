"""Source adjudication and retained evidence, not another coupled campaign."""
from contextlib import redirect_stdout
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
def read(path): return json.loads(path.read_text(encoding='utf-8'))
def sha(path): return hashlib.sha256(path.read_bytes()).hexdigest()


class SubductionAcceptanceTests(unittest.TestCase):
    def test_source_resolution_preserves_physics_and_historical_limits(self):
        old=read(ROOT/'cases/w08_subduction_r2.json')
        new=read(ROOT/'cases/w08_subduction_r3.json')
        self.assertEqual(new['predecessor_sha256'],sha(ROOT/'cases/w08_subduction_r2.json'))
        self.assertEqual(new['parent_design_sha256'],sha(ROOT/'docs/W08_REGIMES.md'))
        metadata={'schema','adapter_id','predecessor_fixture','predecessor_sha256',
            'original_2008_operator_binding','thermal_operator_source','interpretation'}
        for key,value in old.items():
            if key not in metadata:
                self.assertEqual(new[key],value,key)
        self.assertEqual(new['original_2008_operator_binding'],'RESOLVED_INDEPENDENT_WEAK_FORM')
        self.assertTrue(new['published_problem_comparison_permitted'])
        self.assertFalse(new['original_2008_acceptance_permitted'])
        self.assertEqual(new['historical_contributor_code_equivalence'],'NOT_VERIFIED')
        self.assertFalse(new['source_resolution']['scientific_operator_changed'])
        self.assertFalse(new['source_resolution']['numerical_gates_changed'])

    def test_new_driver_binds_resolved_adapter_without_claiming_historical_replay(self):
        spec=importlib.util.spec_from_file_location('subduction_comparison_driver',ROOT/'tools/check/check_w08_subduction.py')
        driver=importlib.util.module_from_spec(spec)
        spec.loader.exec_module(driver)
        with tempfile.TemporaryDirectory() as folder:
            report=Path(folder)/'report.json'
            args=['check_w08_subduction','--cases','1a','--spacing','24','--report',str(report)]
            with patch('sys.argv',args),redirect_stdout(io.StringIO()): driver.main()
            result=read(report)
        self.assertEqual(result['run_status'],'FINISHED')
        self.assertEqual(result['rows'][0]['status'],'COMPUTED')
        self.assertEqual(result['operator_binding'],'RESOLVED_INDEPENDENT_WEAK_FORM')
        self.assertTrue(result['published_problem_comparison_permitted'])
        self.assertEqual(result['fixture_sha256'],sha(ROOT/'cases/w08_subduction_r3.json'))
        self.assertEqual(result['original2008_acceptance'],'NOT_CLAIMED_HISTORICAL_IMPLEMENTATION')
        self.assertFalse(result['rows'][0]['statistics']['original2008_source_exact'])
        self.assertEqual(result['refinement'],{})  # one grid cannot certify convergence


if __name__=='__main__': unittest.main()
