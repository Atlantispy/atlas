"""#115: focused parity, CarrySum scaling, type-coercion, cancellation, and negative controls for small_cell_rule."""
from decimal import Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction as Q
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

from atlas_tectonics._exact_runtime import BACKEND, selected
from atlas_tectonics._private.integration.heat import rational_decimal_kernel as K
from atlas_tectonics._private.integration.heat import small_cell_rule as S
from atlas_tectonics._private.integration.heat.decimal_sparse_core import RoundedFace, RoundedSystem

PRIMES = (3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41, 43, 47, 53, 59)


def _dec_str(q):
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 80, ROUND_HALF_EVEN
        return Decimal(q.numerator) / Decimal(q.denominator)


def _dec_tuple(w):
    tup = w.as_tuple()
    return [tup.sign, list(tup.digits), tup.exponent]


def _system_digest(plan, derived, counts):
    return dict(
        counts=plan['counts'],
        face_share={fid: [hex(v.numerator), hex(v.denominator)] for fid, v in sorted(plan['face_share'].items())},
        exact_rows={
            fid: dict(
                ordered_keys=[[k[0], str(k[1])] for k in row['ordered_keys']],
                bounds=[[k[0], str(k[1]), [hex(Q(lo).numerator), hex(Q(lo).denominator)],
                         [hex(Q(hi).numerator), hex(Q(hi).denominator)]]
                        for k, (lo, hi) in sorted(row['bounds'].items())],
            )
            for fid, row in sorted(plan['exact_rows'].items())
        },
        apply_counts=counts,
        exact_operator_nnz=derived.exact_operator_nnz,
        witness_json=derived.witness_json,
        operator=[[[j, str(w), _dec_tuple(w)] for j, w in row]
                  for row in derived.operator],
        wall=[[str(w), _dec_tuple(w)] for w in derived.wall],
        rows=[[f.face_id, [[list(k), str(w), _dec_tuple(w)] for k, w in f.weights]]
              for f in derived.rows],
    )


def _assert_pure_fraction(test, value):
    test.assertIs(type(value), Q)
    test.assertIs(type(value.numerator), int)
    test.assertIs(type(value.denominator), int)


def _build_mixed_case(*, wrap_mpq=False, high_degree=False, huge=False, rounding=ROUND_HALF_EVEN, clamp=0):
    """Build synthetic system exercising all small_cell_rule branches and optional high-degree / >SMALL_BITS paths."""
    lib = selected.library()
    conv = (lambda v: lib.mpq(v.numerator, v.denominator)) if (wrap_mpq and lib is not None) else (lambda v: v)
    n_cells = 6 if not high_degree else 8
    # Cell regimes:
    # 0: s <= 100 -> r = 0 (no_fit)
    # 1: 100 < s < 10000, guard >= r -> 0 < r < 1 (blended)
    # 2: 100 < s < 10000, guard < r -> phi < r (cut)
    # 3: s >= 10000, guard < 1 -> phi < 1 (r == 1 cut by guard)
    # 4: s >= 10000, guard >= 1 -> phi == 1 (untouched)
    # 5+: s >= 10000, guard >= 1 -> phi == 1 or high-degree test cell
    dt = Q(1, 4)
    boundary = {'b0': ('temperature', 300), 'b1': ('temperature', Decimal('275.5')), 'p0': ('power', 0.0)}
    prep_rows, sys_rows = [], []

    def add_face(fid, kind, cond, owners, low_w, high_w):
        prep_rows.append(dict(
            face_id=fid,
            kind=kind,
            conductance=conv(cond),
            owners=list(owners),
            weights=[(k, conv(w)) for k, w in low_w],
        ))
        sys_rows.append(RoundedFace(
            fid,
            tuple(owners),
            tuple((k, _dec_str(w) if type(w) is not Decimal else w) for k, w in high_w),
        ))

    big_den = (13**600) if huge else 1
    # Cell 0: low s -> r = 0
    add_face('f_nofit', 'interior', Q(3, 7), [(0, 1), (1, -1)],
             [(('cell', 0), Q(3, 7 * big_den)), (('cell', 1), Q(-3, 7 * big_den))],
             [(('cell', 0), Q(4, 9)), (('cell', 1), Q(-4, 9))])
    # Cell 1 & 4: blended by range (cell 1 has 0 < r < 1, cell 4 has r = 1)
    add_face('f_blend', 'interior', Q(5, 11), [(1, 1), (4, -1)],
             [(('cell', 1), Q(5, 11 * big_den)), (('cell', 4), Q(-5, 11 * big_den))],
             [(('cell', 1), Q(1, 2)), (('cell', 4), Q(-1, 2))])
    # Cell 2: 0 < r < 1 and cut by guard (large high weight forces guard < r)
    add_face('f_cut_range', 'temperature', Q(7, 13), [(2, 1)],
             [(('cell', 2), Q(7, 13 * big_den)), (('wall', 'b0'), Q(-7, 13 * big_den))],
             [(('cell', 2), Q(500, 1)), (('wall', 'b0'), Q(-500, 1))])
    # Cell 3: r = 1, cut by guard
    add_face('f_cut_one', 'temperature', Q(11, 17), [(3, 1)],
             [(('cell', 3), Q(11, 17 * big_den)), (('wall', 'b1'), Q(-11, 17 * big_den))],
             [(('cell', 3), Q(2000, 1)), (('wall', 'b1'), Q(-2000, 1))])
    # Cell 4 & 5: r = 1, phi == 1 (untouched)
    add_face('f_full', 'interior', Q(13, 19), [(4, 1), (5, -1)],
             [(('cell', 4), Q(13, 19)), (('cell', 5), Q(-13, 19))],
             [(('cell', 4), Q(2, 3)), (('cell', 5), Q(-2, 3))])
    # Size == 0 face on cell 4 & 5 (0 < r < 1 would blend without guard division, here r == 1 -> phi == 1;
    # also add zero-size face on cell 1 & 4 so 0 < r < 1 with size == 0 runs)
    add_face('f_zero_size', 'interior', Q(17, 23), [(1, 1), (4, -1)],
             [(('cell', 1), Q(1, 19)), (('cell', 4), Q(-1, 19))],
             [(('cell', 1), Q(0)), (('cell', 4), Q(0))])
    # Prescribed-power face on changed cell 2 (must stay untouched, and boundary['p0'] still read in incident[2])
    add_face('f_power', 'power', Q(0), [(2, 1)],
             [(('power', 'p0'), Q(1))],
             [(('power', 'p0'), Decimal(1))])

    if high_degree:
        # Add 56 faces with distinct prime-power denominators on cells 6 & 7 (> _CARRY_THRESHOLD=48)
        for k in range(56):
            p = PRIMES[k % len(PRIMES)] + 60 * (k // len(PRIMES))
            g = Q(k + 1, p * (p + 2) * big_den)
            add_face(f'f_hi_{k}', 'interior', g, [(6, 1), (7, -1)],
                     [(('cell', 6), g), (('cell', 7), -g)],
                     [(('cell', 6), g * 2), (('cell', 7), -g * 2)])
        # One face with >48 cell weights to exercise CarrySum in apply() size calculation under gmpy2
        many_w = [(('cell', k % n_cells), Q(k + 1, (k + 3) * 10)) for k in range(52)]
        add_face('f_many_w', 'interior', Q(1, 29), [(6, 1), (1, -1)], many_w, many_w)

    # Set capacities to hit each target regime after summing conductances
    prepared_tmp = dict(rows=prep_rows)
    cap = [Q(1)] * n_cells
    # Compute rough cell conductances cleanly in Fraction to pick exact capacities
    cell_g = [Q(0)] * n_cells
    for row in prep_rows:
        if row['kind'] != 'power':
            g = Q(row['conductance'].numerator, row['conductance'].denominator) if hasattr(row['conductance'], 'numerator') else Q(row['conductance'])
            for i, _ in row['owners']:
                cell_g[i] += g
    cap[0] = Q(50) * dt * cell_g[0]          # s = 50 <= 100 -> r = 0
    cap[1] = Q(1200) * dt * cell_g[1]        # s = 1200 -> r = 1100/9900 = 1/9
    cap[2] = Q(5000) * dt * cell_g[2]        # s = 5000 -> r = 4900/9900; size=1000 -> guard << r -> cut
    cap[3] = Q(20000) * dt * cell_g[3]       # s = 20000 -> r = 1; size=4000 -> guard < 1 -> cut
    cap[4] = Q(10**9) * dt * cell_g[4]       # s >> 10000 -> r = 1, guard >> 1 -> phi = 1
    cap[5] = Q(10**9) * dt * cell_g[5]
    if high_degree:
        cap[6] = Q(2500) * dt * cell_g[6]    # blended + high degree (> 48 faces)
        cap[7] = Q(2500) * dt * cell_g[7]

    with localcontext() as ctx:
        ctx.prec, ctx.rounding, ctx.clamp = 80, rounding, clamp
        sig = (80, rounding, ctx.Emin, ctx.Emax, clamp)
        op = [tuple() for _ in range(n_cells)]
        wall = [Decimal(0) for _ in range(n_cells)]
        system = RoundedSystem(n_cells, tuple(op), tuple(wall), tuple(sys_rows), 0, sig, (), '{"ok":1}')
    return prepared_tmp, system, cap, dt, boundary


def _run_suite_payload():
    cases = []
    for high_degree in (False, True):
        for huge in (False, True):
            for wrap_mpq in ((False, True) if selected.library() is not None else (False,)):
                prepared, system, cap, dt, boundary = _build_mixed_case(
                    wrap_mpq=wrap_mpq, high_degree=high_degree, huge=huge)
                plan = S.shares(prepared, cap, dt)
                derived, counts = S.apply(system, plan, cap, dt, boundary)
                cases.append((high_degree, huge, _system_digest(plan, derived, counts)))
    # Non-default rounding/clamp fallback through dec()
    prepared, system, cap, dt, boundary = _build_mixed_case(
        high_degree=False, huge=True, rounding=ROUND_HALF_UP, clamp=1)
    plan = S.shares(prepared, cap, dt)
    derived, counts = S.apply(system, plan, cap, dt, boundary)
    cases.append(('nondefault', True, _system_digest(plan, derived, counts)))
    return cases


class SmallCellRuleTests(unittest.TestCase):
    def test_all_branches_and_high_degree_parity(self):
        for high_degree in (False, True):
            for huge in (False, True):
                prepared, system, cap, dt, boundary = _build_mixed_case(
                    wrap_mpq=(BACKEND == 'gmpy2'), high_degree=high_degree, huge=huge)
                plan = S.shares(prepared, cap, dt)
                for fid, r in plan['face_share'].items():
                    _assert_pure_fraction(self, r)
                    if not r:
                        for _, (lo, hi) in plan['exact_rows'][fid]['bounds'].items():
                            self.assertEqual(lo, hi)
                derived, counts = S.apply(system, plan, cap, dt, boundary)
                self.assertEqual(counts['faces_no_fit'], 1)
                self.assertGreaterEqual(counts['faces_blended_by_range'], 3)
                if high_degree:
                    self.assertGreaterEqual(counts['faces_cut_by_guard'], 2)
                else:
                    self.assertEqual(counts['faces_cut_by_guard'], 2)
                self.assertIn('"small_cell_rule":', derived.witness_json)
                self.assertEqual(derived.exact_operator_nnz, sum(map(len, derived.operator)))
                # Compare against Python fallback (selected.library -> None) in-process
                with mock.patch('atlas_tectonics._exact_runtime.selected.library', return_value=None):
                    py_plan = S.shares(prepared, cap, dt)
                    py_derived, py_counts = S.apply(system, py_plan, cap, dt, boundary)
                self.assertEqual(_system_digest(plan, derived, counts),
                                 _system_digest(py_plan, py_derived, py_counts))

    def test_input_type_variants_match(self):
        prepared, system, cap, dt, boundary = _build_mixed_case(wrap_mpq=False, high_degree=False, huge=False)
        ref_plan = S.shares(prepared, cap, dt)
        ref_derived, ref_counts = S.apply(system, ref_plan, cap, dt, boundary)
        ref_digest = _system_digest(ref_plan, ref_derived, ref_counts)

        # Convert capacity, dt, boundary, and face_share into mixed int / float / Decimal / mpq / mpz-Fraction
        cap_mixed = [float(cap[0]), Decimal(str(float(cap[1]))), int(cap[2]), cap[3], float(cap[4]), cap[5]]
        dt_float = float(dt)
        bound_mixed = {'b0': ('temperature', 300), 'b1': ('temperature', 275.5), 'p0': ('power', Decimal('0'))}
        prep_mixed = dict(rows=[
            dict(row, conductance=float(row['conductance']) if row['kind'] != 'power' and idx == 0 else row['conductance'])
            for idx, row in enumerate(prepared['rows'])
        ])
        # Build a matching reference using the exact float-converted conductance for row 0
        plan_m = S.shares(prep_mixed, cap_mixed, dt_float)
        derived_m, counts_m = S.apply(system, plan_m, cap_mixed, dt_float, bound_mixed)
        with mock.patch('atlas_tectonics._exact_runtime.selected.library', return_value=None):
            plan_py = S.shares(prep_mixed, cap_mixed, dt_float)
            derived_py, counts_py = S.apply(system, plan_py, cap_mixed, dt_float, bound_mixed)
        self.assertEqual(_system_digest(plan_m, derived_m, counts_m),
                         _system_digest(plan_py, derived_py, counts_py))

        lib = selected.library()
        if lib is not None:
            # Verify mpq, int, pure-int Fraction, and mpz-backed Fraction produce identical outputs
            mpq, mpz = lib.mpq, lib.mpz
            mpz_frac = Q._from_coprime_ints(mpz(3), mpz(7))
            rows_mpq = [
                dict(row, conductance=mpq(row['conductance'].numerator, row['conductance'].denominator),
                     weights=[(k, mpq(w.numerator, w.denominator)) for k, w in row['weights']])
                for row in prepared['rows']
            ]
            rows_mpq[0]['conductance'] = mpz_frac
            rows_mpq[0]['weights'] = [(k, mpz_frac if j == 0 else -mpz_frac) for j, (k, _) in enumerate(rows_mpq[0]['weights'])]
            prep_mpq = dict(rows=rows_mpq)
            plan_q = S.shares(prep_mpq, cap, dt)
            for r in plan_q['face_share'].values():
                _assert_pure_fraction(self, r)
            derived_q, counts_q = S.apply(system, plan_q, cap, dt, boundary)
            self.assertEqual(_system_digest(plan_q, derived_q, counts_q), ref_digest)

    def test_cancellation_shares_and_apply(self):
        prepared, system, cap, dt, boundary = _build_mixed_case(high_degree=True, huge=True)
        # Cancel after 25 polls (hits inside shares CarrySum / loop)
        calls = 0

        def cancel_after_25():
            nonlocal calls
            calls += 1
            return calls > 25

        with self.assertRaisesRegex(RuntimeError, 'Small-cell rule cancelled'):
            S.shares(prepared, cap, dt, cancel=cancel_after_25)

        # Also exercise cancellation inside CarrySum (>48 faces on one cell, before loop 2 runs)
        single_cell_rows = [
            dict(face_id=f'sc_{k}', kind='interior', conductance=Q(k + 1, PRIMES[k % len(PRIMES)]),
                 owners=[(0, 1), (1, -1)], weights=[(('cell', 0), Q(1)), (('cell', 1), Q(-1))])
            for k in range(60)
        ]
        sc_calls = 0

        def cancel_in_carry():
            nonlocal sc_calls
            sc_calls += 1
            return sc_calls > 65

        with self.assertRaisesRegex(RuntimeError, 'Small-cell rule cancelled'):
            S.shares(dict(rows=single_cell_rows), [Q(10), Q(10)], Q(1), cancel=cancel_in_carry)

        plan = S.shares(prepared, cap, dt)
        # Cancel inside apply (including CarrySum and dec)
        for limit in (2, 10, 65):
            calls = 0

            def cancel_apply():
                nonlocal calls
                calls += 1
                return calls > limit

            with self.assertRaisesRegex(RuntimeError, 'Small-cell rule cancelled'):
                S.apply(system, plan, cap, dt, boundary, cancel=cancel_apply)

    def test_negative_controls(self):
        prepared, system, cap, dt, boundary = _build_mixed_case()
        plan = S.shares(prepared, cap, dt)
        for bad in (Decimal('NaN'), float('inf')):
            bad_cap = list(cap)
            bad_cap[1] = bad
            exc_type = ValueError if bad != float('inf') else OverflowError
            with self.assertRaises(exc_type):
                S.shares(prepared, bad_cap, dt)
            with self.assertRaises(exc_type):
                S.apply(system, plan, bad_cap, dt, boundary)

        # Zero conductance on a cell triggers ZeroDivisionError
        zero_prep = dict(rows=[dict(face_id='z0', kind='interior', conductance=Q(0),
                                    owners=[(0, 1), (1, -1)], weights=[(('cell', 0), Q(0)), (('cell', 1), Q(0))])])
        with self.assertRaises(ZeroDivisionError):
            S.shares(zero_prep, [Q(10), Q(10)], Q(1))

        # Empty owners with nonzero size raises ValueError
        bad_face = RoundedFace('f_blend', (), ((('cell', 0), Decimal(1)),))
        bad_sys = RoundedSystem(system.cells, system.operator, system.wall, (bad_face,),
                                system.exact_operator_nnz, system.context_signature,
                                system.boundary_signature, system.witness_json)
        with self.assertRaises(ValueError):
            S.apply(bad_sys, plan, cap, dt, boundary)

    @unittest.skipUnless(BACKEND == 'gmpy2', 'cross-backend comparison drives python subprocess from gmpy2')
    def test_subprocess_bit_for_bit_parity_gmpy2_and_python(self):
        gmpy2_cases = _run_suite_payload()
        root = Path(__file__).resolve().parents[3]
        env = dict(os.environ, ATLAS_EXACT_ARITHMETIC='python', PYTHONHASHSEED='0',
                   OPENBLAS_NUM_THREADS='1', OMP_NUM_THREADS='1', MKL_NUM_THREADS='1', NUMEXPR_NUM_THREADS='1',
                   PYTHONPATH=os.pathsep.join(str(p) for p in (root / 'tectonics', root, root / 'shared/src', root / 'tectonics/src')))
        proc = subprocess.run(
            [sys.executable, '-B', '-c',
             'import json; from tests.integration.test_small_cell_rule import _run_suite_payload; '
             'print(json.dumps(_run_suite_payload(), sort_keys=True))'],
            cwd=root, env=env, capture_output=True, text=True, check=True, timeout=30,
        )
        python_cases = json.loads(proc.stdout)
        for hd, hu, digest in gmpy2_cases:
            py_matches = [d for phd, phu, d in python_cases if (phd, phu) == (hd, hu)]
            self.assertEqual(len(py_matches), 1)
            self.assertEqual(digest, py_matches[0])


if __name__ == '__main__':
    unittest.main()
