"""Carved basal donor selection on the four fixed X-minus tiles (#138)."""
from fractions import Fraction as Q
import math
from types import SimpleNamespace
import unittest

import numpy as np

from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat import contact_field
from atlas_tectonics._private.integration.heat.contact_basal_entry import BasalEntry
from atlas_tectonics._private.integration.heat.contact_entrant import TrenchEntry
from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet
from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_streams import extract
from atlas_tectonics.integration.geometry.volume import _encoded

if __package__:
    from .test_contact_field import BASE, SPEED, TOP, TURN, trench
    from .test_contact_paths import field
else:
    from test_contact_field import BASE, SPEED, TOP, TURN, trench
    from test_contact_paths import field


def trial(tiles=(0, 2, 4, 6), *, interior=None):
    collar, faces, stocks, exchanges, origins, heat = {}, [], [], [], {}, {}
    for number, tile in enumerate(tiles):
        stock, cell, face = f's{number}', f'c{tile}', f'f{number}'
        node = 'finite-stock:'+stock
        collar[cell] = tile
        stocks.append(dict(stock_id=stock, stock_kind='reservoir',
                           stock_lineage=dict(kind='finite-basal-reservoir', physical_cell_id=stock)))
        faces.append(dict(face_id=face, upper=tile, side='z0',
                          corrected_normal_polynomial_m_s=[[1, 0, _encoded(Q(1))], [0, 1, _encoded(Q(-1))]]))
        exchanges.append(dict(face_id=face, direction='supply', stock_id=stock,
                              physical_cell_id=cell, volume_m3=tile+1))
        origins[node] = Q(1000+tile)
        heat[face, node, cell] = HEAT_CAPACITY*(tile+1)*(tile-3)
    graph = dict(native_directed_volumes=dict(faces=faces), selected_finite_inventory_volumes=stocks)
    streams = extract(graph, _index_transfers(graph, exchanges), {}, {}, {}, collar, Q(100))
    if interior is None:
        interior = SimpleNamespace(step=(150000., 100000., 120000.))
    return BasalEntry(interior, streams, origins, heat, TrenchEntry(trench(), SPEED, lambda f: TURN*f))


class BasalEntrants(unittest.TestCase):
    def test_field_base_nodes_distinguish_tile_seam_and_two_wall_entry(self):
        rock = field(8., dx=4., dz=2.)
        layer = trench(opening=(5853500, 6191000, 250000))
        sheet = BirthSheet(rock, layer, None, incoming=trial(interior=rock))
        f = contact_field._FIRST * contact_field.STAGES[0]
        for turn in (TURN, 0.):
            case = contact_field._Case(sheet.field_record(layer), 0, SPEED, None,
                                       lambda t: t*turn, sheet, rock.rock, contact_field.DEGREE)
            # One column of _Case.data's base load. The first node is also on Z-.
            s = case.s.x[case.s.at(0.)]
            y = s+case.base*math.tan(case.turned(f))
            if turn:
                kelvin, _ = case.inner(case.base, y, case.along[1:2], f)
                np.testing.assert_array_equal(kelvin, [997.])
                with self.assertRaisesRegex(Refused, 'simultaneous collar wall entries'):
                    case.inner(case.base, y, case.along[:1], f)
            else:
                with self.assertRaisesRegex(Refused, 'basal donor at a tile seam'):
                    case.inner(case.base, y, case.along[1:2], f)

    def test_mixed_batch_uses_directed_joules_and_physical_yz(self):
        # Local (s,t)=(.75,.25) in each tile. The projected normal is s-t.
        incoming = trial()
        point = np.array([[BASE, -25000., -90000.], [TOP, 10., 500.],
                          [BASE, 75000., -90000.], [BASE, -25000., 30000.], [BASE, 75000., 30000.]])
        wall = np.array([-1, 1, -1, -1, -1])
        f, clock = np.full(5, .5), np.array([1., 0., 0., 2., 0.])
        result = incoming(wall, point, f, clock)
        np.testing.assert_array_equal(result[0][wall == -1], [997., 1005., 1001., 1009.])
        for partial in result[1:]:
            np.testing.assert_array_equal(partial[wall == -1], 0.)
        exterior = incoming.trench(wall[1:2], point[1:2], f[1:2], clock[1:2])
        for mixed, alone in zip(result, exterior, strict=True):
            np.testing.assert_array_equal(mixed[1], alone[0])

    def test_seam_counterflow_grazing_and_absent_or_ambiguous_supply(self):
        incoming = trial((0,))
        for y, z in ((-25000., 0.), (-75000., -30000.), (-50000., -60000.), (75000., 30000.)):
            with self.subTest(y=y, z=z), self.assertRaises(Refused):
                incoming(np.array([-1]), np.array([[BASE, y, z]]), np.array([.5]), np.zeros(1))
        with self.assertRaisesRegex(Refused, 'ambiguous'):
            trial((0, 0))
