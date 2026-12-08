"""The qualification END factory refuses a live interval its table was not keyed for (dev228).

iv2-dev227: a root identity change produced a new interval, and the fixed table kept the old cell IDs. A
declared qualification run must now stop at the factory call, naming both intervals.
"""
from types import SimpleNamespace
from unittest import mock
import unittest

from atlas_tectonics._private.integration.geometry import endpoint_factory as EF


class IntervalIdentity(unittest.TestCase):
    def test_other_interval_refused_before_grid_read(self):
        provider = SimpleNamespace(GRID_SHA=EF.GRID_SHA)
        with mock.patch.object(EF, '_process_record'), mock.patch.object(EF, '_pinned', return_value=b'{}'), \
                mock.patch.object(EF.importlib, 'import_module', return_value=provider):
            factory = EF.make_factory(run_root='unused', grid_path='never-read')
        with self.assertRaisesRegex(ValueError, f'is for interval {EF.INTERVAL_ID}, not stale'):
            factory(interval=SimpleNamespace(interval_id='stale'), partition=None, funding=None, bounds=None,
                    closed_graph=None, budget=None)


class RouteSelection(unittest.TestCase):
    def test_only_a_declared_root_selects_the_fixed_table(self):
        from atlas_tectonics._private.integration.run_fresh_interval import qualification_root
        for value, expected in (('', None), ('  ', None), (r'C:\q', r'C:\q')):
            with mock.patch.dict('os.environ', {'ATLAS_REAL_INPUT_QUALIFICATION': value}):
                root = qualification_root()
                self.assertEqual(None if root is None else str(root), expected)
        with mock.patch.dict('os.environ', clear=True):
            self.assertIsNone(qualification_root())


if __name__ == '__main__':
    unittest.main()
