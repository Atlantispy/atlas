"""Run with a trusted, completed IV1 pilot's rt/python.exe -I -B tests/installed_iv1_receipt.py."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


class InstalledReceiptTest(unittest.TestCase):
    def test_interval_reader_preflight(self):
        home = Path(sys.executable).parent.parent
        final = json.loads((home / 'attempt/reader-interval/reopen-final.json').read_bytes())
        self.assertEqual(final['status'], 'PASS_INTERVAL_INDEPENDENT_REOPEN')
        pin = final['producer_receipt_sha256']
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            shutil.copytree(home / 'native', root / 'native')
            for name in (
                'profile.json',
                'ac/p31-hi-data-r1/HISTORICAL-INPUTS-r1.json',
                'attempt/run-interval/run.json',
                'attempt/run-interval/run.guard.json',
                'attempt/run-interval/run.guard-control.json',
                'store/runner-record-interval-0000.json',
                'store/reader-verdict-interval-0000.json',
                'store/runner-record-interval-0001.json',
                'store/sealed-awaiting-reader-interval-0001.json',
                'store/interval-0001.sqlite',
            ):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(home / name, root / name)

            private = root / 'native/atlas_tectonics/_private/integration'
            reader = private / 'reopen_fresh_restart.py'

            def preflight(receipt):
                return subprocess.run(
                    [sys.executable, '-I', '-B', str(reader), '--profile', str(root / 'profile.json'),
                     '--profile-sha256', final['profile_sha256'], '--save-root', str(root),
                     '--mode', 'interval', '--producer-receipt-sha256', receipt],
                    cwd=root, capture_output=True, text=True, timeout=120,
                )

            valid = preflight(pin)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            result = json.loads(valid.stdout)
            self.assertEqual(result['status'], 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION')
            self.assertIs(result['production_acceptance'], False)
            command = result['command']
            self.assertEqual(command[command.index('--launch') - 1], str(private / 'heat/continuation_guard.py'))
            self.assertEqual(command[command.index('--output') + 1], str(root / 'attempt/reader-interval/reopen.json'))
            self.assertEqual(command[command.index('--workload') - 1], str(reader))
            self.assertEqual(command[command.index('--producer-receipt-sha256') + 1], pin)

            wrong = preflight(('1' if pin[0] == '0' else '0') + pin[1:])
            self.assertEqual(wrong.returncode, 1, wrong.stderr)
            self.assertIn('GateRefused: JSON record SHA-256 differs from supplied pin', wrong.stderr)


if __name__ == '__main__':
    unittest.main()
