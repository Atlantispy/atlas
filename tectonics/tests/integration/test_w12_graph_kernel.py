"""Focused regressions for the W12 graph kernel's identity."""
from pathlib import Path
import unittest
from unittest.mock import patch

from tectonics.tools.run import w12_graph, w12_snapshot as s
import tectonics.tools.run.tectonics_job as jobs


class KernelTests(unittest.TestCase):
    def test_kernel_only_edit_changes_binding_identity_and_job_sources(self):
        plan = Plan()
        binding = w12_graph._Binding(plan, s)
        before = jobs._sources()
        read = Path.read_bytes
        for name in ('w12_snapshot.py', 'w12_executor.py'):
            def edited(path, name=name):
                data = read(path)
                return data + b'# kernel-only edit' if path.name == name else data

            with self.subTest(kernel=name), patch.object(Path, 'read_bytes', edited):
                after = jobs._sources()
                rebound = w12_graph._Binding(plan, s)
                self.assertNotEqual(binding.identity, rebound.identity)  # binding identity changes
                self.assertNotEqual(before, after)  # job source set changes


class Plan:
    def __init__(self):
        self.plan_id = 'a' * 64
        self.context = dict(zip(s.FRAME_FIELDS, ('w', 's', 'c', 'f', 'd', 'x'), strict=True))


if __name__ == '__main__':
    unittest.main()
