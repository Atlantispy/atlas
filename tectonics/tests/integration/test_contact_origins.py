"""#138 S8: exact origin-weighted birth_temperature_k tracking for all moving groups."""
from fractions import Fraction as Q
import unittest

from atlas_tectonics._private.integration.coupling.s8_layer import _STOCK_PREFIX, _index_transfers
from atlas_tectonics._private.integration.heat import contact_origins
from atlas_tectonics._private.integration.heat.contact_layer import Refused
from atlas_tectonics.integration.heat.mimetic_heat import _enc, _q


def _index(rocks, kinds=None, stock_starts=None):
    """Minimal contact_build transfer_index tuple: kinds (1), stock_starts (2), and rocks (4)."""
    return None, dict(kinds or {}), dict(stock_starts or {}), None, dict(rocks), None


def _cell(cid, start_v, end_v, kind='exterior'):
    return dict(cell_id=cid, kind=kind, start_volume_m3=_enc(Q(start_v)), end_volume_m3=_enc(Q(end_v)))


def _stock(sid, kind, start_v=None, end_v=None):
    row = dict(stock_id=sid, stock_kind=kind)
    if start_v is not None:
        row['start_volume_m3'] = _enc(Q(start_v))
    if end_v is not None:
        row['end_volume_m3'] = _enc(Q(end_v))
    return row


class ContactOrigins(unittest.TestCase):
    def test_unmixed_plates_with_renamed_start_cells_and_plate_birth_map(self):
        groups = {
            'g0': dict(layers={
                'trench': dict(plates=['L', 'R'], layer=dict(T_L=_enc(Q(1000)), T_R=_enc(Q(1100)))),
                'ridge': dict(plates=['L', 'B'], layer=dict(T_L=_enc(Q(1000)), T_R=_enc(Q(1050)))),
            }),
        }
        pb = contact_origins.plate_birth_map(groups)
        self.assertEqual(pb, {'L': Q(1000), 'R': Q(1100), 'B': Q(1050)})

        graph = dict(cells=[_cell('L0', 10, 8), _cell('L1', 10, 12), _cell('R0', 10, 10)])
        rocks = {('f0', 'L0', 'L1'): Q(2)}
        home = {'L0': 'L', 'L1': 'L', 'R0': 'R'}
        names = {'old_L0': 'L0', 'old_L1': 'L1', 'old_R0': 'R0'}
        prior = {'old_L0': _enc(Q(1000)), 'old_L1': _enc(Q(1000)), 'old_R0': _enc(Q(1100))}

        res = contact_origins.step_origins(
            graph, _index(rocks), home, names, plate_births=pb, prior_origins=prior,
        )
        self.assertEqual(res.birth_temperature_k, {'L0': Q(1000), 'L1': Q(1000), 'R0': Q(1100)})
        self.assertEqual({k: _q(v) for k, v in res.retained_origins.items()},
                         {'L0': Q(1000), 'L1': Q(1000), 'R0': Q(1100)})

    def test_cross_plate_collar_mixing_over_two_chained_intervals(self):
        # Interval 1: L (1000 K, V=10 -> 7, sends 3 to collar) and R (1100 K, V=10 -> 9, sends 1 to collar);
        # collar starts with V=2 at 1000 K -> V_end = 6, exact mean = (2*1000 + 3*1000 + 1*1100)/6 = 6100/6 = 3050/3 K.
        pb = {'L': Q(1000), 'R': Q(1100)}
        g1 = dict(cells=[_cell('L0', 10, 7), _cell('R0', 10, 9), _cell('C0', 2, 6, kind='collar')])
        r1 = {('fL', 'L0', 'C0'): Q(3), ('fR', 'R0', 'C0'): Q(1)}
        home = {'L0': 'L', 'R0': 'R'}

        step1 = contact_origins.step_origins(
            g1, _index(r1), home, None, plate_births=pb, initial_births={'C0': Q(1000)},
        )
        self.assertEqual(step1.birth_temperature_k['C0'], Q(3050, 3))
        self.assertGreater(step1.rounding_k, Q(0))
        self.assertLessEqual(step1.rounding_k, Q(1, 2**61))
        c0_ret = _q(step1.retained_origins['C0'])
        self.assertEqual(abs(c0_ret - Q(3050, 3)), step1.rounding_k)
        self.assertEqual(c0_ret.denominator & (c0_ret.denominator - 1), 0)
        self.assertLessEqual(c0_ret.denominator, 1 << 60)
        first = step1.history(Q(0))
        self.assertEqual(_q(first['origin_rounding_k']), 0)
        self.assertEqual(_q(first['next_origin_rounding_k']), Q(1, 2**61))

        # Interval 2: collar sends 2 m3 into R0 (starts 9 at 1100 K -> ends 11) via TWO parallel faces (1+1 m3).
        g2 = dict(cells=[_cell('L0', 7, 7), _cell('R0', 9, 11), _cell('C0', 6, 4, kind='collar')])
        r2 = {('fC1', 'C0', 'R0'): Q(1), ('fC2', 'C0', 'R0'): Q(1)}
        step2 = contact_origins.step_origins(
            g2, _index(r2), home, None, plate_births=pb, prior_origins=first['retained_origins'],
        )
        second = step2.history(_q(first['next_origin_rounding_k']))
        self.assertEqual(_q(second['origin_rounding_k']), Q(1, 2**61))
        self.assertEqual(_q(second['next_origin_rounding_k']), Q(1, 2**60))
        expected_r0 = (9 * Q(1100) + 2 * c0_ret) / 11
        self.assertEqual(step2.birth_temperature_k['R0'], expected_r0)
        self.assertEqual(step2.birth_temperature_k['C0'], c0_ret)
        self.assertLessEqual(step2.rounding_k, Q(1, 2**61))

    def test_ridge_source_takes_receiving_plate_baseline_never_t_new(self):
        # Ridge source supplies 4 m3 to L0 (plate L, 1000 K) and 3 m3 to R0 (plate R, 1100 K).
        # R0 also receives 1 m3 from collar C0 (at 1050 K): R0 mean = (10*1100 + 3*1100 + 1*1050)/14.
        pb = {'L': Q(1000), 'R': Q(1100)}
        src = _STOCK_PREFIX + 'ridge'
        graph = dict(
            cells=[_cell('L0', 10, 14), _cell('R0', 10, 14), _cell('C0', 5, 4, kind='collar')],
            selected_finite_inventory_volumes=[_stock('ridge', 'source', 100, 93)],
        )
        rocks = {('fsL', src, 'L0'): Q(4), ('fsR', src, 'R0'): Q(3), ('fcR', 'C0', 'R0'): Q(1)}
        kinds = {'ridge': 'source'}
        home = {'L0': 'L', 'R0': 'R'}

        res = contact_origins.step_origins(
            graph, _index(rocks, kinds), home, None, plate_births=pb, initial_births={'C0': Q(1050)},
        )
        self.assertEqual(res.birth_temperature_k['L0'], Q(1000))
        self.assertEqual(res.birth_temperature_k['R0'], (13 * Q(1100) + Q(1050)) / 14)
        self.assertNotIn(src, res.birth_temperature_k)
        self.assertNotIn(src, res.retained_origins)

    def test_basal_reservoir_partial_mixing_and_complete_draining_and_sink(self):
        # Reservoir starts V=5 at 1200 K, receives I=5 from L0 (1000 K) -> mixed c = 1100 K,
        # supplies O=4 to C0 (starts 6 at 1000 K -> ends 10) and retains V'=6 at 1100 K.
        # L0 also exports 2 m3 to trench sink (absorbed, never in birth_temperature_k/retained_origins).
        pb = {'L': Q(1000), 'R': Q(1100)}
        res_node = _STOCK_PREFIX + 'base0'
        sink_node = _STOCK_PREFIX + 'slab'
        graph = dict(
            cells=[_cell('L0', 10, 3), _cell('C0', 6, 10, kind='collar')],
            selected_finite_inventory_volumes=[
                _stock('base0', 'reservoir', 5, 6),
                _stock('slab', 'sink', 0, 2),
            ],
        )
        exchanges = [
            dict(face_id=f, stock_id=s, physical_cell_id=c, direction=d, volume_m3=_enc(Q(v)))
            for f, s, c, d, v in (('f1', 'base0', 'L0', 'export', 5), ('f2', 'base0', 'C0', 'supply', 4),
                                  ('f3', 'slab', 'L0', 'export', 2))
        ]
        res = contact_origins.step_origins(
            graph, _index_transfers(graph, exchanges), {'L0': 'L'}, None,
            plate_births=pb, initial_births={'C0': Q(1000), res_node: Q(1200)},
        )
        self.assertEqual(_q(res.retained_origins[res_node]), Q(1100))
        self.assertEqual(res.stock_outlet_k, {res_node: Q(1100)})
        self.assertEqual(res.birth_temperature_k['C0'], (6 * Q(1000) + 4 * Q(1100)) / 10)
        self.assertNotIn(sink_node, res.birth_temperature_k)
        self.assertNotIn(sink_node, res.retained_origins)
        self.assertNotIn(res_node, res.birth_temperature_k)

        # Now drain both a reservoir (V_start=4 from index[2], I=2 from L0 at 1000 K, O=6 -> V_end=0)
        # and a draining cell D0 (V_start=2 at 1050 K, I=0, O=2 -> V_end=0) into C0, while keeping
        # a disconnected idle reservoir in retained_origins unchanged!
        idle_node = _STOCK_PREFIX + 'base_idle'
        g_drain = dict(
            cells=[_cell('L0', 5, 3), _cell('D0', 2, 0, kind='collar'), _cell('C0', 2, 10, kind='collar')],
            selected_finite_inventory_volumes=[
                _stock('base0', 'reservoir', 4, 0),
                _stock('base_idle', 'reservoir', 9, 9),
            ],
        )
        r_drain = {('a', 'L0', res_node): Q(2), ('b', res_node, 'C0'): Q(6), ('c', 'D0', 'C0'): Q(2)}
        res_d = contact_origins.step_origins(
            g_drain,
            _index(r_drain, {'base0': 'reservoir', 'base_idle': 'reservoir'}, {res_node: Q(4), idle_node: Q(9)}),
            {'L0': 'L'}, {'L0': 'L0', 'D0': 'D0', 'C0': 'C0'},
            plate_births=pb,
            prior_origins={
                'L0': _enc(Q(1000)), res_node: _enc(Q(1100)), idle_node: _enc(Q(1250)),
                'D0': _enc(Q(1050)), 'C0': _enc(Q(1000)),
            },
        )
        # Reservoir sends mixed (4*1100 + 2*1000)/6 = 6400/6 = 3200/3 K over 6 m3 (= 6400 K m3).
        # D0 sends 1050 K over 2 m3 (= 2100 K m3). C0 starts 2*1000 = 2000 K m3 -> total 10500 / 10 = 1050 K!
        self.assertEqual(res_d.birth_temperature_k['C0'], Q(1050))
        self.assertEqual(res_d.stock_outlet_k, {res_node: Q(3200, 3)})
        self.assertNotIn('D0', res_d.birth_temperature_k)
        self.assertNotIn('D0', res_d.retained_origins)
        self.assertNotIn(res_node, res_d.retained_origins)
        self.assertEqual(_q(res_d.retained_origins[idle_node]), Q(1250))

    def test_bidirectional_cycle_uniform_and_non_uniform_exact_implicit_upwind(self):
        # Non-uniform 2-cycle: A (V_start=10 at 1000 K, V_end=10) <-> B (V_start=10 at 1100 K, V_end=10)
        # with 2 m3 each way: D_A = D_B = 12; 12 c_A - 2 c_B = 10000, -2 c_A + 12 c_B = 11000.
        # Exact solution: c_A = 1000 + 100/7 = 7100/7 K, c_B = 1100 - 100/7 = 7600/7 K.
        graph = dict(cells=[_cell('A', 10, 10, kind='collar'), _cell('B', 10, 10, kind='collar')])
        rocks = {('f', 'A', 'B'): Q(2), ('f', 'B', 'A'): Q(2)}
        res = contact_origins.step_origins(
            graph, _index(rocks), {}, None,
            plate_births={}, initial_births={'A': Q(1000), 'B': Q(1100)},
        )
        self.assertEqual(res.birth_temperature_k['A'], Q(7100, 7))
        self.assertEqual(res.birth_temperature_k['B'], Q(7600, 7))

        # Uniform 2-cycle: exact free-stream preservation (rounding_k == 0).
        res_u = contact_origins.step_origins(
            graph, _index(rocks), {}, None,
            plate_births={}, initial_births={'A': Q(1000), 'B': Q(1000)},
        )
        self.assertEqual(res_u.birth_temperature_k, {'A': Q(1000), 'B': Q(1000)})
        self.assertEqual(res_u.rounding_k, Q(0))

        # Non-uniform 2-cycle fed from outside (ext -> A <-> B):
        # ext (1200 K) sends 4 to A (V_start=6 at 1000 K, V_end=10); B (V_start=10 at 1100 K, V_end=10);
        # A <-> B trades 2 each way -> 12 c_A - 2 c_B = 6*1000 + 4*1200 = 10800, -2 c_A + 12 c_B = 11000.
        # Exact: c_A = (12*10800 + 2*11000)/140 = 151600/140 = 7580/7, c_B = (12*11000 + 2*10800)/140 = 7680/7.
        g_fed = dict(cells=[
            _cell('E', 10, 6, kind='collar'),
            _cell('A', 6, 10, kind='collar'),
            _cell('B', 10, 10, kind='collar'),
        ])
        r_fed = {('fe', 'E', 'A'): Q(4), ('f1', 'A', 'B'): Q(2), ('f2', 'B', 'A'): Q(2)}
        res_fed = contact_origins.step_origins(
            g_fed, _index(r_fed), {}, None,
            plate_births={}, initial_births={'E': Q(1200), 'A': Q(1000), 'B': Q(1100)},
        )
        self.assertEqual(res_fed.birth_temperature_k['A'], Q(7580, 7))
        self.assertEqual(res_fed.birth_temperature_k['B'], Q(7680, 7))

    def test_refuses_unsupported_and_invalid_cases(self):
        pb = {'L': Q(1000), 'R': Q(1100)}
        # 1. Missing baseline on positive-start-volume collar cell.
        with self.assertRaisesRegex(Refused, 'origin baseline'):
            contact_origins.step_origins(
                dict(cells=[_cell('C0', 5, 5, kind='collar')]), _index({}), {}, None, plate_births=pb,
            )
        # 2. Ridge source feeding a non-plate collar cell.
        src = _STOCK_PREFIX + 'ridge'
        with self.assertRaisesRegex(Refused, 'receiving plate baseline'):
            contact_origins.step_origins(
                dict(cells=[_cell('C0', 5, 8, kind='collar')],
                     selected_finite_inventory_volumes=[_stock('ridge', 'source', 10, 7)]),
                _index({('f', src, 'C0'): Q(3)}, {'ridge': 'source'}), {}, None,
                plate_births=pb, initial_births={'C0': Q(1000)},
            )
        # 3. Inflow to source or outflow from sink.
        with self.assertRaisesRegex(Refused, 'source stock'):
            contact_origins.step_origins(
                dict(cells=[_cell('L0', 5, 4)],
                     selected_finite_inventory_volumes=[_stock('ridge', 'source', 10, 11)]),
                _index({('f', 'L0', src): Q(1)}, {'ridge': 'source'}), {'L0': 'L'}, None, plate_births=pb,
            )
        sink = _STOCK_PREFIX + 'slab'
        with self.assertRaisesRegex(Refused, 'sink stock'):
            contact_origins.step_origins(
                dict(cells=[_cell('L0', 5, 6)],
                     selected_finite_inventory_volumes=[_stock('slab', 'sink', 5, 4)]),
                _index({('f', sink, 'L0'): Q(1)}, {'slab': 'sink'}), {'L0': 'L'}, None, plate_births=pb,
            )
        # 4. After birth (prior_origins supplied), an absent cell is NEVER reseeded from plate_births.
        with self.assertRaisesRegex(Refused, 'missing prior origin baseline'):
            contact_origins.step_origins(
                dict(cells=[_cell('L0', 10, 10)]), _index({}), {'L0': 'L'}, None,
                plate_births=pb, prior_origins={},
            )
        # 5. Closed non-draining empty cycle (V_start=V_end=0, circular rock only).
        with self.assertRaisesRegex(Refused, 'non-draining'):
            contact_origins.step_origins(
                dict(cells=[_cell('A', 0, 0, kind='collar'), _cell('B', 0, 0, kind='collar')]),
                _index({('f1', 'A', 'B'): Q(2), ('f2', 'B', 'A'): Q(2)}), {}, None, plate_births=pb,
            )
        # 6. Conflicting plate_birth_map temperatures.
        with self.assertRaisesRegex(Refused, 'conflicting birth'):
            contact_origins.plate_birth_map({
                'g0': dict(layers={
                    'c0': dict(plates=['L', 'R'], layer=dict(T_L=_enc(Q(1000)), T_R=_enc(Q(1100)))),
                    'c1': dict(plates=['L', 'B'], layer=dict(T_L=_enc(Q(1050)), T_R=_enc(Q(1150)))),
                }),
            })


if __name__ == '__main__':
    unittest.main()
