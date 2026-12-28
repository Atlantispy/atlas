"""Tests for collar isolated end-share targets from final streams.m (#138)."""
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest

from atlas_tectonics._private.integration.heat import contact_build
from atlas_tectonics._private.integration.heat.contact_layer import HEAT_CAPACITY, Refused
from atlas_tectonics._private.integration.heat.contact_streams import Streams
from atlas_tectonics._private.integration.heat.contact_targets import collar_targets
from atlas_tectonics.integration.heat.mimetic_heat import _enc


def _layer(t_l=1500, t_r=1600, t_low=1500, t_high=1600):
    return dict(
        kind='trench', age=0,
        T_L=_enc(Q(t_l)), T_R=_enc(Q(t_r)),
        T_low=_enc(Q(t_low)), T_high=_enc(Q(t_high)),
    )


def _collar_graph_and_faces(volumes=None):
    """4-cell collar (2 left: L0, L1; 2 right: R0, R1) with 2 Y=0 tiles and 2 open internal faces."""
    vols = volumes or dict(L0=Q(10), L1=Q(10), R0=Q(10), R1=Q(10))
    graph = dict(cells=[
        dict(cell_id='L0', kind='collar', index=0, end_volume_m3=_enc(vols['L0'])),
        dict(cell_id='L1', kind='collar', index=1, end_volume_m3=_enc(vols['L1'])),
        dict(cell_id='R0', kind='collar', index=4, end_volume_m3=_enc(vols['R0'])),
        dict(cell_id='R1', kind='collar', index=5, end_volume_m3=_enc(vols['R1'])),
        dict(cell_id='ext', kind='exterior', index=0, end_volume_m3=_enc(Q(100))),
    ])
    faces = {
        'tile0': (None, (('L0', 1), ('R0', -1))),
        'tile1': (None, (('R1', 1), ('L1', -1))),  # reversed first owner
        'open_L': (None, (('L0', 1), ('L1', -1))),
        'open_R': (None, (('R0', 1), ('R1', -1))),
        'wall_L': (None, (('L0', 1), ('ext', -1))),
    }
    return graph, faces


class CollarTargetsTests(unittest.TestCase):
    def test_exact_cell_balance_with_reservoir_outlets_and_tiles_settles_with_inside(self):
        layer = _layer(1500, 1600, 1500, 1600)
        graph, faces = _collar_graph_and_faces()
        # Final streams.m includes: reservoir outlet into L0, collar-to-collar across tile0,
        # collar-to-collar across open_R, and wall inflow into R1.
        m = {
            ('base_L0', 'stock:res0', 'L0'): Q(5) * HEAT_CAPACITY,
            ('tile0', 'L0', 'R0'): Q(3) * HEAT_CAPACITY,
            ('open_R', 'R0', 'R1'): Q(2) * HEAT_CAPACITY,
            ('wall_R1', 'ext', 'R1'): Q(-4) * HEAT_CAPACITY,
            ('res_out_R0', 'stock:res1', 'R0'): Q(-6) * HEAT_CAPACITY,
        }
        # tile0 has first owner L0 -> R0 (I = -10*C means +10*C into L0, -10*C into R0)
        # tile1 has first owner R1 -> L1 (I = +8*C means -8*C into R1, +8*C into L1)
        tiles = SimpleNamespace(by_face={
            'tile0': (Q(-10) * HEAT_CAPACITY, Q(0)),
            'tile1': (Q(8) * HEAT_CAPACITY, Q(0)),
        })
        streams = Streams(m=m, charge_j={}, ports={}, basal=('stock:res0', 'stock:res1'))

        targets = collar_targets(layer, graph, faces)
        inner_j, bounds_k = targets(None, tiles, streams)

        self.assertEqual(set(inner_j), {'L0', 'L1', 'R0', 'R1'})
        self.assertEqual(bounds_k, {c: (Q(1500), Q(1600)) for c in ('L0', 'L1', 'R0', 'R1')})
        # Exact cell-by-cell balance: no cell exceeds [1500, 1600], so zero artificial redistribution.
        self.assertEqual(inner_j['L0'], (Q(5) - Q(3) + Q(10)) * HEAT_CAPACITY)
        self.assertEqual(inner_j['L1'], Q(8) * HEAT_CAPACITY)
        self.assertEqual(inner_j['R0'], (Q(3) - Q(2) - Q(6) - Q(10)) * HEAT_CAPACITY)
        self.assertEqual(inner_j['R1'], (Q(2) - Q(4) - Q(8)) * HEAT_CAPACITY)

        # Must settle cleanly in contact_build._inside with zero residual and exact conservation.
        walls = dict(inner_j=inner_j, I={k: v[0] for k, v in tiles.by_face.items()}, m=m)
        middle, moves = contact_build._inside({}, None, faces, walls)
        self.assertEqual(moves.get('open_L', Q(0)), Q(0))
        self.assertEqual(moves.get('open_R', Q(0)), Q(0))
        self.assertEqual(middle['L0'], Q(2) * HEAT_CAPACITY)

    def test_clamps_overflow_and_zero_volume_cell_onto_open_neighbour_with_exact_conservation(self):
        layer = _layer(1500, 1600, 1500, 1600)
        # L0 has volume 1 (max +100*C), L1 has volume 10 (max +1000*C).
        # R0 has volume 0 (must end with 0 J!), R1 has volume 10 (min -1000*C).
        graph, faces = _collar_graph_and_faces(dict(L0=Q(1), L1=Q(10), R0=Q(0), R1=Q(10)))
        m = {
            ('res_L0', 'stock:res0', 'L0'): Q(250) * HEAT_CAPACITY,  # overflows L0 by +150*C
            ('res_R0', 'stock:res1', 'R0'): Q(-40) * HEAT_CAPACITY,  # zero-volume R0 must push to R1
        }
        tiles = SimpleNamespace(by_face={
            'tile0': (Q(0), Q(0)),
            'tile1': (Q(0), Q(0)),
        })
        streams = Streams(m=m, charge_j={}, ports={}, basal=('stock:res0', 'stock:res1'))
        # Mixed origin births (e.g. L1 has birth 1520 K instead of 1500 K).
        births = dict(L0=Q(1500), L1=Q(1520), R0=Q(1600), R1=Q(1590))

        targets = collar_targets(layer, graph, faces, births=births)
        inner_j, bounds_k = targets(None, tiles, streams)

        # L0 clamped at +100*C, overflow +150*C shifted to L1 -> L1 at 1520 + 150/10 = 1535 K in [1500, 1600].
        self.assertEqual(inner_j['L0'], Q(100) * HEAT_CAPACITY)
        self.assertEqual(inner_j['L1'], Q(150) * HEAT_CAPACITY)
        # R0 has zero volume -> 0 J, its -40*C shifted to R1 -> R1 at 1590 - 40/10 = 1586 K in [1500, 1600].
        self.assertEqual(inner_j['R0'], Q(0))
        self.assertEqual(inner_j['R1'], Q(-40) * HEAT_CAPACITY)

        # Verify Range Check 2 invariant on every positive-volume cell.
        vols = dict(L0=Q(1), L1=Q(10), R0=Q(0), R1=Q(10))
        for cell, vol in vols.items():
            if vol:
                t_eff = births[cell] + inner_j[cell] / (HEAT_CAPACITY * vol)
                lo, hi = bounds_k[cell]
                self.assertTrue(lo <= t_eff <= hi, (cell, lo, t_eff, hi))

        # Verify contact_build._inside settles the open faces with exact conservation.
        walls = dict(inner_j=inner_j, I={k: v[0] for k, v in tiles.by_face.items()}, m=m)
        _, moves = contact_build._inside({}, None, faces, walls)
        self.assertEqual(moves['open_L'], Q(150) * HEAT_CAPACITY)
        self.assertEqual(moves['open_R'], Q(-40) * HEAT_CAPACITY)

    def test_start_shares_and_renaming_are_preserved(self):
        layer = _layer(1500, 1600, 1500, 1600)
        graph, faces = _collar_graph_and_faces()
        tiles = SimpleNamespace(by_face={'tile0': (Q(0), Q(0)), 'tile1': (Q(0), Q(0))})
        streams = Streams(m={}, charge_j={}, ports={}, basal=())
        start = {'OLD_L0': _enc(Q(20) * HEAT_CAPACITY)}
        names = {'OLD_L0': 'L0'}

        targets = collar_targets(layer, graph, faces, start=start, names=names)
        inner_j, _ = targets(None, tiles, streams)
        self.assertEqual(inner_j['L0'], Q(20) * HEAT_CAPACITY)
        self.assertEqual(inner_j['L1'], Q(0))

        walls = dict(inner_j=inner_j, I={k: v[0] for k, v in tiles.by_face.items()}, m={})
        _, moves = contact_build._inside(start, names, faces, walls)
        self.assertEqual(moves.get('open_L', Q(0)), Q(0))

    def test_refuses_component_overflow_missing_birth_and_missing_tile(self):
        graph, faces = _collar_graph_and_faces(dict(L0=Q(1), L1=Q(1), R0=Q(1), R1=Q(1)))
        tiles = SimpleNamespace(by_face={'tile0': (Q(0), Q(0)), 'tile1': (Q(0), Q(0))})

        # 1. Total heat in left component exceeds 2 * 100 * C -> Refused.
        m_over = {('res', 'stock:res0', 'L0'): Q(201) * HEAT_CAPACITY}
        with self.assertRaises(Refused):
            collar_targets(_layer(), graph, faces)(None, tiles, Streams(m_over, {}, {}, ()))

        # 2. Missing positive-volume cell in explicit births -> Refused.
        with self.assertRaises(Refused):
            collar_targets(_layer(), graph, faces, births={'L0': Q(1500)})(None, tiles, Streams({}, {}, {}, ()))

        # 3. Tile face missing from end mesh -> Refused.
        bad_tiles = SimpleNamespace(by_face={'missing_tile': (Q(1), Q(0))})
        with self.assertRaises(Refused):
            collar_targets(_layer(), graph, faces)(None, bad_tiles, Streams({}, {}, {}, ()))

    def test_birth_sheet_distributes_isolated_layer_and_scales_difference_by_volume(self):
        import numpy as np
        from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, Interior
        from atlas_tectonics._private.integration.heat.contact_layer import DURATION
        from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
        from tests.integration.test_contact_interior import source

        # Non-uniform X-dependent Y-drift: outer X (x > mid) pulls warm right-plate rock further into left plate (y < 0)
        # than inner X (x < mid), so at f = 1.0 outer left cell L1 holds strictly more isolated layer heat than L0.
        stage = source()
        x_nodes = np.linspace(-1.0, 1.0, 5)[None, None, :]  # stage node order is (y, z, x)
        nodes = np.zeros((5, 5, 5, 3))
        nodes[..., 0] = (-3000.0 * (x_nodes + 1.0) / 2.0) / float(DURATION)  # local 0 = physical Y
        stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot({}, dict(velocity_m_s=nodes.reshape(-1, 3)))
        # Add large volumetric source power to confirm ordinary path.heating is excluded from isolated layer shares.
        stage.source_stage.source_audit = RegionalMechanicalSnapshot(
            {}, dict(total_heat_source_w_m3=np.full((2, 2, 2), 1e-4)),
        )
        layer = _layer(1500, 1600, 1500, 1600)
        sheet = BirthSheet(Interior(stage), layer, None)

        graph, faces = _collar_graph_and_faces(dict(L0=Q(10**14), L1=Q(10**14), R0=Q(10**14), R1=Q(10**14)))
        # Give L0 and L1 identical tile conduction (~3 K cell-average scale) and zero carried m -> base[L0] == base[L1].
        # With BirthSheet, L1 must receive strictly more end share than L0, creating nonzero open_L flow.
        flux = Q(10**21)
        tiles = SimpleNamespace(by_face={
            'tile0': (-flux, Q(0)),
            'tile1': (flux, Q(0)),
        })
        streams = Streams(m={}, charge_j={}, ports={}, basal=())

        targets = collar_targets(layer, graph, faces)
        inner_j, _ = targets(sheet, tiles, streams)

        self.assertGreater(inner_j['L0'], Q(0))
        self.assertGreater(inner_j['L1'], inner_j['L0'])
        self.assertEqual(inner_j['L0'] + inner_j['L1'], 2 * flux)
        self.assertEqual(inner_j['R0'] + inner_j['R1'], -2 * flux)

        walls = dict(inner_j=inner_j, I={k: v[0] for k, v in tiles.by_face.items()}, m={})
        _, moves = contact_build._inside({}, None, faces, walls)
        # Positive move out of first owner L0 into L1 shifts surplus from L0 to warmer L1.
        self.assertGreater(moves['open_L'], Q(0))
        self.assertEqual(moves['open_L'], flux - inner_j['L0'])

    def test_mixed_origin_births_do_not_double_count_and_unequal_volumes_weight_difference(self):
        import numpy as np
        from atlas_tectonics._private.integration.heat.contact_interior import BirthSheet, Interior
        from atlas_tectonics._private.integration.heat.contact_layer import DURATION
        from atlas_tectonics.regional.execution import RegionalMechanicalSnapshot
        from tests.integration.test_contact_interior import source

        # Uniform zero-velocity sheet: L0 and L1 have identical isolated absolute mean temperature T_iso (above 1500 K).
        # Give L0 transported birth 1502 K and L1 transported birth 1500 K with equal volumes V:
        # true anomalies (T_iso - 1502)*C*V and (T_iso - 1500)*C*V differ by EXACTLY -2*C*V (zero double-counting).
        stage = source()
        nodes = np.zeros((5, 5, 5, 3))
        stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot({}, dict(velocity_m_s=nodes.reshape(-1, 3)))
        layer = _layer(1500, 1600, 1500, 1600)
        sheet = BirthSheet(Interior(stage), layer, None)

        vol = Q(10**14)
        graph, faces = _collar_graph_and_faces(dict(L0=vol, L1=vol, R0=vol, R1=vol))
        births = dict(L0=Q(1502), L1=Q(1500), R0=Q(1597), R1=Q(1600))
        flux = Q(10**21)
        tiles = SimpleNamespace(by_face={'tile0': (-flux, Q(0)), 'tile1': (flux, Q(0))})
        streams = Streams(m={}, charge_j={}, ports={}, basal=())

        inner_j, _ = collar_targets(layer, graph, faces, births=births)(sheet, tiles, streams)
        # Reconstructed absolute temperatures must be equal across symmetric L0/L1 and across symmetric R0/R1.
        t_l0 = births['L0'] + inner_j['L0'] / (HEAT_CAPACITY * vol)
        t_l1 = births['L1'] + inner_j['L1'] / (HEAT_CAPACITY * vol)
        t_r0 = births['R0'] + inner_j['R0'] / (HEAT_CAPACITY * vol)
        t_r1 = births['R1'] + inner_j['R1'] / (HEAT_CAPACITY * vol)
        self.assertEqual(t_l0, t_l1)
        self.assertEqual(t_r0, t_r1)
        self.assertEqual(inner_j['L1'] - inner_j['L0'], Q(2) * HEAT_CAPACITY * vol)
        self.assertEqual(inner_j['R0'] - inner_j['R1'], Q(3) * HEAT_CAPACITY * vol)

        # Unequal volumes (L1 = 3 * L0): spreading a net component difference by volume keeps T_L0 == T_L1
        # (equal-weight spreading would shift L0 three times more in K than L1).
        graph_u, faces_u = _collar_graph_and_faces(dict(L0=vol, L1=3 * vol, R0=vol, R1=3 * vol))
        inner_u, _ = collar_targets(layer, graph_u, faces_u)(sheet, tiles, streams)
        self.assertEqual(inner_u['L1'], 3 * inner_u['L0'])

        # Entrant incoming callback: rock entering X+ at 1540 K warms L1 (outer X) above L0 (inner X).
        nodes_in = np.zeros((5, 5, 5, 3))
        nodes_in[..., 2] = -200000.0 / float(DURATION)  # local 2 = physical X inward from X+
        stage.source_stage.initial_mechanics = RegionalMechanicalSnapshot({}, dict(velocity_m_s=nodes_in.reshape(-1, 3)))

        def incoming(wall, point, frac, clock):
            return np.full(len(wall), 1540.0)

        sheet_in = BirthSheet(Interior(stage), layer, None, incoming=incoming)
        inner_in, _ = collar_targets(layer, graph, faces)(sheet_in, tiles, streams)
        self.assertGreater(inner_in['L1'], inner_in['L0'])


if __name__ == '__main__':
    unittest.main()
