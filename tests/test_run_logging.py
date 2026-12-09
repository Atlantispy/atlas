"""A closed diagnostic stream must allow the workload to continue."""
from contextlib import redirect_stderr
import io
import unittest

from atlas_shared.execution.run_logging import emit


class RunLoggingTests(unittest.TestCase):
    def test_emit_tolerates_closed_stderr(self):
        stream = io.StringIO()
        stream.close()
        with redirect_stderr(stream):
            emit('WARNING', 'seed ignored')
