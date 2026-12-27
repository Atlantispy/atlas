"""OPT-LOW Part B: exact parity, edge-case, cancellation, and route-spy tests for _flux_grouped.

Single-core, <200 MB RAM checks; leaves test_heat_wave3_priority1.py disjoint from Part A.
"""
from concurrent.futures import CancelledError
import contextlib
from fractions import Fraction as Q
import unittest
from unittest import mock

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._private.integration.heat import low_geometry_kernel as LGK
from atlas_tectonics._private.integration.heat import low_solver_kernel as LOW

G = selected.library()


def _mixed_prepared_case():
    k0, k1, k2 = G.mpq(3, 5), G.mpq(11, 7), G.mpq(13, 19)

    def g_int(a2, d0, ka, d1, kb):
        return G.mpq(a2)/(G.mpq(d0)/ka+G.mpq(d1)/kb)

    rows = [
        # Pair (0, 1): 3 faces with mixed owner orientation and differing subface distances.
        {'face_id': 'i01a', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': g_int(7, 2, k0, 3, k1)},
        {'face_id': 'i10b', 'owners': [(1, 1), (0, -1)], 'kind': 'interior', 'conductance': g_int(5, 5, k1, 7, k0)},
        {'face_id': 'i01c', 'owners': [(0, -1), (1, 1)], 'kind': 'interior', 'conductance': g_int(11, 3, k0, 11, k1)},
        # Pair (1, 2): 2 faces, reversed order.
        {'face_id': 'i21a', 'owners': [(2, 1), (1, -1)], 'kind': 'interior', 'conductance': g_int(13, 4, k2, 9, k1)},
        {'face_id': 'i12b', 'owners': [(1, 1), (2, -1)], 'kind': 'interior', 'conductance': g_int(3, 7, k1, 5, k2)},
        # Pair (2, 3): single face.
        {'face_id': 'i23', 'owners': [(2, 1), (3, -1)], 'kind': 'interior', 'conductance': g_int(17, 6, k2, 13, k0)},
        # Self-face and zero-conductance interior face.
        {'face_id': 'self0', 'owners': [(0, 1), (0, -1)], 'kind': 'interior', 'conductance': G.mpq(9, 4)},
        {'face_id': 'zero03', 'owners': [(0, 1), (3, -1)], 'kind': 'interior', 'conductance': G.mpq(0)},
        # Equal-temperature pair (4, 5): 3 faces so skipping diff==0 avoids lcm.
        {'face_id': 'eq45a', 'owners': [(4, 1), (5, -1)], 'kind': 'interior', 'conductance': G.mpq(2, 3)},
        {'face_id': 'eq54b', 'owners': [(5, 1), (4, -1)], 'kind': 'interior', 'conductance': G.mpq(4, 5)},
        {'face_id': 'eq45c', 'owners': [(4, 1), (5, -1)], 'kind': 'interior', 'conductance': G.mpq(6, 7)},
        # Cell 0 walls: 3 at 0.0 (incl. -0.0), 2 at -12.5, 1 at 300.25, 1 at T_0, 1 with g==0.
        {'face_id': 'w0_a', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(5, 6)},
        {'face_id': 'w0_b', 'owners': [(0, -1)], 'kind': 'temperature', 'conductance': G.mpq(7, 10)},
        {'face_id': 'w0_c', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(11, 15)},
        {'face_id': 'wn_a', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(3, 14)},
        {'face_id': 'wn_b', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(5, 21)},
        {'face_id': 'wh_a', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(13, 8)},
        {'face_id': 'weq', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(19, 12)},
        {'face_id': 'wzero', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(0)},
        # Power faces on cell 0 (mixed) and cell 7 (only zero power); cell 6 is isolated.
        {'face_id': 'p_pos', 'owners': [(0, 1)], 'kind': 'power', 'conductance': G.mpq(0)},
        {'face_id': 'p_neg', 'owners': [(0, -1)], 'kind': 'power', 'conductance': G.mpq(0)},
        {'face_id': 'p_zero0', 'owners': [(0, 1)], 'kind': 'power', 'conductance': G.mpq(0)},
        {'face_id': 'p_zero7', 'owners': [(7, 1)], 'kind': 'power', 'conductance': G.mpq(0)},
    ]
    boundary = {
        'w0_a': ('temperature', 0.0),
        'w0_b': ('temperature', -0.0),
        'w0_c': ('temperature', 0.0),
        'wn_a': ('temperature', -12.5),
        'wn_b': ('temperature', -12.5),
        'wh_a': ('temperature', 300.25),
        'weq': ('temperature', 250.5),
        'wzero': ('temperature', 500.0),
        'p_pos': ('power', 3.25),
        'p_neg': ('power', -1.5),
        'p_zero0': ('power', 0.0),
        'p_zero7': ('power', 0.0),
    }
    temperature = [Q(250.5), Q(275, 1)+Q(1, 3), Q(190, 1)-Q(2, 7), Q(310, 1)+Q(5, 11),
                   Q(400), Q(400), Q(123, 4), Q(55, 2)]
    return {'rows': rows, 'boundary': boundary, 'cells': 8}, temperature


@unittest.skipIf(G is None, 'gmpy2 exact backend required')
class LowFluxGroupedTests(unittest.TestCase):
    def test_grouped_flux_matches_reference_and_residual_contract(self):
        prepared, temperature = _mixed_prepared_case()
        energy = [Q(1000+i*17, 3) for i in range(prepared['cells'])]
        load = [Q(990+i*19, 5) for i in range(prepared['cells'])]
        for delta in (Q(0), Q(3, 8), Q(1, 3300), G.mpq(1, 7)):
            with self.subTest(delta=delta):
                exact = []
                raw_with, faces_with = LGK.ledger(prepared, temperature, delta, exact=exact)
                raw_none, faces_none = LGK.ledger(prepared, temperature, delta, exact=None)
                self.assertEqual(raw_none, raw_with)
                self.assertEqual(faces_none, faces_with)
                want = LOW._flux(faces_with, exact, prepared['cells'], None)
                got = LOW._flux_grouped(prepared, temperature, delta, None)
                got_polled = LOW._flux_grouped(prepared, temperature, delta, lambda: False)
                self.assertEqual(got, want)
                self.assertEqual(got_polled, want)
                self.assertTrue(all(type(v) is G.mpq for v in got))
                res_got = LOW._residual(energy, load, got)
                res_want = LOW._residual(energy, load, want)
                self.assertEqual(res_got, res_want)
                self.assertTrue(all(type(r) is Q and type(r.numerator) is int and type(r.denominator) is int
                                    for r in res_got))
        # Equal-temperature cell pair must not reach _sum_conductances.
        equal_pair = {
            'cells': 2,
            'boundary': {},
            'rows': [
                {'face_id': 'e0', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': G.mpq(2, 3)},
                {'face_id': 'e1', 'owners': [(1, 1), (0, -1)], 'kind': 'interior', 'conductance': G.mpq(5, 7)},
                {'face_id': 'e2', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': G.mpq(11, 13)},
            ],
        }
        with mock.patch.object(LOW, '_sum_conductances', wraps=LOW._sum_conductances) as sum_spy:
            self.assertEqual(LOW._flux_grouped(equal_pair, [Q(5), Q(5)], Q(1, 3), None), [G.mpq(0), G.mpq(0)])
            self.assertEqual(sum_spy.call_count, 0)
        # Coprime and shared-denominator conductances (>= 4 faces per pair).
        for tag, denoms in (('coprime', (3, 5, 7, 11)), ('shared', (2*17, 3*17, 5*17, 7*17))):
            with self.subTest(denoms=tag):
                case = {
                    'cells': 2,
                    'boundary': {},
                    'rows': [
                        {'face_id': f'{tag}{k}', 'owners': [(0, 1), (1, -1)] if k % 2 == 0 else [(1, 1), (0, -1)],
                         'kind': 'interior', 'conductance': G.mpq(k+2, d)}
                        for k, d in enumerate(denoms)
                    ],
                }
                temps = [Q(17, 3), Q(5, 11)]
                exact = []
                _, faces = LGK.ledger(case, temps, Q(1, 3300), exact=exact)
                want = LOW._flux(faces, exact, 2, None)
                got = LOW._flux_grouped(case, temps, Q(1, 3300), None)
                self.assertEqual(got, want)
                self.assertTrue(all(type(v) is G.mpq for v in got))
        # cancel=None forwards check=None to A.tree_sum so _fold_seq stays eligible.
        with mock.patch.object(LOW.A, 'tree_sum', wraps=LOW.A.tree_sum) as ts_spy:
            LOW._flux_grouped(prepared, temperature, Q(1, 3300), None)
            self.assertGreater(ts_spy.call_count, 0)
            self.assertTrue(all(call.args[3] is None for call in ts_spy.call_args_list))

    def test_grouped_flux_cancellation_and_polling_coverage(self):
        prepared, temperature = _mixed_prepared_case()
        # Skipped faces (self-face, zero conductance, zero power) and skipped diff==0 groups still poll.
        skip_only = {
            'cells': 2,
            'boundary': {'weq': ('temperature', 5.0), 'p0': ('power', 0.0)},
            'rows': [
                {'face_id': 'self', 'owners': [(0, 1), (0, -1)], 'kind': 'interior', 'conductance': G.mpq(1)},
                {'face_id': 'zint', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': G.mpq(0)},
                {'face_id': 'eqint', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': G.mpq(2, 3)},
                {'face_id': 'weq', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(3, 5)},
                {'face_id': 'p0', 'owners': [(1, 1)], 'kind': 'power', 'conductance': G.mpq(0)},
            ],
        }
        skip_polls = [0]
        def count_skip_polls():
            skip_polls[0] += 1
            return False
        self.assertEqual(LOW._flux_grouped(skip_only, [Q(5), Q(5)], Q(1, 3), count_skip_polls),
                         [G.mpq(0), G.mpq(0)])
        # 5 row polls + 2 skipped pair polls (self + equal-T) + 1 skipped wall poll.
        self.assertEqual(skip_polls[0], 8)

        # Mid-row scan cancellation.
        row_ticks = [0]
        def cancel_rows():
            row_ticks[0] += 1
            return row_ticks[0] > 2
        with self.assertRaises(CancelledError):
            LOW._flux_grouped(prepared, temperature, Q(1, 3300), cancel_rows)
        self.assertEqual(row_ticks[0], 3)

        # Mid-_sum_conductances cancellation for len==2 and len>=3 (after row scan and pair poll).
        for count in (2, 3):
            with self.subTest(group_len=count):
                case = {
                    'cells': 2,
                    'boundary': {},
                    'rows': [
                        {'face_id': f'c{k}', 'owners': [(0, 1), (1, -1)], 'kind': 'interior',
                         'conductance': G.mpq(k+1, 2*k+3)}
                        for k in range(count)
                    ],
                }
                sum_entered = [False]
                real_sum = LOW._sum_conductances
                def spy_sum(gs, g_lib, cancel):
                    sum_entered[0] = True
                    return real_sum(gs, g_lib, cancel)
                sum_polls = [0]
                def cancel_in_sum():
                    if sum_entered[0]:
                        sum_polls[0] += 1
                        return sum_polls[0] == (1 if count == 2 else 2)
                    return False
                with (
                    mock.patch.object(LOW, '_sum_conductances', side_effect=spy_sum),
                    self.assertRaises(CancelledError),
                ):
                    LOW._flux_grouped(case, [Q(1), Q(2)], Q(1, 3), cancel_in_sum)
                self.assertTrue(sum_entered[0])
                self.assertEqual(sum_polls[0], 1 if count == 2 else 2)

        # Mid-tree_sum cancellation (confirm tree_sum was actually entered).
        ts_entered = [False]
        real_ts = LOW.A.tree_sum
        def spy_ts(count, item, zero, check=None, combine=None):
            ts_entered[0] = True
            return real_ts(count, item, zero, check, combine)
        with (
            mock.patch.object(LOW.A, 'tree_sum', side_effect=spy_ts),
            self.assertRaises(CancelledError),
        ):
            LOW._flux_grouped(prepared, temperature, Q(1, 3300), lambda: ts_entered[0])
        self.assertTrue(ts_entered[0])

    def test_solve_routes_gmp_and_python_spy(self):
        prepared = {
            'cells': 2,
            'face_ids': ['f_int', 'f_wall', 'f_pow'],
            'boundary': {'f_wall': ('temperature', 300.0), 'f_pow': ('power', 0.0)},
            'rows': [
                {'face_id': 'f_int', 'owners': [(0, 1), (1, -1)], 'kind': 'interior', 'conductance': G.mpq(2, 3)},
                {'face_id': 'f_wall', 'owners': [(0, 1)], 'kind': 'temperature', 'conductance': G.mpq(5, 7)},
                {'face_id': 'f_pow', 'owners': [(1, 1)], 'kind': 'power', 'conductance': G.mpq(0)},
            ],
        }
        old = [300.0, 300.0]
        capacity = [1.0, 1.0]
        source = [0.0, 0.0]
        plan = mock.Mock(inventory=mock.Mock(input_bytes=1, work_bytes=1, result_bytes=1))
        results = {}
        for route, backend_ctx in (
            ('gmp', contextlib.nullcontext()),
            ('python', mock.patch.object(selected, 'library', return_value=None)),
        ):
            seen_exact = []
            real_ledger = LGK.ledger
            def spy_ledger(*args, **kwargs):
                ex = kwargs.get('exact')
                seen_exact.append((ex is None, type(ex), len(ex) if ex is not None else None))
                return real_ledger(*args, **kwargs)
            with (
                backend_ctx,
                mock.patch.object(LOW, '_admit_ledger', return_value=plan),
                mock.patch.object(LGK, 'ledger', side_effect=spy_ledger),
                mock.patch.object(LOW, '_flux_grouped', wraps=LOW._flux_grouped) as grp_spy,
                mock.patch.object(LOW, '_flux', wraps=LOW._flux) as old_spy,
            ):
                results[route] = LOW._solve(
                    prepared, old, capacity, 1.0, source, target='1e-12', budget=None,
                    workspace=None, closed=False, cancel=None, observe=None,
                )
            if route == 'gmp':
                self.assertEqual(seen_exact, [(True, type(None), None)])
                self.assertEqual(grp_spy.call_count, 1)
                self.assertEqual(old_spy.call_count, 0)
            else:
                self.assertEqual(seen_exact, [(False, list, 0)])
                self.assertEqual(grp_spy.call_count, 0)
                self.assertEqual(old_spy.call_count, 1)
        for key in ('energy', 'exact_temperature', 'raw', 'faces', 'residual_exact',
                    'public_residual_exact', 'outward_boundary_energy', 'public_global_relative'):
            self.assertEqual(results['gmp'][key], results['python'][key])


if __name__ == '__main__':
    unittest.main()
