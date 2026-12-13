"""Run with a completed sequential IV1 pilot's rt/python.exe -I -B tests/installed_iv1_receipt.py."""

from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


def altered(pin):
    return ('1' if pin[0] == '0' else '0') + pin[1:]


class InstalledReceiptTest(unittest.TestCase):
    def test_interval_reader_recovery(self):
        home = Path(sys.executable).parent.parent
        output = Path('attempt/reader-interval')
        terminal = output / 'reopen-final.json'
        verdict = Path('store/reader-verdict-interval-0001.json')
        catalog = Path('store/interval-catalog.json')
        adoption = Path('store/adopted-interval-0001.json')
        original = {name: (home / name).read_bytes() for name in (terminal, catalog, adoption)}
        if (home / verdict).exists():
            original[verdict] = (home / verdict).read_bytes()
        for name, data in original.items():
            self.addCleanup(lambda path, before: self.assertEqual(path.read_bytes(), before, str(path)),
                            home / name, data)

        final = json.loads(original[terminal])
        self.assertEqual(final['status'], 'PASS_INTERVAL_INDEPENDENT_REOPEN')
        self.assertIsNone(final.get('reuse_previous_run'))
        sequential = 'Moved-copy finalisation requires a sequential non-overlap pilot'
        self.assertIsNone(final.get('overlap_gate_sha256'), sequential)
        reopened = json.loads((home / output / 'reopen.json').read_bytes())
        self.assertFalse(reopened.get('review_only'))
        overlap = {'overlap_gate', 'overlap_wait_spec', 'admitted_ahead', 'gate_wait_seconds'}
        self.assertTrue(overlap.isdisjoint(reopened), sequential)
        pin = final['producer_receipt_sha256']
        verdict_pin = final['verdict_sha256']
        if verdict in original:
            self.assertEqual(sha256(original[verdict]).hexdigest(), verdict_pin)
        self.assertEqual(json.loads(original[adoption])['verdict_sha256'], verdict_pin)

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            shutil.copytree(home / 'native', root / 'native')
            # Finalisation must create both the terminal record and the verdict itself.
            for name in (
                'profile.json',
                'ac/p31-hi-data-r1/HISTORICAL-INPUTS-r1.json',
                'attempt/run-interval/run.json',
                'attempt/run-interval/run.guard.json',
                'attempt/run-interval/run.guard-control.json',
                output / 'reopen.json',
                output / 'reopen.guard.json',
                output / 'reopen.guard-control.json',
                'store/runner-record-interval-0000.json',
                'store/reader-verdict-interval-0000.json',
                'store/interval-0000.sqlite',
                'store/runner-record-interval-0001.json',
                'store/sealed-awaiting-reader-interval-0001.json',
                'store/interval-0001.sqlite',
                catalog,
                adoption,
            ):
                (root / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(home / name, root / name)

            private = root / 'native/atlas_tectonics/_private/integration'
            reader = private / 'reopen_fresh_restart.py'

            def run_reader(*args):
                return subprocess.run(
                    [sys.executable, '-I', '-B', str(reader), '--profile', str(root / 'profile.json'),
                     '--profile-sha256', final['profile_sha256'], '--save-root', str(root),
                     '--mode', 'interval', *args],
                    cwd=root, capture_output=True, text=True, timeout=120,
                )

            valid = run_reader('--producer-receipt-sha256', pin)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            result = json.loads(valid.stdout)
            self.assertEqual(result['status'], 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION')
            self.assertIs(result['production_acceptance'], False)
            command = result['command']
            self.assertEqual(command[command.index('--launch') - 1], str(private / 'heat/continuation_guard.py'))
            self.assertEqual(command[command.index('--output') + 1], str(root / 'attempt/reader-interval/reopen.json'))
            self.assertEqual(command[command.index('--workload') - 1], str(reader))
            self.assertEqual(command[command.index('--producer-receipt-sha256') + 1], pin)

            wrong = run_reader('--producer-receipt-sha256', altered(pin))
            self.assertEqual(wrong.returncode, 1, wrong.stderr)
            self.assertIn('GateRefused: JSON record SHA-256 differs from supplied pin', wrong.stderr)

            finished = run_reader(
                '--finalise', '--producer-receipt-sha256', pin,
                '--reopen-receipt-sha256', final['reopen_receipt_sha256'],
                '--guard-receipt-sha256', sha256((home / output / 'reopen.guard.json').read_bytes()).hexdigest(),
                '--guard-control-sha256', sha256((home / output / 'reopen.guard-control.json').read_bytes()).hexdigest(),
            )
            self.assertEqual(finished.returncode, 0, finished.stderr + finished.stdout)
            summary = ('status', 'errors', 'verdict_sha256', 'width_gate_passed')
            self.assertEqual(json.loads(finished.stdout), {key: final[key] for key in summary})
            self.assertEqual((root / terminal).read_bytes(), original[terminal])
            written = (root / verdict).read_bytes()
            if verdict in original:
                self.assertEqual(written, original[verdict])
            else:
                self.assertEqual(sha256(written).hexdigest(), verdict_pin)

            refused = run_reader('--adopt', '--verdict-sha256', altered(verdict_pin))
            self.assertEqual(refused.returncode, 1, refused.stderr)
            self.assertIn('durable record differs from its recorded SHA-256', refused.stderr)
            self.assertEqual((root / catalog).read_bytes(), original[catalog])

            # S-4: promotion succeeded but the caller missed the reply.
            replay = run_reader('--adopt', '--verdict-sha256', verdict_pin)
            self.assertEqual(replay.returncode, 0, replay.stderr)
            reply = json.loads(replay.stdout)
            self.assertEqual(reply['status'], 'ADOPTED_AFTER_INDEPENDENT_READER')
            self.assertEqual(Path(reply['adopted']).resolve(), root / adoption)
            self.assertEqual(reply['sha256'], sha256(original[adoption]).hexdigest())
            for name in (catalog, adoption):
                self.assertEqual((root / name).read_bytes(), original[name], str(name))


if __name__ == '__main__':
    unittest.main()
