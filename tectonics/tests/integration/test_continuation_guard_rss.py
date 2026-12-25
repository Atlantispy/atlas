"""Subprocess test verifying ContinuationGuard stops a child cleanly on rss_limit (#145)."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

from atlas_tectonics._private.integration.heat import continuation_guard as CG


_CHILD_SOURCE = """
import json
from pathlib import Path
import sys
import time
from atlas_tectonics._private.integration.heat import continuation_guard as CG

out = Path(sys.argv[1])
record = {'status': 'RUNNING', 'errors': []}

def save():
    out.write_text(json.dumps(record), encoding='utf-8')

save()
guard = CG.ContinuationGuard(out, record, save, rss_bytes=128 << 20, sample_interval=0.05, grace_seconds=1.0)
try:
    guard.phase('rss-probe')
    # Allocate and touch pages so resident set exceeds the 128 MiB guard limit.
    chunks = [bytearray(b'\\x01') * (16 << 20) for _ in range(12)]
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        guard.check()
        time.sleep(0.02)
    del chunks
finally:
    try:
        guard.close()
    except CG.GuardAborted:
        pass
"""


@unittest.skipUnless(sys.platform == 'win32', 'WindowsJob guard supervisor')
class ContinuationGuardRssLimit(unittest.TestCase):
    def test_child_exceeding_rss_limit_stops_cleanly(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / 'run.json'
            child = Path(folder) / 'child.py'
            child.write_text(_CHILD_SOURCE, encoding='utf-8')
            rc = CG.supervise(out, [sys.executable, '-B', str(child), str(out)],
                              rss_bytes=128 << 20, sample_interval=0.05, grace_seconds=1.0)
            self.assertEqual(rc, 2)
            receipt = json.loads(out.with_suffix('.guard.json').read_text(encoding='utf-8'))
            self.assertEqual(receipt['reason'], 'rss_limit')
            self.assertIn(receipt['status'], ('PARENT_EXITED', 'HARD_STOPPED'))
            self.assertEqual(receipt['limits']['rss_bytes'], 128 << 20)
            self.assertGreater(receipt['sampled_peak_bytes']['process_tree_rss'], 128 << 20)
            self.assertEqual(receipt['cleanup']['remaining'], [])
            self.assertTrue(receipt['workload_exit_confirmed'])


if __name__ == '__main__':
    unittest.main()
