"""Exercise the CI lint entry point against a short local Git history."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


TOOL = Path(__file__).resolve().parents[1] / "tools" / "check_introduced_ruff.py"


@unittest.skipUnless(shutil.which("ruff"), "Ruff is required for the CI lint fixture")
class IntroducedRuffTests(unittest.TestCase):
    def test_renamed_file_and_repeated_finding(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp)

            def git(*args):
                return subprocess.check_output(["git", *args], cwd=repo)

            def commit():
                git("add", "-A")
                git("-c", "user.name=fixture", "-c", "user.email=fixture@localhost",
                    "-c", "commit.gpgSign=false", "commit", "-qm", "fixture")

            def lint(*args):
                return subprocess.run([sys.executable, "-I", "-B", str(TOOL), *args],
                                      cwd=repo, capture_output=True, text=True)

            git("init", "-q")
            original = repo / "original.py"
            original.write_text("print(missing)\n", encoding="utf-8")
            commit()
            renamed = repo / "renamed.py"
            original.rename(renamed)
            commit()
            clean = lint()
            self.assertEqual(clean.returncode, 0, clean.stderr)
            renamed.write_text("print(missing)\nprint(missing)\n", encoding="utf-8")
            commit()
            for args in [(), ("0" * 40,)]:
                with self.subTest(args=args):
                    result = lint(*args)
                    self.assertEqual(result.returncode, 1, result.stderr)
                    self.assertEqual(result.stdout.strip(), "renamed.py:2: F821 Undefined name `missing`")
