"""A frozen correspondence table that lacks a booked cell stops before that cell's bounds are built.

iv2-dev227: a root identity change re-keyed the ridge-birth cells, the interval-1 table kept the old keys,
and the run failed with a KeyError after the cell's bounds and pieces. The lookup now precedes that work.
"""
from types import MappingProxyType, SimpleNamespace
import unittest

from atlas_tectonics._private.integration.geometry.endpoint_support_pieces import build_support_pieces


class StaleTotals(unittest.TestCase):
    def test_missing_booked_cell_named_before_bounds(self):
        row = {'voxel': {}, 'radial_layer': {'radius_m': 1, 'top_depth_m': 0, 'bottom_depth_m': 1},
               'components': [{'logical_cell_id': 'unbooked'}, {'logical_cell_id': 'stale'}]}
        posed = SimpleNamespace(record=lambda: {})

        def no_bounds(*args, **kwargs):
            raise AssertionError('bounds were requested for a cell the table does not name')

        V = SimpleNamespace(CartesianCell=SimpleNamespace(from_record=lambda record, budget: None),
                            RadialLayer=lambda *values, budget: None)
        H = SimpleNamespace(_unbooked=lambda booked, logical: logical not in booked)
        D = SimpleNamespace(_mesh_posed_support=lambda *args, **kwargs: posed, component_volume_bounds=no_bounds)
        support = SimpleNamespace(support_id='s0', record=lambda: row)
        with self.assertRaisesRegex(ValueError, 'booked cell stale is missing'):
            build_support_pieces(support, endpoint='end', integration_width=1, max_leaves=1, budget=None,
                arena=None, subdivisions=1, shared_lines=(), measures=None, booked={'stale': 1}, unbooked=[],
                interval_rays=None, context=None, nominal_totals=MappingProxyType({'renamed': 1}),
                piece_builder=None, D=D, H=H, W=SimpleNamespace(_decode=lambda value: value), V=V, B=None, E=None)


if __name__ == '__main__':
    unittest.main()
