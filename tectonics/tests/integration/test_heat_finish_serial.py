"""#115 Item #2: focused parity, accounting, tick-hook, cancellation, and fallback tests for heat finish."""
from concurrent.futures import CancelledError
from fractions import Fraction as Q
from hashlib import sha256
import os
import subprocess
import sys
from types import CodeType, SimpleNamespace
import unittest

from atlas_shared.execution import budgets as RES
from atlas_shared.execution.budgets import MemoryLimitError, WorkBudget
from atlas_tectonics._private.integration import fresh_interval_driver as DRIVER
from atlas_tectonics._private.integration.heat import closed_owned as CL
from atlas_tectonics._private.integration.heat import correction_owned as O
from atlas_tectonics._private.integration.heat import finish_arithmetic as A
from atlas_tectonics._private.integration.heat import finish_entry_arithmetic as E
from atlas_tectonics._private.integration.heat import finish_issue_owned as FI
from atlas_tectonics._private.integration.heat import finish_kernel as FK
from atlas_tectonics._private.integration.heat import finish_kernel_owned as FKO
from atlas_tectonics._private.integration.heat import gmp_resources as GMP
if __package__ == 'integration':
    from fixtures.heat_save_fixtures import synthetic_problem as _synthetic_problem
else:
    from ..fixtures.heat_save_fixtures import synthetic_problem as _synthetic_problem

G = A.exact_library()


class FinishParityTests(unittest.TestCase):
    def _assert_matches_reference(self, n, nf, *, closed=True, mode='complete'):
        args = _synthetic_problem(n, nf, closed=closed, mode=mode)
        target = Q(1, 10**12)
        ref_budget = WorkBudget(1 << 32)
        opt_budget = WorkBudget(1 << 32)
        with FK.finish(*args, target, budget=ref_budget) as ref_owned:
            ref_res, ref_info = ref_owned.value
        sealed_output = []
        with FKO.finish(*args, target, budget=opt_budget, _sealed_output=sealed_output) as opt_owned:
            opt_res, opt_info = opt_owned.value
            self.assertEqual(len(sealed_output), 1)
            bundle = sealed_output[0]
            self.assertEqual(bundle.seal, opt_res._sealed)
            self.assertEqual(bundle.result_id, opt_res.result_id)
        opt_rec = opt_res.record()
        ref_rec = ref_res.record()
        self.assertEqual(opt_rec.pop('method_id'), FI.METHOD)
        self.assertEqual(ref_rec.pop('method_id'), FK.METHOD)
        opt_rec.pop('result_id')
        ref_rec.pop('result_id')
        self.assertEqual(opt_rec, ref_rec)
        # Also confirm opt_res._sealed matches canonical JSONEncoder encoding of opt_res.record().
        raw_rec = opt_res.record()
        rid = raw_rec.pop('result_id')
        self.assertEqual(sha256(FK.encoded(raw_rec)).hexdigest(), rid)
        raw_rec['result_id'] = rid
        self.assertEqual(opt_res._sealed, FK.encoded(raw_rec))
        self.assertEqual(opt_info['correction']['branch'], ref_info['correction']['branch'])
        self.assertEqual(opt_info['limited_nonzero_faces'], ref_info['limited_nonzero_faces'])
        self.assertEqual(opt_info['stability']['kind'], ref_info['stability']['kind'])
        if closed:
            self.assertEqual(opt_info['stability']['scalar'], ref_info['stability']['scalar'])
            self.assertEqual(opt_info['closed_guard_selection'], ref_info['closed_guard_selection'])
        self.assertEqual(ref_budget.reserved_bytes, 0)
        bundle.close()
        sealed_output.clear()
        self.assertEqual(opt_budget.reserved_bytes, 0)
        return opt_info

    def test_closed_theta_one_and_bisection_and_fct_parity(self):
        info_one = self._assert_matches_reference(12, 40, closed=True, mode='complete')
        self.assertEqual(info_one['stability']['scalar'], 1)
        info_mid = self._assert_matches_reference(12, 40, closed=True, mode='bisect')
        self.assertGreater(info_mid['stability']['scalar'], 0)
        self.assertLess(info_mid['stability']['scalar'], 1)
        info_fct = self._assert_matches_reference(12, 40, closed=True, mode='fct')
        self.assertEqual(info_fct['correction']['branch'], 'UNCHANGED_SIGNWISE_FCT_FALLBACK')

    def test_closed_theta_zero_endpoint_reuse_parity(self):
        # Construct a closed case where low passes, full overshoots into H(candidate) > H(low),
        # and even 2^-64 fails, forcing theta == 0 endpoint reuse.
        m = G.mpq
        old = [m(100), m(200)]
        cap = [m(1), m(1)]
        low = [m(100) + m(1, 10**30), m(200) - m(1, 10**30)]
        # Make candidate swap even further opposite to equilibrium so directional derivative at 0 is > 0
        # with step > 2^64 * (gap to H(old)).
        candidate = [m(100) - m(100), m(200) + m(100)]
        low_faces = [(0, 1, m(-1, 10**30))]
        cand_faces = [(0, 1, m(100))]
        bounds = (m(0), m(350))
        b = WorkBudget(1 << 30)
        with CL.closed_guard(old, cap, low, candidate, low_faces, cand_faces, bounds, budget=b) as owned:
            res = owned.value
            self.assertEqual(res['theta'], m(0))
            self.assertEqual(res['exact_energy'], low)
            self.assertEqual(res['physical_faces'], low_faces)
            self.assertTrue(res['certificate']['passed'])
        self.assertEqual(b.reserved_bytes, 0)

    def test_open_boundary_parity(self):
        info = self._assert_matches_reference(10, 30, closed=False, mode='complete')
        self.assertFalse(info['stability']['closed_source_free'])

    def test_public_guard_contraction_parity(self):
        # Candidate is within exact bounds but float(E)/float(C) overflows to inf, triggering _public_guard bisection.
        m = G.mpq
        cap = [m(1, 2**1000), m(1)]
        low = [m(1, 2**900), m(1, 2**900)]
        cand = [m(2**30), m(1, 2**900)]
        lo_faces = [(0, 1, m(0)), (0, None, m(0))]
        hi_faces = [(0, 1, m(0)), (0, None, m(0))]
        bounds = (m(0), m(2**1030))
        ar = O._Arithmetic(
            GMP.OwnedWorkspace(WorkBudget(1 << 30), 65536, category='test').__enter__(),
            G, GMP, 2, 2, 1075, lambda: False,
        )
        try:
            got = O._public_guard(ar, low, cand, cap, lo_faces, hi_faces, [m(1), m(1)], bounds)
        finally:
            ar.workspace.__exit__(None, None, None)
        want = FK._public_rounding_guard(
            low, cand, cap, lo_faces, hi_faces,
            [m(1), m(1)], bounds, lambda: None, admit=lambda *a, **k: None,
        )
        self.assertEqual([Q(x) for x in got[0]], want[0])
        self.assertEqual([(i, j, Q(q)) for i, j, q in got[1]], want[1])
        self.assertEqual([Q(x) for x in got[2]], want[2])
        self.assertEqual(Q(got[4]['theta']), want[4]['theta'])
        self.assertLess(got[4]['theta'], 1)
        self.assertEqual(ar.workspace.lease.budgets[0].reserved_bytes, 0)


class EntryArithmeticTests(unittest.TestCase):
    def test_monotonic_getter_reserved_avoids_churn_and_settle_cleans_up(self):
        budget = WorkBudget(1 << 30)
        with GMP.OwnedWorkspace(budget, 65536, category='test') as ws:
            resizes = []
            orig_resize = ws.resize_before_allocation_or_after_drop

            def spy_resize(count):
                resizes.append(count)
                return orig_resize(count)

            ws.resize_before_allocation_or_after_drop = spy_resize
            ar = E.Arithmetic(ws, G, GMP, 2, 2, 1, lambda: False)
            resizes.clear()
            # Sort descending by byte footprint so recycled gmpy2 buffers never grow _getter_reserved mid-loop.
            small = sorted([G.mpq(i + 1, i + 7) for i in range(20)], key=sys.getsizeof, reverse=True)
            for q in small:
                ar.shape(q)
            # Only the very first non-int lookup grows _getter_reserved; the next 19 do not churn WorkBudget.
            self.assertEqual(len(resizes), 1)
            first_reserved = ar._getter_reserved
            self.assertGreater(first_reserved, 0)
            # Size huge above small[0]'s footprint so recycled buffers cannot satisfy huge without resizing.
            huge_bits = max(4096, sys.getsizeof(small[0]) * 8 + 256)
            huge = G.mpq((1 << huge_bits) + 3, (1 << huge_bits) + 5)
            ar.shape(huge)
            self.assertEqual(len(resizes), 2)
            self.assertGreater(ar._getter_reserved, first_reserved)
            self.assertEqual(ar.getter_operations, 21)
            self.assertGreaterEqual(ar.inspected_peak_bits, huge_bits + 1)
            # Repeated lookup of int or already-covered size triggers zero resizes.
            ar.shape(42)
            ar.shape(small[0])
            self.assertEqual(len(resizes), 2)
            ar.settle()
            self.assertEqual(ar._getter_reserved, 0)
            self.assertEqual(ws.lease.count, ar.containers + ar.history + ar.live)
        self.assertEqual(budget.reserved_bytes, 0)


class ClosedGuardHooksAndLazyTests(unittest.TestCase):
    def test_heat_ticks_closure_resolution_and_profile_counts(self):
        from atlas_tectonics._private.integration.heat import indexed_runtime, joined_consumer
        from atlas_tectonics.integration.coupling.regional_workflow import CollarWorkflow
        from atlas_tectonics.integration.geometry import differential_geometry

        shared = SimpleNamespace(G=differential_geometry, J=joined_consumer, Workflow=CollarWorkflow)
        ticks = DRIVER._ticks(shared)
        for target, name in (*DRIVER._stages(shared), *ticks):
            self.assertIsInstance(target.__code__, CodeType, name)
        self.assertIs(next(target for target, name in ticks if name == 'metric_identity_calls'),
                      indexed_runtime.metric_identity)

        cert_code = DRIVER._closure(CL._guard, 'certificate')
        adm_code = DRIVER._closure(CL._guard, 'admissible')
        self.assertEqual(cert_code.co_name, 'certificate')
        self.assertEqual(adm_code.co_name, 'admissible')

        for mode, want_certs, want_adms in (('complete', 2, 1), ('bisect', 67, 66)):
            old, cap, dt, src, boundary, face_ids, low, high = _synthetic_problem(8, 24, closed=True, mode=mode)
            counts = {'cert': 0, 'adm': 0}

            def profiler(frame, event, arg):
                if event == 'call':
                    code = frame.f_code
                    if code is cert_code:
                        counts['cert'] += 1
                    elif code is adm_code:
                        counts['adm'] += 1

            b = WorkBudget(1 << 30)
            old_prof = sys.getprofile()
            sys.setprofile(profiler)
            try:
                with FKO.finish(old, cap, dt, src, boundary, face_ids, low, high, Q(1, 10**12), budget=b):
                    pass
            finally:
                sys.setprofile(old_prof)
            self.assertEqual(counts['cert'], want_certs)
            self.assertEqual(counts['adm'], want_adms)
            self.assertEqual(b.reserved_bytes, 0)

    def test_stale_reused_certificate_and_refusal_release_budget(self):
        m = G.mpq
        old = [m(10), m(20)]
        cap = [m(1), m(1)]
        b = WorkBudget(1 << 30)
        with GMP.OwnedWorkspace(b, 65536, category='test') as ws:
            ar = E.Arithmetic(ws, G, GMP, 2, 1, 1, lambda: False)
            with self.assertRaises(ArithmeticError):
                CL._reused_certificate(ar, m(1), (m(1), [m(10), m(20)], [(0, 1, m(0))], {}), [m(11), m(20)], [(0, 1, m(0))])
        self.assertEqual(b.reserved_bytes, 0)

        # Low endpoint increases quadratic H and full does too -> AssertionError; budget clears once error is dropped.
        bad_low = [m(5), m(25)]
        bad_cand = [m(4), m(26)]
        faces = [(0, 1, m(5))]
        b2 = WorkBudget(1 << 30)
        caught = None
        try:
            CL.closed_guard(old, cap, bad_low, bad_cand, faces, faces, (m(0), m(30)), budget=b2)
        except AssertionError as exc:
            caught = exc
        self.assertIsNotNone(caught)
        RES._drop_preserved_workspaces(caught)
        del caught
        self.assertEqual(b2.reserved_bytes, 0)


class FinishArithmeticTests(unittest.TestCase):
    def test_mul_all_sign_quadrants_and_traps(self):
        ar = A.Arithmetic(320)
        pts = [G.mpq(-7, 3), G.mpq(-1, 5), G.mpq(0), G.mpq(1, 5), G.mpq(7, 3)]
        intervals = [ar.point(p) for p in pts]
        intervals.append((G.mpfr(-2, 320, ar.down), G.mpfr(3, 320, ar.up)))
        intervals.append((G.mpfr(-5, 320, ar.down), G.mpfr(0, 320, ar.up)))
        intervals.append((G.mpfr(0, 320, ar.down), G.mpfr(5, 320, ar.up)))
        for a in intervals:
            for b in intervals:
                got = ar.mul(a, b)
                want = (
                    min(ar.down.mul(x, y) for x in a for y in b),
                    max(ar.up.mul(x, y) for x in a for y in b),
                )
                self.assertEqual(got, want)

        # Verify trap_underflow still fires via G.mpfr(q, precision, ctx).
        ar_trap = A.Arithmetic(320)
        ar_trap.down.emin = -10
        ar_trap.down.emax = 10
        with self.assertRaises(G.UnderflowResultError):
            ar_trap.point(G.mpq(1, 1 << 20))

    def test_quadratic_nonincrease_escalation_and_exact_fallback(self):
        # Craft exact nonincrease on non-dyadic base where 320-bit MPFR straddles zero -> escalates & resolves.
        m = G.mpq
        eps = m(1, 1 << 400)
        base = m(4, 3)
        old = [base + eps, base - eps]
        cap = [m(1), m(1)]
        new = [base, base]
        res = A.quadratic_nonincrease(old, new, cap)
        self.assertTrue(res['nonincrease'])
        self.assertEqual(res['route'], 'DIRECTED_INTERVAL_NONPOSITIVE')
        self.assertGreater(res['precision_bits'], 320)

        # Exact-zero straddling fallback when 2560-bit interval still straddles zero:
        tiny = m(1, 1 << 3000)
        res_straddle = A.quadratic_nonincrease([m(1), m(1)], [m(1) + tiny, m(1) - tiny], [m(1), m(1)])
        self.assertTrue(res_straddle['exact_fallback_executed'])
        self.assertEqual(res_straddle['route'], 'EXACT_ZERO_STRADDLING_FALLBACK')
        self.assertFalse(res_straddle['nonincrease'])
        self.assertEqual(res_straddle['exact_change'], tiny * tiny)

    def test_python_backend_import_and_refusal_parity(self):
        env = dict(os.environ, ATLAS_EXACT_ARITHMETIC='python')
        code = '\n'.join([
            'from fractions import Fraction as Q',
            'from atlas_tectonics._private.integration.heat import finish_arithmetic as A',
            'assert A.exact_library() is None',
            'from decimal import Decimal',
            'assert A.rational([3, 4]) == Q(3, 4)',
            'assert A.rational((6, -4)) == Q(-3, 2) and A.rational([6, 4]) == Q(3, 2)',
            'assert A.rational(Q(-7, 3)) == Q(-7, 3) and A.rational(Q(0, 1)) == 0',
            'assert A.rational(Q(-5, 1)) == -5 and A.rational(Decimal("0.1")) == Q(1, 10)',
            'assert A.rational("-6/4") == Q(-3, 2)',
            'th, sel = A.feasible_scalar(lambda t: t <= Q(1, 3))',
            'assert abs(th - Q(1, 3)) <= Q(1, 2**64)',
            'bal = A.paired_global_balance([Q(10)], [Q(9)], [(0, None, Q(-1))])',
            'assert bal["total"] == 0',
            'try:',
            '    A.quadratic_nonincrease([Q(1)], [Q(1)], [Q(1)])',
            '    raise AssertionError("expected refusal")',
            'except RuntimeError:',
            '    pass',
        ])
        proc = subprocess.run(
            [sys.executable, '-B', '-c', code],
            env=env, capture_output=True, text=True, check=False,
        )
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)

    def test_rational_parity_and_guards(self):
        if G is None:
            return
        from decimal import Decimal

        class UnreducedFraction(Q):
            @property
            def numerator(self):
                return 6

            @property
            def denominator(self):
                return 4

        big = Q((1 << 16384) + 3, (1 << 16384) + 5)
        existing = G.mpq(-11, 13)
        self.assertIs(A.rational(existing), existing)
        cases = (
            Q(-7, 3), Q(0, 1), Q(-5, 1), big,
            0, -17, 42, True, False,
            0.0, -0.0, 0.1, -2.5, Decimal('0.1'),
            '-6/4', '0.25', (6, 4), (6, -4), [6, 4], [6, -4],
            G.mpz(7), Q(G.mpz(-9), G.mpz(6)), Q(G.mpq(5, 7)),
        )
        for value in cases:
            if isinstance(value, (tuple, list)):
                want = G.mpq(G.mpz(value[0]), G.mpz(value[1]))
            else:
                reduced = Q(value)
                want = G.mpq(reduced.numerator, reduced.denominator)
            got = A.rational(value)
            self.assertIs(type(got), type(existing))
            self.assertEqual(got, want)
            self.assertEqual((got.numerator, got.denominator), (want.numerator, want.denominator))
        sub = A.rational(UnreducedFraction(5, 7))
        self.assertIs(type(sub), type(existing))
        self.assertEqual((sub.numerator, sub.denominator), (3, 2))
        with self.assertRaises(OverflowError):
            A.rational(float('inf'))
        with self.assertRaises(ValueError):
            A.rational(float('nan'))


class IssueSealAndCancelTests(unittest.TestCase):
    def test_seal_record_canonical_bytes_match_reference(self):
        record = {
            'schema': 'test.schema',
            'flag_true': True,
            'flag_false': False,
            'missing': None,
            'ints': [0, -1, 42, 1 << 64],
            'floats': [0.0, -0.0, 1.5, 1e-323, 1.7976931348623157e308],
            'rationals': [G.mpq(0), G.mpq(-7, 3), G.mpq((1 << 300) + 1, (1 << 200) + 3)],
            'tuple_field': (0, 1, G.mpq(5, 11)),
            'text': 'a"b\\c\n\t\x00é\U0001f680',
            'nested_dict': {'b': 2, 'a': 1, 'sub': {'k': G.mpq(3, 8)}},
            'non_str_keys': {1: 'one', 2: 'two'},
            'zeta': 'after_result_id',
        }
        for sample in (record, {'zeta': 1}, {}):
            ref = dict(sample)
            want_id = sha256(FK.encoded(ref)).hexdigest()
            ref['result_id'] = want_id
            got_rec = dict(sample)
            self.assertEqual(FI._seal_record(got_rec, lambda: None), FK.encoded(ref))
            self.assertEqual(got_rec['result_id'], want_id)

    def test_carry_sum_issue_parity_with_many_distinct_denominators(self):
        # Prime-ish denominators across exterior faces and cells exercise CarrySum in _issue.
        n, nf = 6, 12
        primes = [3, 5, 7, 11, 13, 17, 19, 23, 29, 31, 37, 41]
        old = [G.mpq(305 + i * 2) for i in range(n)]
        cap = [G.mpq(1) for _ in range(n)]
        src = [G.mpq(1, primes[i]) for i in range(n)]
        faces = []
        flux = [G.mpq(0)] * n
        powers = {}
        for f in range(nf):
            i = f % n
            if f < 6:
                # Nonzero prime denominators on exterior faces exercise CarrySum on outward.
                q = G.mpq(1 if i > 0 else -1, primes[f] * 1000)
                faces.append((i, None, q))
                powers[f] = q
                flux[i] += q
            else:
                j = (i + 1) % n
                # Transfer from warmer to cooler cell so new stays strictly within loaded convex hull.
                q = G.mpq(1 if old[i] > old[j] else -1, primes[f] * 500)
                faces.append((i, j, q))
                flux[i] += q
                flux[j] -= q
        load = [e + s for e, s in zip(old, src, strict=True)]
        new = [load[i] - flux[i] for i in range(n)]
        retained = [G.mpq(0)] * n
        face_ids = [f'f_{f}' for f in range(nf)]
        target = G.mpq(1, 10**12)
        b_opt = WorkBudget(1 << 30)
        with FI.issue(old, cap, new, faces, face_ids, src, retained, target, {}, powers, None, budget=b_opt) as owned:
            got_res = owned.value
        want_res = FK._issue(
            old, cap, new, faces, face_ids, src, retained, target, {}, powers, lambda: None,
        )
        got_rec, want_rec = got_res.record(), want_res.record()
        self.assertEqual(got_rec.pop('method_id'), FI.METHOD)
        self.assertEqual(want_rec.pop('method_id'), FK.METHOD)
        got_rec.pop('result_id')
        want_rec.pop('result_id')
        self.assertEqual(got_rec, want_rec)
        self.assertEqual(b_opt.reserved_bytes, 0)

    def test_cancellation_and_memory_refusal_leave_zero_reserved_bytes(self):
        args = _synthetic_problem(8, 24, closed=True, mode='bisect')
        target = Q(1, 10**12)
        # Progressive cancellation hits input, correction, closed_guard, and issue stages.
        for limit in (5, 40, 200, 1500):
            polls = [0]

            def cancel():
                polls[0] += 1
                return polls[0] > limit

            b = WorkBudget(1 << 30)
            caught = None
            try:
                FKO.finish(*args, target, cancelled=cancel, budget=b)
            except CancelledError as exc:
                caught = exc
            self.assertIsNotNone(caught)
            RES._drop_preserved_workspaces(caught)
            del caught
            self.assertEqual(b.reserved_bytes, 0)

        # Tiny WorkBudget refuses cleanly with zero leaked reservations.
        tiny = WorkBudget(1024)
        caught = None
        try:
            FKO.finish(*args, target, budget=tiny)
        except MemoryLimitError as exc:
            caught = exc
        self.assertIsNotNone(caught)
        RES._drop_preserved_workspaces(caught)
        del caught
        self.assertEqual(tiny.reserved_bytes, 0)

    def test_growth_bits_matches_operation_growth_and_str_subclass_key(self):
        import hashlib
        from atlas_tectonics._private.integration.heat import gmp_resources as GMP
        for op in ('add', 'subtract', 'multiply', 'divide'):
            for a, b in ((0, 1), (1, 1), (53, 1), (120, 45)):
                for c, d in ((0, 1), (1, 1), (37, 19), (200, 3)):
                    left, right = GMP.RationalShape(a, b), GMP.RationalShape(c, d)
                    g = GMP.operation_growth(op, left, right, divisor_is_nonzero=True)
                    n, den, widths = GMP.growth_bits(op, a, b, c, d)
                    self.assertEqual((n, den, widths), (g.result.numerator_bits, g.result.denominator_bits, g.expression_integer_bits))
        class KeyStr(str):
            def __str__(self):
                return 'overridden-' + super().__str__()
        sample = {KeyStr('alpha'): 1, KeyStr('zeta'): [2, 3]}
        got = FI._seal_record(dict(sample), lambda: None)
        want_body = FK.encoded(sample)
        want_id = hashlib.sha256(want_body).hexdigest()
        want = FK.encoded({**sample, 'result_id': want_id})
        self.assertEqual(got, want)


if __name__ == '__main__':
    unittest.main()
