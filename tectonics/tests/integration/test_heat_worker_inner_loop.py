"""Focused parity, edge-case and fallback tests for the heat worker inner-loop optimisations.

Verifies bit-for-bit parity, exact WorkBudget reservations, cancellation handling,
subclass/override guards, compiled_dot pin preservation, lazy startup imports,
and pure-Python exact-arithmetic fallback where supported.
SPDX-License-Identifier: AGPL-3.0-only
"""
from concurrent.futures import CancelledError
from decimal import Context, Decimal, ROUND_HALF_EVEN, ROUND_HALF_UP, localcontext
from fractions import Fraction as Q
import os
from pathlib import Path
import random
import subprocess
import sys
import unittest
from unittest import mock

from atlas_shared.exact.exact_arithmetic import mpfr_key
from atlas_shared.execution.budgets import WorkBudget
from atlas_tectonics._exact_runtime import selected
from atlas_tectonics._private.integration.heat import certification_kernel as K
from atlas_tectonics._private.integration.heat import certification_resources as CERT_RES
from atlas_tectonics._private.integration.heat import exact_growth as EG
from atlas_tectonics._private.integration.heat import functionals_kernel as FK
from atlas_tectonics._private.integration.heat import functionals_kernel_owned as FKO
from atlas_tectonics._private.integration.heat import gmp_resources as GMP
from atlas_tectonics._private.integration.heat import rational_decimal_kernel as RDK
from atlas_tectonics._private.integration.heat import small_cell_rule as SCR
from atlas_tectonics._private.integration.heat import support_basis_resources as SBR

G = selected.library()


def _mpfr_key(value):
    return mpfr_key(value, include_rc=True)


def _sync_peak_bits(a, b):
    # Basis.q reserves by allocated size, so two bases built from separate equal values can start apart.
    if a.arena.peak_bits != b.arena.peak_bits:
        floor = max(a.arena.peak_bits, b.arena.peak_bits)
        a.arena.reserve(floor)
        b.arena.reserve(floor)


class RationalDecimalKernelTests(unittest.TestCase):
    def test_small_bits_shared_and_dec_parity_across_thresholds(self):
        self.assertEqual(RDK.SMALL_BITS, 1800)
        self.assertEqual(SCR.SMALL_BITS, RDK.SMALL_BITS)
        rng = random.Random(115)
        values = [
            Q(0),
            Q(1, 3),
            Q(-7, 13),
            Q(1, 1 << 1799),
            Q((1 << 1799) + 5, (1 << 1799) - 1),
            Q((1 << 1800) + 1, (1 << 1800) - 3),
            Q((1 << 1801) + 7, (1 << 1801) + 9),
            Q(-(1 << 2560) + 11, (1 << 2559) + 13),
            Q(rng.randrange(1, 10**60), rng.randrange(1, 10**60)),
        ]
        contexts = (
            Context(prec=80, rounding=ROUND_HALF_EVEN),
            Context(prec=80, rounding=ROUND_HALF_EVEN, clamp=1),
            Context(prec=5, rounding=ROUND_HALF_UP),
            Context(prec=3, rounding=ROUND_HALF_EVEN, Emin=-5, Emax=10, traps=[]),
        )
        for ctx in contexts:
            for val in values:
                for given in (val, G.mpq(val.numerator, val.denominator)):
                    want_ctx, got_ctx = ctx.copy(), ctx.copy()
                    want = want_ctx.divide(Decimal(val.numerator), Decimal(val.denominator))
                    got = RDK.dec(given, context=got_ctx, _gmp=G if type(given) is not Q else None)
                    self.assertEqual(got.as_tuple(), want.as_tuple())
                    self.assertEqual(got_ctx.flags, want_ctx.flags)

    def test_dec_evidence_retains_gmp_route_and_python_backend_fallback_works(self):
        ev = {}
        res = RDK.dec(G.mpq(1, 3), context=Context(prec=80, rounding=ROUND_HALF_EVEN), evidence=ev, _gmp=G)
        self.assertEqual(ev.get('route'), 'EXACT_GMP_GUARD_STICKY')
        self.assertEqual(res, Context(prec=80).divide(Decimal(1), Decimal(3)))

        with mock.patch.object(RDK, '_library', return_value=None):
            got_q = RDK.dec(Q(5, 16), context=Context(prec=80, rounding=ROUND_HALF_EVEN))
            self.assertEqual(got_q, Decimal('0.3125'))
            ev_py = {}
            got_big = RDK.dec(Q(1, (1 << 2000) + 1), context=Context(prec=80, rounding=ROUND_HALF_EVEN), evidence=ev_py)
            self.assertEqual(ev_py.get('route'), 'ORIGINAL_DECIMAL_INTEGER_DIVISION_FALLBACK')
            self.assertEqual(got_big, Context(prec=80).divide(Decimal(1), Decimal((1 << 2000) + 1)))

        polls = [0]

        def cancel_after_one():
            polls[0] += 1
            return polls[0] > 1

        with self.assertRaises(CancelledError):
            RDK.dec(G.mpq(1, 3), cancelled=cancel_after_one, _gmp=G)

    def test_round_bounds_shared_context_parity_and_signed_zero_refusal(self):
        with localcontext() as ctx:
            ctx.prec = 80
            ctx.rounding = ROUND_HALF_EVEN
            for pair in ((G.mpq(1, 7), G.mpq(1, 7)), (G.mpq(-3, 5), G.mpq(-3, 5))):
                a = K._round_bounds(pair, None)
                b = K._round_bounds(pair, None, _context=ctx)
                self.assertEqual(a.as_tuple(), b.as_tuple())
        eps = G.mpq(1, 10**90)
        with self.assertRaises(K.Unresolved):
            K._round_bounds((-eps, eps), None)


class ExactGrowthAndBasisFastPathTests(unittest.TestCase):
    def test_exact_growth_matches_subclass_baseline_and_respects_overrides(self):
        class ReferenceArithmetic(EG.Arithmetic):
            def _shape(self, value):
                return super()._shape(value)

        b_fast, b_ref = WorkBudget(1 << 30), WorkBudget(1 << 30)
        with GMP.OwnedWorkspace(b_fast, 0) as w_fast, GMP.OwnedWorkspace(b_ref, 0) as w_ref:
            a_fast = EG.Arithmetic(w_fast, G, scalar_slots=64, container_bytes=1024, initial_bits=2200)
            a_ref = ReferenceArithmetic(w_ref, G, scalar_slots=64, container_bytes=1024, initial_bits=2200)
            ops = [
                ('q', G.mpq(7, 11)),
                ('q', -19),
                ('q', G.mpz(42)),
                ('rational', 'add', G.mpq(3, 5), G.mpq(-7, 11)),
                ('rational', 'multiply', G.mpq(13, 17), 5),
                ('rational', 'divide', G.mpq(1, 9), G.mpq(2, 7)),
                ('rational', 'subtract', G.mpq((1 << 1500) + 1, 3), G.mpq(1, (1 << 1500) + 3)),
            ]
            for item in ops:
                if item[0] == 'q':
                    gf = a_fast.q(item[1])
                    gr = a_ref.q(item[1])
                else:
                    gf = a_fast.rational(*item[1:])
                    gr = a_ref.rational(*item[1:])
                self.assertEqual((gf, a_fast.peak_bits, a_fast.operations, w_fast.lease.count),
                                 (gr, a_ref.peak_bits, a_ref.operations, w_ref.lease.count))
            # Negative control: patching reserve in instance dict bypasses cached shortcut.
            calls = []
            orig_reserve = a_fast.reserve

            def tracked(bits):
                calls.append(bits)
                return orig_reserve(bits)

            a_fast.reserve = tracked
            a_fast.rational('add', G.mpq(1, 2), G.mpq(1, 3))
            self.assertEqual(len(calls), 1)
        self.assertEqual((b_fast.reserved_bytes, b_ref.reserved_bytes), (0, 0))

    def _assert_exact_mpq_rejects_wide(self, wide, peak_bits):
        self.assertGreater(wide.bit_length(), peak_bits)
        for value, check_sizeof in (
            (Q(wide, 3), True),
            (G.mpz(wide), False),
            (wide, False),
            (G.mpq(wide, 3), False),
        ):
            self.assertIsNone(SBR._exact_mpq(value, check_sizeof, peak_bits))

    def test_basis_point_flux_multiply_fast_and_high_bit_slow_parity(self):
        centre = (Q(1, 4), Q(-1, 2), Q(3, 8))
        samples = [
            (Q(3, 4), Q(0), Q(1)),
            (Q(-1, 2), Q(1, 4), Q(-1, 8)),
            (Q(2, 3), Q(-3, 5), Q(5, 7)),
        ]
        normal = (Q(3, 5), Q(-4, 7), Q(2, 9))
        moment = [
            [G.mpq(1, 12), G.mpq(-1, 24), G.mpq(1, 36)],
            [G.mpq(-1, 24), G.mpq(5, 48), G.mpq(1, 18)],
            [G.mpq(1, 36), G.mpq(1, 18), G.mpq(7, 60)],
        ]
        b_fast, b_slow = WorkBudget(1 << 36), WorkBudget(1 << 36)
        with SBR.basis(centre, samples, budget=b_fast) as o1, SBR.basis(centre, samples, budget=b_slow) as o2:
            bf, bs = o1.value, o2.value
            _sync_peak_bits(bf, bs)
            for pt in (samples[0], (G.mpq(1, 7), G.mpq(-2, 9), G.mpq(4, 11)), (Q(1, 900), Q(2), Q(-3)),
                       (G.mpq(1, (1 << 900) + 1), G.mpq(1, 3), G.mpq(1, 5))):
                got = bf.point(pt)
                want = bs._point_slow(pt)
                bs._vector()
                self.assertEqual(got, want)
                self.assertEqual(got, FK.point_basis(pt, bf.origin, bf.scale))
                self.assertEqual(bf.arena.operations, bs.arena.operations)

            for cond in (G.mpq(5, 7), Q(3, 11), G.mpq(1, (1 << 900) + 3)):
                got_f = bf.flux(samples[2], normal, moment, cond)
                want_f = bs._flux_slow(samples[2], normal, moment, cond)
                bs._vector()
                self.assertEqual(got_f, want_f)
                self.assertEqual(got_f, FK.integrated_flux_basis(samples[2], normal, moment, bf.origin, bf.scale, cond))
                self.assertEqual(bf.arena.operations, bs.arena.operations)

            factor = G.mpq(-3, 8)
            got_m = bf.multiply(got_f, factor)
            want_m = [bs.op('multiply', bs.q(factor), v) for v in want_f]
            bs._vector()
            self.assertEqual(got_m, want_m)
            self.assertEqual(bf.arena.operations, bs.arena.operations)

            # Bit-width check in _exact_mpq rejects wide Fraction/mpz/int/mpq BEFORE GMP conversion.
            wide = (1 << (bf.arena.peak_bits + 64)) + 1
            self._assert_exact_mpq_rejects_wide(wide, bf.arena.peak_bits)
            self.assertIsNone(SBR._exact_mpq(Q(1, 2), False, bf.arena.peak_bits, allow_fraction=False))

            # Single-pass generator in Basis.multiply is not exhausted before falling back on wide elements.
            gen_inputs = (G.mpq(1, 2), G.mpq(wide, 3), 7)
            got_gen = bf.multiply((v for v in gen_inputs), Q(3, 5))
            want_gen = [bs.op('multiply', bs.q(Q(3, 5)), v) for v in gen_inputs]
            bs._vector()
            self.assertEqual(got_gen, want_gen)
            self.assertEqual(bf.arena.operations, bs.arena.operations)
            self.assertEqual(bf.arena.peak_bits, bs.arena.peak_bits)

            # Fraction elements in Basis.multiply raise TypeError identically on fast and slow paths.
            with self.assertRaises(TypeError):
                bf.multiply([Q(1, 2)], G.mpq(3, 5))
            with SBR.basis(centre, samples, budget=b_slow, cancelled=lambda: False) as o_cb:
                with self.assertRaises(TypeError):
                    o_cb.value.multiply([Q(1, 2)], G.mpq(3, 5))
            with self.assertRaises(TypeError):
                bs.op('multiply', bs.q(G.mpq(3, 5)), Q(1, 2))
            bs._vector()
            self.assertEqual(bf.arena.operations, bs.arena.operations)

            # Negative control: overriding op in instance dict bypasses Basis fast paths.
            op_calls = []
            orig_op = bf.op

            def rec_op(*a, **kw):
                op_calls.append(a[0])
                return orig_op(*a, **kw)

            bf.op = rec_op
            bf.point(samples[1])
            self.assertGreater(len(op_calls), 0)
        self.assertEqual((b_fast.reserved_bytes, b_slow.reserved_bytes), (0, 0))

    def test_basis_recycled_high_limb_mpq_and_raised_peak_bits_rejection(self):
        # Recycled free-list high-limb mpq instances can raise peak_bits above 5001 via Basis.q;
        # width checks must stay relative to bf.arena.peak_bits rather than a fixed threshold.
        tmp = G.mpq((1 << 4000) + 1, (1 << 4000) + 3)
        del tmp
        recycled = G.mpq(1, 12)
        centre = (Q(0), Q(0), Q(0))
        samples = [(Q(1), Q(0), Q(0))]
        b_fast, b_slow = WorkBudget(1 << 32), WorkBudget(1 << 32)
        with SBR.basis(centre, samples, budget=b_fast) as o1, SBR.basis(centre, samples, budget=b_slow) as o2:
            bf, bs = o1.value, o2.value
            _sync_peak_bits(bf, bs)
            pt = (recycled, G.mpq(1, 3), G.mpq(1, 5))
            got = bf.point(pt)
            want = bs._point_slow(pt)
            bs._vector()
            self.assertEqual(got, want)
            self.assertEqual(bf.arena.operations, bs.arena.operations)
            self.assertEqual(bf.arena.peak_bits, bs.arena.peak_bits)

            bf.arena.reserve(6000)
            self.assertGreater(bf.arena.peak_bits, 5001)
            wide = (1 << (bf.arena.peak_bits + 64)) + 1
            self._assert_exact_mpq_rejects_wide(wide, bf.arena.peak_bits)
        self.assertEqual((b_fast.reserved_bytes, b_slow.reserved_bytes), (0, 0))


class ScreenPlanAndCompiledEnclosureTests(unittest.TestCase):
    def test_screen_plan_raw_matches_cancellable_path(self):
        matrix = [
            [G.mpq(0), G.mpq(0), G.mpq(2, 5)],
            [G.mpq(7, 3), G.mpq(0), G.mpq(0)],
            [G.mpq(0), G.mpq(0), G.mpq(-3, 4)],
        ]
        rhs = [G.mpq(1, 2), G.mpq(0), G.mpq(5, 6)]
        conv = [G.mpq(1), G.mpq(2), G.mpq(3)]
        got_p, got_s = CERT_RES.screen_plan(matrix, rhs, conv, G.mpq(1, 9), G, GMP, None,
                                            _with_support=True, _shell_rank_limited=True)
        want_p, want_s = CERT_RES.screen_plan(matrix, rhs, conv, G.mpq(1, 9), G, GMP, lambda: False,
                                              _with_support=True, _shell_rank_limited=True)
        self.assertEqual((got_p, got_s), (want_p, want_s))

        # Singleton sizing must run identically even when _with_support=False and cancel=None.
        got_nosup = CERT_RES.screen_plan([[1]], [1], [1], 1, G, GMP, None)
        want_nosup = CERT_RES.screen_plan([[1]], [1], [1], 1, G, GMP, lambda: False)
        self.assertEqual(got_nosup, want_nosup)
        self.assertGreater(dict(got_nosup.components)['exact_values_and_generations'], 0)
        self.assertGreater(dict(got_nosup.components)['encoded_witnesses'], 0)
        self.assertEqual(
            CERT_RES.screen_plan([[1]], [1], [1], 1, G, GMP, None, _shell_rank_limited=True),
            CERT_RES.screen_plan([[1]], [1], [1], 1, G, GMP, lambda: False, _shell_rank_limited=True),
        )

        # Invalid type still raises identically even when cancel is None.
        with self.assertRaisesRegex(ValueError, 'Exact owned rational'):
            CERT_RES.screen_plan([[G.mpq(1), 'bad'], [G.mpq(2), G.mpq(3)]], rhs[:2], conv[:2], G.mpq(1), G, GMP, None)

    def test_compiled_dot_pins_untouched_and_enclosure_signatures_closed(self):
        h3 = K._h3_module()
        ce = K._enclosure_module()
        self.assertIsNotNone(h3)
        self.assertIsNotNone(ce)
        self.assertEqual(len(h3._COMPILED), 4)
        self.assertEqual(sum(len(f.signatures) for f in h3._COMPILED), 4)
        self.assertTrue(all(not f._can_compile for f in h3._COMPILED))
        info = h3.build_info()
        self.assertEqual(info['signatures'], 4)
        self.assertTrue(all(not f._can_compile for f in ce._COMPILED_ENCLOSURE))
        self.assertFalse(hasattr(ce, '_SCRATCH_TL'))
        for removed in ('_ORIG_APPROX_INV', '_ORIG_ROUND_BOUNDS', '_BASE_AR_CHECK', '_BASE_AR_POINT'):
            self.assertFalse(hasattr(K, removed))

        # Importing compiled_enclosure without H3 loaded raises ImportError.
        tec_src = str(Path(FKO.__file__).resolve().parents[4])
        probe = (
            f'import sys; sys.path.insert(0, {tec_src!r}); '
            'import atlas_tectonics._private.integration.heat.compiled_enclosure'
        )
        res = subprocess.run([sys.executable, '-I', '-B', '-c', probe], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn('ImportError', res.stderr)

    def test_enclosure_and_physical_bounds_bit_parity_with_zeros_and_fallbacks(self):
        rng = random.Random(2026)
        matrix = [
            [G.mpq(0) if (i != j and rng.random() < 0.3) else G.mpq(rng.randrange(-9, 10), rng.randrange(1, 7))
             for j in range(12)]
            for i in range(24)
        ]
        for j in range(12):
            matrix[j][j] += 30
        rhs = [G.mpq(rng.randrange(-5, 6), 7) if k % 3 else G.mpq(0) for k in range(12)]
        keys = [('cell', i) for i in range(24)]
        conv = [G.mpq(1) if i % 4 else G.mpq(3, 5) for i in range(24)]

        ev_c, ev_p = {}, {}
        dual_c, ar_c, proof_c = K.solve_enclosure(matrix, rhs, precision=320, evidence=ev_c)
        phys_c = K.physical_bounds(matrix, dual_c, keys, (keys[0], keys[1]), G.mpq(1, 9), conv, ar_c)

        with mock.patch.object(K, '_h3_module', return_value=None):
            dual_p, ar_p, proof_p = K.solve_enclosure(matrix, rhs, precision=320, evidence=ev_p)
            phys_p = K.physical_bounds(matrix, dual_p, keys, (keys[0], keys[1]), G.mpq(1, 9), conv, ar_p)

        self.assertEqual(ev_c, ev_p)
        self.assertEqual(proof_c['rank'], proof_p['rank'])
        self.assertEqual(_mpfr_key(proof_c['inverse_defect_upper']), _mpfr_key(proof_p['inverse_defect_upper']))
        self.assertEqual(_mpfr_key(proof_c['dual_radius_upper']), _mpfr_key(proof_p['dual_radius_upper']))
        for (cl, ch), (pl, ph) in zip(dual_c, dual_p, strict=True):
            self.assertEqual((_mpfr_key(cl), _mpfr_key(ch)), (_mpfr_key(pl), _mpfr_key(ph)))
        self.assertEqual(set(phys_c), set(phys_p))
        for k in phys_c:
            self.assertEqual((_mpfr_key(phys_c[k][0]), _mpfr_key(phys_c[k][1])),
                             (_mpfr_key(phys_p[k][0]), _mpfr_key(phys_p[k][1])))

        # Zero pivot & rho >= 1 preserve exact Unresolved message and evidence['phase'].
        zero_mat = [[G.mpq(1), G.mpq(0)], [G.mpq(1), G.mpq(0)]]
        ev_zp_c, ev_zp_p = {}, {}
        with self.assertRaises(K.Unresolved):
            K.solve_enclosure(zero_mat, [G.mpq(1), G.mpq(0)], precision=320, evidence=ev_zp_c)
        with mock.patch.object(K, '_h3_module', return_value=None), self.assertRaises(K.Unresolved):
            K.solve_enclosure(zero_mat, [G.mpq(1), G.mpq(0)], precision=320, evidence=ev_zp_p)
        self.assertEqual(ev_zp_c, ev_zp_p)
        self.assertEqual(ev_zp_c['phase'], 'approximate-inverse-pivot')

        ill_mat = [[G.mpq(1), G.mpq(1)], [G.mpq(1), G.mpq(1)-G.mpq(1, 1 << 159)]]
        ev_rho_c, ev_rho_p = {}, {}
        with self.assertRaises(K.Unresolved):
            K.solve_enclosure(ill_mat, [G.mpq(1), G.mpq(1)], precision=320, evidence=ev_rho_c)
        with mock.patch.object(K, '_h3_module', return_value=None), self.assertRaises(K.Unresolved):
            K.solve_enclosure(ill_mat, [G.mpq(1), G.mpq(1)], precision=320, evidence=ev_rho_p)
        self.assertEqual(ev_rho_c, ev_rho_p)
        self.assertEqual(ev_rho_c['phase'], 'interval-subtract')

        # Negative controls: cancelled callback routes via Python/approximate_inverse with identical results.
        with mock.patch.object(K, 'approximate_inverse', wraps=K.approximate_inverse) as spy_inv:
            dual_cb, _, proof_cb = K.solve_enclosure(matrix, rhs, precision=320, cancelled=lambda: False)
        self.assertEqual(spy_inv.call_count, 1)
        self.assertEqual(_mpfr_key(proof_cb['inverse_defect_upper']), _mpfr_key(proof_c['inverse_defect_upper']))
        for (cl, ch), (pl, ph) in zip(dual_c, dual_cb, strict=True):
            self.assertEqual((_mpfr_key(cl), _mpfr_key(ch)), (_mpfr_key(pl), _mpfr_key(ph)))

        # Conversion errors record evidence['phase'] == 'directed-input' identically to ar.point(q).
        for bad_m, bad_r in (([['bad']], []), ([[]], ['bad'])):
            ev_fast, ev_slow = {}, {}
            with self.assertRaises(TypeError):
                K.solve_enclosure(bad_m, bad_r, precision=320, evidence=ev_fast)
            with self.assertRaises(TypeError):
                K.solve_enclosure(bad_m, bad_r, precision=320, cancelled=lambda: False, evidence=ev_slow)
            self.assertEqual(ev_fast, ev_slow)
            self.assertEqual(ev_fast.get('phase'), 'directed-input')

        # Arithmetic.point trap/overflow parity against `with ctx: G.mpfr(q)`.
        ar_trap = K.Arithmetic(320)
        ar_trap.down.emax = ar_trap.up.emax = 100
        ref_down = G.context(precision=320, round=G.RoundDown, emax=100, trap_overflow=True,
                             trap_underflow=True, trap_invalid=True, trap_divzero=True, trap_erange=True)
        big_q = G.mpq(1 << 200)
        with self.assertRaises(G.OverflowResultError):
            ar_trap.point(big_q)
        with self.assertRaises(G.OverflowResultError), ref_down as active_down:
            G.mpfr(big_q)
        self.assertEqual(ar_trap.down.overflow, active_down.overflow)
        ar_trap_up = K.Arithmetic(320)
        ar_trap_up.up.emax = 100
        with self.assertRaises(G.OverflowResultError):
            ar_trap_up.point(big_q)

        # Scratch dict inside solve_enclosure_batch is cleared in finally across normal, -2 and Unavailable exits.
        ce = K._enclosure_module()
        created = []
        orig_ws = ce._new_enclosure_ws

        def capture_ws(prec, n):
            d = orig_ws(prec, n)
            created.append(d)
            return d

        with mock.patch.object(ce, '_new_enclosure_ws', capture_ws):
            ar_ex = K.Arithmetic(320)
            m_ex = [[ar_ex.point(q) for q in row] for row in matrix]
            b_ex = [ar_ex.point(q) for q in rhs]
            ce.solve_enclosure_batch(m_ex, b_ex, 320)
            ce.solve_enclosure_batch([[ar_ex.point(G.mpq(1)), ar_ex.point(G.mpq(0))]]*2,
                                     [ar_ex.point(G.mpq(1)), ar_ex.point(G.mpq(0))], 320)
            tiny_val = G.mpq(1, 1 << 600000000)
            tiny_m = [[ar_ex.point(-tiny_val)], [ar_ex.point(tiny_val)]]
            with self.assertRaises(ce.Unavailable):
                ce.solve_enclosure_batch(tiny_m, [ar_ex.point(G.mpq(1))], 320)
        self.assertEqual(len(created), 3)
        self.assertTrue(all(len(d) == 0 for d in created))
        with ref_down as active_ok:
            ref_val = G.mpfr(G.mpq(1, 3))
        self.assertEqual(_mpfr_key(ar_trap.point(G.mpq(1, 3))[0]), _mpfr_key(ref_val))
        self.assertEqual(ar_trap.down.inexact, active_ok.inexact)

        polls = [0]

        def cancel_mid():
            polls[0] += 1
            return polls[0] > 10

        with self.assertRaises(CancelledError):
            K.solve_enclosure(matrix, rhs, precision=320, cancelled=cancel_mid)

        # Negative control: live context mutation disqualifies compiled _enclosure_plain.
        ar_mut = K.Arithmetic(320)
        self.assertTrue(K._enclosure_plain(ar_mut))
        ar_mut.down.precision = 200
        self.assertFalse(K._enclosure_plain(ar_mut))

        # Exceptional flag underflow still traps via Python fallback rather than returning bogus values.
        tiny_q = G.mpq(1, 1 << 600000000)
        with self.assertRaises(G.UnderflowResultError):
            K.solve_enclosure([[-tiny_q], [tiny_q]], [G.mpq(1)], precision=320)

        # Standalone approximate_inverse preserves exact rc and signed zeros.
        ar = K.Arithmetic(320)
        gram = [[ar.point(v) for v in row] for row in ([G.mpq(10), G.mpq(-1, 3)], [G.mpq(-1, 3), G.mpq(8)])]
        inv_c = K.approximate_inverse(gram, ar)
        with mock.patch.object(K, '_h3_module', return_value=None):
            inv_p = K.approximate_inverse(gram, ar)
        for rc_row, rp_row in zip(inv_c, inv_p, strict=True):
            for vc, vp in zip(rc_row, rp_row, strict=True):
                self.assertEqual(_mpfr_key(vc), _mpfr_key(vp))

    def test_startup_import_is_lazy_and_python_exact_backend_dec_parity(self):
        # Importing heat inner-loop modules must not eagerly import numba or compile H3/enclosure helpers.
        tec_src = str(Path(FKO.__file__).resolve().parents[4])
        shr_src = str(Path(sys.modules['atlas_shared'].__file__).resolve().parents[1])
        probe = (
            f'import sys; sys.path[:0] = [{tec_src!r}, {shr_src!r}]; '
            'from atlas_tectonics._private.integration.heat import functionals_kernel_owned; '
            'print(int("numba" in sys.modules), int("private_heat_compiled_dot_r1" in sys.modules), '
            'int("atlas_tectonics._private.integration.heat.compiled_enclosure" in sys.modules))'
        )
        child = subprocess.run([sys.executable, '-I', '-B', '-c', probe],
                               capture_output=True, text=True, check=True)
        self.assertEqual(child.stdout.strip(), '0 0 0')

        # Under ATLAS_EXACT_ARITHMETIC=python, dec() matches Decimal integer division bit-for-bit.
        py_probe = (
            'from decimal import Context, Decimal, ROUND_HALF_EVEN; '
            'from fractions import Fraction; '
            'from atlas_tectonics._private.integration.heat import rational_decimal_kernel as RDK; '
            'ctx = Context(prec=80, rounding=ROUND_HALF_EVEN); '
            'q = Fraction(-13, 10**60 + 7); '
            'assert RDK._library() is None; '
            'assert RDK.dec(q, context=ctx).as_tuple() == ctx.divide(Decimal(q.numerator), Decimal(q.denominator)).as_tuple()'
        )
        py_env = dict(os.environ, ATLAS_EXACT_ARITHMETIC='python',
                      PYTHONPATH=os.pathsep.join((tec_src, shr_src)))
        subprocess.run([sys.executable, '-B', '-c', py_probe], env=py_env, check=True)
        self.assertTrue(hasattr(FKO, '_face'))


if __name__ == '__main__':
    unittest.main()
