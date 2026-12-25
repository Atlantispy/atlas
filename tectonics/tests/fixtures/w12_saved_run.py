"""A finished run of the public W12 example, for tests that read a saved result.

SPDX-License-Identifier: AGPL-3.0-only
"""
from pathlib import Path
import subprocess
import sys
import tempfile

SCRIPT = Path(__file__).resolve().parents[2]/'tools'/'run'/'run_tectonics.py'


def saved_run(cls):
    """Make the eight-column example once for a test class (about 3 s) and return its folder."""
    folder = tempfile.TemporaryDirectory()
    cls.addClassCleanup(folder.cleanup)
    run = Path(folder.name)/'run'
    done = subprocess.run([sys.executable, '-B', str(SCRIPT), '--directory', str(run)], capture_output=True, text=True)
    if done.returncode:
        raise AssertionError(done.stderr[-4000:])
    return run
