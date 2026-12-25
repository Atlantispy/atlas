"""The interval result summary a person can be sent: read back unchanged, refused when altered."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import tectonics.tools.report.interval_result as tool

BODY = {
    'schema': tool.SCHEMA, 'interval': 1, 'time_s': 0.001, 'duration_s': 0.001,
    'plate_angular_velocity_rad_s': [[0.0, 0.0, 0.5], [0.0, 0.0, -0.25]],
    'temperature_k': {'cells': 4, 'minimum': 1.0, 'maximum': 2.0, 'mean': 1.5},
    'counts': {'plates': 2, 'network_vertices': 6, 'arrays': 3, 'array_bytes': 96},
    'provenance': dict.fromkeys(tool.PROVENANCE, 'x'),
}


class IntervalResultSummary(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name).resolve() / 'result.json'

    def write(self, summary):
        self.file.write_bytes(tool._canonical(summary))
        return tool.response(lambda: tool.read(self.file))

    def test_a_second_process_reads_the_summary_with_nothing_else_present(self):
        sealed = tool._sealed(BODY)
        self.file.write_bytes(tool._canonical(sealed))
        done = subprocess.run([sys.executable, '-B', tool.__file__, 'read', '--file', str(self.file)],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertEqual(json.loads(done.stdout), {'schema': tool.SCHEMA, 'status': 'ok', 'summary': sealed})

    def test_the_exporter_version_is_not_compared(self):
        body = {**BODY, 'provenance': {**BODY['provenance'], 'exporter_version': '9.9.9'}}
        self.assertEqual(self.write(tool._sealed(body))['status'], 'ok')

    def test_altered_unknown_and_oversized_summaries_are_refused(self):
        sealed = tool._sealed(BODY)
        cases = {
            'changed value': {**sealed, 'time_s': 2.0},
            'other schema': tool._sealed({**BODY, 'schema': 'atlas.interval-result-summary.v2'}),
            'extra field': tool._sealed({**BODY, 'note': 'x'}),
            'plate count': tool._sealed({**BODY, 'counts': {**BODY['counts'], 'plates': 3}}),
            'bool as number': tool._sealed({**BODY, 'time_s': True}),
        }
        for name, summary in cases.items():
            with self.subTest(name):
                self.assertEqual(self.write(summary)['error']['code'], 'INVALID_SUMMARY')
        self.file.write_bytes(b' ' * (tool.MAX_SUMMARY + 1))
        self.assertEqual(tool.response(lambda: tool.read(self.file))['error']['code'], 'INPUT_LIMIT')

    def test_a_uniform_field_has_its_mean_within_its_range(self):
        import numpy as np
        heat = tool._heat(np.full(7, 273.15))               # the plain mean rounds one step above the maximum
        self.assertEqual(heat['minimum'], heat['mean'])
        self.assertEqual(self.write(tool._sealed({**BODY, 'temperature_k': heat}))['status'], 'ok')

    def test_a_missing_store_reports_instead_of_raising(self):
        self.assertEqual(tool.response(lambda: tool.export(self.file.parent))['status'], 'error')

    def test_a_wrong_memory_setting_is_named(self):
        (self.file.parent/'interval-catalog.json').touch()
        with mock.patch.dict('os.environ', ATLAS_RESOURCES='junk'):
            error = tool.response(lambda: tool.export(self.file.parent))['error']
        self.assertEqual(error['code'], 'INVALID_SETTING')
        self.assertIn('ATLAS_RESOURCES', error['message'])

    def test_no_free_memory_is_named(self):
        (self.file.parent/'interval-catalog.json').touch()
        machine = dict(physical_cores=8, available_bytes=2 << 30, total_bytes=32 << 30)
        with mock.patch('atlas_shared.machine.resources_monitor.reading', return_value=machine), \
                mock.patch.dict('os.environ', ATLAS_RESOURCES=''):
            error = tool.response(lambda: tool.export(self.file.parent))['error']
        self.assertEqual(error['code'], 'RESOURCE_LIMIT')
        self.assertIn('no memory is free', error['message'])


if __name__ == '__main__':
    unittest.main()
