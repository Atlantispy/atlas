"""Carved basal donor selection on the four fixed X-minus tiles (#138)."""
from fractions import Fraction as Q
import json
from types import SimpleNamespace
import unittest

import numpy as np

from atlas_tectonics._private.integration.coupling.s8_layer import _index_transfers
from atlas_tectonics._private.integration.heat.contact_basal_entry import (
    BasalEntry,
    encode_birth_entry,
    restore_birth_entry,
)
from atlas_tectonics._private.integration.heat.contact_entrant import TrenchEntry
from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_streams import extract
from atlas_tectonics.integration.geometry.volume import _encoded

if __package__:
    from .test_contact_field import BASE, SPEED, TOP, TURN, trench
else:
    from test_contact_field import BASE, SPEED, TOP, TURN, trench


def trial(tiles=(0, 2, 4, 6), *, birth=None, delta=0):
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
        origins[node] = Q(1000+tile+delta)
        heat[face, node, cell] = HEAT_CAPACITY*(tile+1)*(tile-3)
    graph = dict(native_directed_volumes=dict(faces=faces), selected_finite_inventory_volumes=stocks)
    streams = extract(graph, _index_transfers(graph, exchanges), {}, {}, {}, collar, Q(100))
    interior = SimpleNamespace(step=(150000., 100000., 120000.))
    return BasalEntry(interior, streams, origins, heat, TrenchEntry(trench(), SPEED, lambda f: TURN*f),
                      birth=birth)


class BasalEntrants(unittest.TestCase):
    def test_mixed_batch_uses_directed_joules_and_physical_yz(self):
        # Local (s,t)=(.75,.25) in each tile. The projected normal is s-t.
        incoming = trial()
        point = np.array([[BASE, -25000., -90000.], [TOP, 10., 500.],
                          [BASE, 75000., -90000.], [BASE, -25000., 30000.], [BASE, 75000., 30000.]])
        wall = np.array([-1, 1, -1, -1, -1])
        f, clock = np.full(5, .5), np.array([1., 0., 0., 2., 0.])
        result = incoming(wall, point, f, clock)
        np.testing.assert_array_equal(result[wall == -1], [997., 1005., 1001., 1009.])
        exterior = incoming.trench(wall[1:2], point[1:2], f[1:2], clock[1:2])
        np.testing.assert_array_equal(result[1:2], exterior)

        later = trial(birth=incoming, delta=12)
        hits = later(wall[[0, 0]], point[[0, 0]], np.array([1., np.nextafter(1., 2.)]), np.zeros(2))
        np.testing.assert_array_equal(hits, [997., 1009.])

    def test_seam_counterflow_grazing_and_absent_or_ambiguous_supply(self):
        incoming = trial((0,))
        for y, z in ((-25000., 0.), (-75000., -30000.), (-50000., -60000.), (75000., 30000.)):
            with self.subTest(y=y, z=z), self.assertRaises(Refused):
                incoming(np.array([-1]), np.array([[BASE, y, z]]), np.array([.5]), np.zeros(1))
        with self.assertRaisesRegex(Refused, 'ambiguous'):
            trial((0, 0))


    def test_encode_and_restore_birth_entry_bit_exact_parity(self):
        self.assertIsNone(encode_birth_entry(None))
        self.assertIsNone(restore_birth_entry(None, None, None, None))

        incoming = trial()
        # Use signed negative travel and signed linear turn (including nonzero start turn).
        t0, t1 = -0.5*TURN, -1.5*TURN
        incoming.trench = TrenchEntry(trench(), -SPEED, lambda f: t0+f*(t1-t0))
        interior = SimpleNamespace(step=(150000., 100000., 120000.))

        payload = json.loads(json.dumps(encode_birth_entry(incoming)))
        restored = restore_birth_entry(payload, interior, (t0, t1), None)

        self.assertIsNone(restored.birth)
        self.assertEqual(restored.tiles, incoming.tiles)
        self.assertEqual(restored.trench.top, incoming.trench.top)
        self.assertNotIn('profiles', payload['record'])
        self.assertEqual(set(payload['record']), {'T_L', 'T_R', 'age', 'kind', 'ring'})
        for key in ('T_L', 'T_R', 'age', 'kind', 'ring'):
            self.assertEqual(restored.trench.record[key], incoming.trench.record[key])

        point = np.array([
            [BASE, -25000., -90000.],
            [BASE, 75000., 30000.],
            [TOP, 10., 500.],
            [TOP, -20., 600.],
            [BASE+1000., 15., 0.],
            [BASE+2000., -25., 0.],
        ])
        wall = np.array([-1, -1, 1, 1, 3, -3])
        f = np.full(len(wall), .5)
        clock = np.array([1., 0., 0., 2., 0., 1.5])
        np.testing.assert_array_equal(restored(wall, point, f, clock), incoming(wall, point, f, clock))

        # Shared fraction=1.0 endpoint and np.nextafter(1., 2.) handoff into interval 2.
        later_live = trial(birth=incoming, delta=12)
        later_rt = trial(birth=restored, delta=12)
        hand_pt = np.array([
            [BASE, -25000., -90000.],
            [BASE, -25000., -90000.],
            [TOP, 10., 500.],
            [TOP, 10., 500.],
            [BASE+1000., 15., 0.],
            [BASE+1000., 15., 0.],
        ])
        hand_wall = np.array([-1, -1, 1, 1, 3, 3])
        hand_f = np.array([1., np.nextafter(1., 2.)]*3)
        hand_clk = np.array([0., 0., 1., 1., 0., 1.5])
        np.testing.assert_array_equal(
            later_rt(hand_wall, hand_pt, hand_f, hand_clk),
            later_live(hand_wall, hand_pt, hand_f, hand_clk),
        )
