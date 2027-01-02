"""Run from the checkout using a trusted, completed sequential IV1 pilot of this build.

rt/python.exe -I -B tests/installed_iv1_receipt.py
Qualify the command preview, producer pin refusal and lost adoption reply on a moved copy.
The outer test can be isolated. The reader needs the declared booking and hash seed zero.
First promotion and workload admission belong to the actual chain.
"""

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
        verdict = Path('store/reader-verdict-interval-0001.json')
        catalog = Path('store/interval-catalog.json')
        adoption = Path('store/adopted-interval-0001.json')
        original = {name: (home / name).read_bytes() for name in (catalog, adoption, verdict)}
        for name, data in original.items():
            self.addCleanup(lambda path, before: self.assertEqual(path.read_bytes(), before, str(path)),
                            home / name, data)

        self.addCleanup(setattr, sys, 'path', sys.path.copy())
        sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'tools'), str(home / 'native')]
        from runs import iv1_chain as chain
        from atlas_shared.execution.save_points import canonical

        config = json.loads((home / 'CHAIN-CONFIG.json').read_bytes())
        env = chain.child_environment(config['environment'])
        booking = config['bookings']['reader-interval']
        issued = json.loads(original[verdict])
        adopted = json.loads(original[adoption])
        pin = issued['producer_receipt_sha256']
        self.assertEqual(sha256(original[verdict]).hexdigest(), adopted['verdict_sha256'])
        reopened = json.loads((home / output / 'reopen.json').read_bytes())
        self.assertFalse(reopened.get('review_only'))
        self.assertIsNone(reopened.get('reuse_previous_run'))
        overlap = {'overlap_gate', 'overlap_wait_spec', 'admitted_ahead', 'gate_wait_seconds'}
        self.assertTrue(overlap.isdisjoint(reopened), 'Recovery requires a sequential pilot')

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            # --save-root rebases the mutable files while the installed package stays in place.
            for name in (
                'profile.json',
                'ac/p31-hi-data-r1/HISTORICAL-INPUTS-r1.json',
                'attempt/run-interval/run.json',
                'attempt/run-interval/run.guard.json',
                'attempt/run-interval/run.guard-control.json',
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

            reader = home / 'native/atlas_tectonics/_private/integration/reopen_fresh_restart.py'

            def run_reader(*args):
                return subprocess.run(
                    [sys.executable, '-s', '-P', '-B', str(reader), '--profile', str(root / 'profile.json'),
                     '--profile-sha256', config['profile']['sha256'], '--save-root', str(root),
                     '--mode', 'interval', '--booking-bytes', str(booking['bytes']),
                     '--booking-basis', booking['basis'], *args],
                    env=env, cwd=root, capture_output=True, text=True, timeout=120,
                )

            valid = run_reader('--producer-receipt-sha256', pin)
            self.assertEqual(valid.returncode, 0, valid.stderr)
            result = json.loads(valid.stdout)
            self.assertEqual(result['status'], 'SOURCE_BOUND_COMMAND_ONLY_NOT_ADMISSION')
            self.assertIs(result['production_acceptance'], False)
            command = result['command']
            self.assertEqual(Path(command[command.index('--commit-interval') - 1]).resolve(), reader.resolve())
            self.assertEqual(command[command.index('--producer-receipt-sha256') + 1], pin)

            wrong = run_reader('--producer-receipt-sha256', altered(pin))
            self.assertEqual(wrong.returncode, 1, wrong.stderr)
            self.assertIn('GateRefused: JSON record SHA-256 differs from supplied pin', wrong.stderr)

            # There is no caller-supplied verdict pin now. Break its link to the producer.
            commit = ('--commit-interval', '--producer-receipt-sha256', pin)
            (root / verdict).write_bytes(canonical(dict(issued, producer_receipt_sha256=altered(pin))))
            refused = run_reader(*commit)
            self.assertEqual(refused.returncode, 1, refused.stderr)
            self.assertIn('issued reader verdict differs from this producer', refused.stderr)
            self.assertEqual((root / catalog).read_bytes(), original[catalog])

            # S-4 recovery uses the issued status family. Exercise the original pair and
            # its counterpart in the other format with the same proof and catalogue.
            families = {chain.COMMIT_READER_PASS['interval']: chain.COMMIT_ADOPTED,
                        chain.READER_PASS['interval']: chain.ADOPTED}
            self.assertEqual(adopted['status'], families[issued['status']])
            for status in families:
                with self.subTest(status=status):
                    raw, saved = original[verdict], original[adoption]
                    if status != issued['status']:
                        raw = canonical(dict(issued, status=status))
                        saved = canonical(dict(adopted, status=families[status],
                                               verdict_sha256=sha256(raw).hexdigest()))
                    (root / verdict).write_bytes(raw)
                    (root / adoption).write_bytes(saved)
                    replay = run_reader(*commit)
                    self.assertEqual(replay.returncode, 0, replay.stderr)
                    reply = json.loads(replay.stdout)
                    self.assertEqual(reply['status'], families[status])
                    self.assertEqual(Path(reply['adopted']).resolve(), root / adoption)
                    self.assertEqual(reply['sha256'], sha256(saved).hexdigest())
                    for name, before in ((catalog, original[catalog]), (verdict, raw), (adoption, saved)):
                        self.assertEqual((root / name).read_bytes(), before, str(name))


if __name__ == '__main__':
    unittest.main()
