"""CI tests for the one-cell finite-stock collar adoption check (#71)."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOL = ROOT / 'tools' / 'e4_collar_finite_adoption.py'
SHA256 = re.compile(r'[0-9a-f]{64}')


def _run(package_parent: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, '-I', '-B', str(TOOL), str(package_parent)],
        cwd=str(ROOT), capture_output=True, text=True, check=False,
    )


class E4CollarFiniteAdoptionCliTests(unittest.TestCase):
    def test_one_cell_collar_adoption_cli_passes(self):
        proc = _run(ROOT / 'tectonics' / 'src')
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        pairs = [token.split('=', 1) for token in proc.stdout.split() if '=' in token]
        tokens = dict(pairs)
        self.assertEqual(len(pairs), len(tokens), proc.stdout)
        for key in ('producer_geometry_id', 'augmented_graph_byte_id', 'adopted_augmented_graph_id'):
            self.assertIn(key, tokens, proc.stdout)
            self.assertIsNotNone(SHA256.fullmatch(tokens[key]), (key, tokens[key]))
        self.assertEqual(tokens['adopted_augmented_graph_id'], tokens['producer_geometry_id'])
        self.assertNotEqual(tokens['producer_geometry_id'], tokens['augmented_graph_byte_id'])

    def test_missing_package_parent_refuses(self):
        with tempfile.TemporaryDirectory() as missing_parent:
            proc = _run(Path(missing_parent))
        self.assertEqual(proc.returncode, 2, proc.stdout + proc.stderr)
        self.assertIn('package_parent must contain the selected atlas_tectonics package', proc.stderr)


if __name__ == '__main__':
    unittest.main()
