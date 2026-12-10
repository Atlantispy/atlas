"""#114 post-ALE exact sums: streamed and tree reductions equal the running sums they replace."""
from contextlib import nullcontext
from fractions import Fraction as Q
from types import SimpleNamespace
import unittest
from unittest import mock

import numpy as np
from threadpoolctl import threadpool_limits

from atlas_shared.exact.exact_arithmetic import CarrySum, tree_sum
from atlas_tectonics._validation import TectonicsError
from atlas_tectonics.integration.coupling import spatial_transport as ST
from atlas_tectonics.integration.coupling.spatial_reservoir import PreparedFiniteStocks
from atlas_tectonics.integration.geometry import differential_trace as TRACE
from atlas_tectonics.integration.geometry import dual_measures as DM
from atlas_tectonics.integration.geometry import volume as V
from atlas_tectonics.integration.heat.mimetic_heat import _enc
from atlas_tectonics.integration.resources import CancelledError
from atlas_shared.execution.budgets import WorkBudget

PRIMES = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59, 61, 67, 71, 73)


def terms(n):
    return [Q((-1)**k*(k+1), PRIMES[k % len(PRIMES)]**(1+k//len(PRIMES))) for k in range(n)]


class CarrySumTests(unittest.TestCase):
    def test_equals_the_running_sum_and_holds_few_partials(self):
        for n in (0, 1, 2, 3, 7, 64, 65):
            values = terms(n)
            carry = CarrySum(Q(0))
            for k, value in enumerate(values):
                carry.add(value)
                self.assertLessEqual(sum(v is not None for v in carry._levels), (k+1).bit_length())
            self.assertEqual(carry.total(), sum(values, Q(0)))
            self.assertEqual(carry.total(), Q(0))    # total() empties it

    def test_pairs_types_and_checks(self):
        calls = []
        carry = CarrySum((Q(0), Q(0)), check=lambda: calls.append(1),
                         combine=lambda a, b: (a[0]+b[0], a[1]+b[1]))
        for value in terms(9):
            carry.add((value, 2*value))
        want = sum(terms(9), Q(0))
        self.assertEqual(carry.total(), (want, 2*want))
        self.assertEqual(len(calls), 8)   # one per combine: n-1 for n terms
        ints = CarrySum(0)
        for k in range(5):
            ints.add(k)
        self.assertIs(type(ints.total()), int)
        self.assertEqual(tree_sum(3, ([Q(1, 3)]*3).__getitem__, Q(0)), 1)

    def test_cancellation_stops_the_sum(self):
        class Stop(Exception):
            pass
        def check():
            raise Stop
        carry = CarrySum(Q(0), check=check)
        carry.add(Q(1))
        with self.assertRaises(Stop):
            carry.add(Q(1, 3))


class DualMeasuresTests(unittest.TestCase):
    def test_discrepancies_keep_order_type_and_total(self):
        geometry = {f'c{k}': Q(10**6) for k in range(30)}
        values = {key: value for key, value in zip(geometry, terms(30), strict=True)}
        total = DM.check_discrepancies(values, geometry, relative=Q(1), absolute=Q(10**9), label='t')
        self.assertEqual(total, sum(map(abs, values.values()), Q(0)))
        self.assertIs(type(total), Q)
        self.assertIs(type(DM.check_discrepancies({'a': 2}, {'a': Q(5)}, relative=Q(1), absolute=Q(9), label='t')), Q)
        self.assertEqual(DM.check_discrepancies({}, {}, relative=Q(1), absolute=Q(0), label='t'), 0)
        bad = dict(values, c3=Q(10**7), c5=Q(10**7))
        with self.assertRaisesRegex(TectonicsError, 'local allowance: c3$'):
            DM.check_discrepancies(bad, geometry, relative=Q(1), absolute=Q(10**9), label='t')
        with self.assertRaisesRegex(TectonicsError, 'total L1 allowance'):
            DM.check_discrepancies(values, geometry, relative=Q(1), absolute=Q(1, 10**9), label='t')

    def test_public_transport_audit_streams_the_numerical_l1(self):
        keys = [f'c{k}' for k in range(20)]
        starts = {k: Q(10**6+i, PRIMES[i]) for i, k in enumerate(keys)}
        residual = terms(20)
        graph = dict(cells=[dict(cell_id=k, start_volume_m3=_enc(starts[k]), end_volume_m3=_enc(starts[k])) for k in keys])
        result = dict(geometry_id='g', result_id='r', exact_input_stocks={DM.B_NAME: [_enc(starts[k]) for k in keys]},
                      exact_stocks={DM.B_NAME: [_enc(starts[k]) for k in keys]},
                      exact_projection_accounts={DM.B_NAME: list(map(_enc, residual))})
        policy = dict(max_relative_material_error=_enc(Q(1)), max_l1_material_error_m3=_enc(Q(10**9)), max_relative_rebase=_enc(Q(1)),
                      max_l1_rebase_m3=_enc(Q(10**9)))
        seen = []
        def shadow(values, geometry, **kw):
            seen.append(sum(map(abs, values.values()), Q(0)))
            return real(values, geometry, **kw)
        real = DM.check_discrepancies
        budget = WorkBudget(64 << 20)
        with mock.patch.object(DM._SV, 'transport_access', lambda g, r: nullcontext((g, r))), \
                mock.patch.object(DM, 'check_discrepancies', shadow), \
                mock.patch.object(DM, 'CarrySum', wraps=DM.CarrySum) as carries:
            audit = DM.transport_audit(graph, result, dict(starts), policy, budget=budget)
        self.assertEqual(audit['numerical_l1_m3'], _enc(sum(map(abs, residual), Q(0))))
        self.assertNotEqual(audit['numerical_l1_m3'], _enc(Q(0)))
        self.assertEqual(budget.reserved_bytes, 0)
        self.assertEqual(len(seen), 4)
        self.assertEqual(carries.call_count, 5)     # four discrepancy totals and the numerical L1
        with mock.patch.object(DM._SV, 'transport_access', lambda g, r: nullcontext((g, r))):
            bad = dict(result, exact_stocks={DM.B_NAME: [_enc(starts[k]+Q(1, 7)) for k in keys]},
                       exact_projection_accounts={DM.B_NAME: [_enc(Q(0))]*20})
            with self.assertRaisesRegex(TectonicsError, 'contraction failed'):
                DM._transport_audit(graph, bad, dict(starts), policy)


NAMES = ('component_mass_kg:0', 'component_mass_kg:1', 'enthalpy_j', 'tracer:damage', 'tracer:accumulated_strain_ii')
NONNEGATIVE = tuple(name for name in NAMES if name != 'enthalpy_j')


class SpatialTransportTests(unittest.TestCase):
    """A 16-cell chain whose cell and transfer volumes all have distinct denominators."""

    def advance(self, cancel=None):
        n = 16
        start = [Q(2*PRIMES[k]+1, PRIMES[k]) for k in range(n)]
        move = [Q(1, PRIMES[k+1]) for k in range(n-1)]
        end = [start[k]+(k == 0)+(move[k-1] if k else 0)-(move[k] if k < n-1 else 0) for k in range(n)]
        graph = dict(cells=[dict(cell_id=f'c{k:02d}', kind='exterior', start_volume_m3=_enc(start[k]),
                                 end_volume_m3=_enc(end[k])) for k in range(n)],
                     transfers=[dict(face_id=f'f{k:02d}', donor=f'c{k:02d}', receiver=f'c{k+1:02d}',
                                     volume_m3=_enc(move[k])) for k in range(n-1)],
                     source='synthetic distinct-denominator chain', physical_measure_receipts=[{'source_sha256': 'a'*64}])
        stock = dict(stock_id='ridge', kind='source', lineage=dict(source='declared analytical stock:ridge'),
                     volume_m3=_enc(1), exact=dict(zip(NAMES, map(_enc, (3, 1, -2, 0, 0)), strict=True)))
        donor = {name: tuple(Q(v*(k+1), PRIMES[k]) for k in range(n)) for name, v in zip(NAMES, (3, 1, 2, 0, 0), strict=True)}
        exchange = dict(stock_id='ridge', physical_cell_id='c00', direction='supply', face_id='ridge:wall',
                        volume_m3=_enc(1), physical_certificate_id='analytic unit wall')
        budget = WorkBudget(256 << 20)
        with PreparedFiniteStocks('chain registry', [stock], field_names=NAMES, nonnegative_fields=NONNEGATIVE,
                                  budget=budget) as owner:
            proposal = owner.prepare(owner.initial(), graph, donor, [exchange], source_stage_id='source',
                                     transport_parent_id='spatial-parent')
            augmented, stocks = proposal._transport_inputs()
            try:
                with threadpool_limits(1), ST.PreparedSpatialTransport(augmented, budget=budget) as operator:
                    return operator.advance(stocks, state_id='spatial-parent', source_stage_id='source',
                                            max_projection_errors=dict.fromkeys(NAMES, Q(1, 10**6)),
                                            nonnegative_fields=NONNEGATIVE, cancel=cancel)
            finally:
                self.budget = budget

    def test_tree_totals_equal_the_running_sums(self):
        sums = []
        def shadow(count, item, zero, check=None):
            got = tree_sum(count, item, zero, check)
            self.assertEqual(got, sum((item(i) for i in range(count)), zero))
            sums.append(count)
            return got
        with mock.patch.object(ST, 'tree_sum', shadow):
            self.advance()
        self.assertGreaterEqual(len(sums), 3*len(NAMES))
        self.assertTrue(all(count >= 16 for count in sums))

    def test_cancellation_inside_a_tree_total(self):
        inside = []
        def shadow(count, item, zero, check=None):
            inside.append(1)
            return tree_sum(count, item, zero, check)
        with mock.patch.object(ST, 'tree_sum', shadow), self.assertRaises(CancelledError):
            self.advance(cancel=lambda: bool(inside))
        self.assertEqual(self.budget.reserved_bytes, 0)


class ErrorAndWorkTests(unittest.TestCase):
    def test_streamed_load_and_energy_terms_equal_the_running_sum(self):
        n = 12
        d = np.array([0.5+k/8 for k in range(n)])
        rates = np.array([0.25, -0.5, 0.75, 1.0, -1.25, 0.125])
        mass = {(i, j): Q(1, 3600*(1+i+j)) for i in range(n) for j in range(n) if abs(i-j) <= 1}
        load = {(i, m): (Q(-k-1, PRIMES[k % 12]), Q(k+2, PRIMES[(k+5) % 12]))
                for k, (i, m) in enumerate((i, m) for i in range(n) for m in range(6))}
        energy = {(a, b): (Q(1, PRIMES[a]*PRIMES[b]), Q(2, PRIMES[a]*PRIMES[b])) for a in range(6) for b in range(6)}
        trace = SimpleNamespace(_exact_mass=mass, _exact_load=load, _exact_energy=energy, _fixed=np.arange(n),
                                velocity=lambda r: d.copy(), _full=np.zeros((6, n)), _mass=None, _lower_eigenvalue=Q(1),
                                _duration=Q(1), _exact_constraints=(), _constraint_bounds=(), _exact_flux=(), trace_id='t')
        with mock.patch.object(TRACE, '_linear_solve', lambda m, r: r), mock.patch.object(TRACE, '_dual_bound', lambda *a: Q(0)):
            got = TRACE.PreparedDifferentialTrace._error_and_work(trace, rates, np.zeros(n), Q(10**30), Q(10**30))
        dq, om = [Q(float(v)) for v in d], [Q(float(v)) for v in rates]
        lo = hi = sum((v*dq[i]*dq[j] for (i, j), v in mass.items()), Q(0))
        for values, coefficient in ((load, lambda i, j: -2*dq[i]*om[j]), (energy, lambda i, j: om[i]*om[j])):
            for (i, j), (a, b) in values.items():
                c = coefficient(i, j)
                lo += c*(a if c >= 0 else b)
                hi += c*(b if c >= 0 else a)
        self.assertEqual(got['l2_error_squared_bounds'], [V._encoded(max(Q(0), lo)), V._encoded(hi)])


if __name__ == '__main__':
    unittest.main()
