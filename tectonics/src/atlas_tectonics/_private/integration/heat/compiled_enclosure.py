"""Compiled interval Gram, approximate inverse, enclosure tail and matvec for certification_kernel.

Loaded lazily only after compiled_dot (H3) has bound and verified the runtime
MPFR DLL layout. Reuses the already-loaded libmpfr-6.dll handle without
reloading or recompiling compiled_dot._COMPILED. Preserves bit-for-bit equality
with certification_kernel.approximate_inverse, solve_enclosure and
physical_bounds (values, signed zeros, ternary rc values, traps and Unresolved
statuses), falling back on Unavailable whenever any input, setting or
exceptional flag differs.
"""
import ctypes
import sys

from atlas_shared.exact.exact_arithmetic import mpfr_key
import gmpy2 as G
import numpy as np
from llvmlite import ir
from numba import njit, types
from numba.extending import intrinsic

_P, _I, _UL = ctypes.c_int64, ctypes.c_int, ctypes.c_ulong
_H3 = sys.modules.get('private_heat_compiled_dot_r1')
if _H3 is None:
    raise ImportError('private_heat_compiled_dot_r1 must be loaded before compiled_enclosure')
_MPFR = _H3._MPFR
MPFR_OFFSET = _H3.MPFR_OFFSET
RC_FROM_MPFR = _H3.RC_FROM_MPFR
EXP_BAND = _H3.EXP_BAND
FLAGS_ALL = _H3.FLAGS_ALL
FLAGS_BAD = _H3.FLAGS_BAD
RNDD, RNDU = _H3.RNDD, _H3.RNDU
Unavailable = _H3.Unavailable
_extract_matrix = _H3._addresses

RNDN = 0


def _bind(name, restype, argtypes):
    fn = getattr(_MPFR, name)
    fn.restype, fn.argtypes = restype, argtypes
    return fn


try:
    mpfr_zero_p = _bind('mpfr_zero_p', _I, [_P])
    mpfr_number_p = _bind('mpfr_number_p', _I, [_P])
    mpfr_signbit = _bind('mpfr_signbit', _I, [_P])
    mpfr_set_zero = _bind('mpfr_set_zero', None, [_P, _I])
    mpfr_set_ui = _bind('mpfr_set_ui', _I, [_P, _UL, _I])
    mpfr_mul = _bind('mpfr_mul', _I, [_P, _P, _P, _I])
    mpfr_div = _bind('mpfr_div', _I, [_P, _P, _P, _I])
    mpfr_div_ui = _bind('mpfr_div_ui', _I, [_P, _P, _UL, _I])
    mpfr_add = _bind('mpfr_add', _I, [_P, _P, _P, _I])
    mpfr_sub = _bind('mpfr_sub', _I, [_P, _P, _P, _I])
    mpfr_set = _bind('mpfr_set', _I, [_P, _P, _I])
    mpfr_abs = _bind('mpfr_abs', _I, [_P, _P, _I])
    mpfr_cmpabs = _bind('mpfr_cmpabs', _I, [_P, _P])
    mpfr_less_p = _bind('mpfr_less_p', _I, [_P, _P])
    mpfr_greater_p = _bind('mpfr_greater_p', _I, [_P, _P])
    mpfr_lessequal_p = _bind('mpfr_lessequal_p', _I, [_P, _P])
    mpfr_regular_p = _bind('mpfr_regular_p', _I, [_P])
    mpfr_sgn = _bind('mpfr_sgn', _I, [_P])
    mpfr_get_exp = _bind('mpfr_get_exp', ctypes.c_long, [_P])
    mpfr_flags_save = _bind('mpfr_flags_save', ctypes.c_uint, [])
    mpfr_flags_clear = _bind('mpfr_flags_clear', None, [ctypes.c_uint])
    mpfr_flags_restore = _bind('mpfr_flags_restore', None, [ctypes.c_uint, ctypes.c_uint])
except (OSError, AttributeError) as error:
    raise ImportError('MPFR entry points unavailable: %s' % error) from error


@intrinsic
def _store_i32(typingctx, address, value):
    sig = types.void(types.int64, types.int32)

    def codegen(context, builder, signature, args):
        builder.store(args[1], builder.inttoptr(args[0], ir.IntType(32).as_pointer()))
        return context.get_dummy_value()
    return sig, codegen


@njit(nogil=True, fastmath=False, cache=False)
def _four(tmp, a0, a1, b0, b1):
    mpfr_mul(tmp[0], a0, b0, RNDD)
    mpfr_mul(tmp[1], a0, b1, RNDD)
    mpfr_mul(tmp[2], a1, b0, RNDD)
    mpfr_mul(tmp[3], a1, b1, RNDD)
    m = tmp[0]
    if mpfr_less_p(tmp[1], m) != 0:
        m = tmp[1]
    if mpfr_less_p(tmp[2], m) != 0:
        m = tmp[2]
    if mpfr_less_p(tmp[3], m) != 0:
        m = tmp[3]
    mpfr_mul(tmp[4], a0, b0, RNDU)
    mpfr_mul(tmp[5], a0, b1, RNDU)
    mpfr_mul(tmp[6], a1, b0, RNDU)
    mpfr_mul(tmp[7], a1, b1, RNDU)
    M = tmp[4]
    if mpfr_greater_p(tmp[5], M) != 0:
        M = tmp[5]
    if mpfr_greater_p(tmp[6], M) != 0:
        M = tmp[6]
    if mpfr_greater_p(tmp[7], M) != 0:
        M = tmp[7]
    return m, M


@njit(nogil=True, fastmath=False, cache=False)
def _product(tmp, ca, cb, a0, a1, b0, b1):
    if (mpfr_number_p(a0) and mpfr_number_p(a1) and mpfr_number_p(b0) and mpfr_number_p(b1)
            and ((mpfr_zero_p(a0) and mpfr_zero_p(a1)) or (mpfr_zero_p(b0) and mpfr_zero_p(b1)))):
        sign = -1 if bool(mpfr_signbit(a0)) != bool(mpfr_signbit(b0)) else 1
        mpfr_set_zero(tmp[0], sign)
        mpfr_set_zero(tmp[4], sign)
        return tmp[0], tmp[4]
    if ca == 0 or cb == 0:
        return _four(tmp, a0, a1, b0, b1)
    if ca == 1:
        if cb == 1:
            lx, ly, hx, hy = a0, b0, a1, b1
        elif cb == 2:
            lx, ly, hx, hy = a1, b0, a0, b1
        else:
            lx, ly, hx, hy = a1, b0, a1, b1
    elif ca == 2:
        if cb == 1:
            lx, ly, hx, hy = a0, b1, a1, b0
        elif cb == 2:
            lx, ly, hx, hy = a1, b1, a0, b0
        else:
            lx, ly, hx, hy = a0, b1, a0, b0
    else:
        if cb == 1:
            lx, ly, hx, hy = a0, b1, a1, b1
        elif cb == 2:
            lx, ly, hx, hy = a1, b0, a0, b0
        else:
            mpfr_mul(tmp[0], a0, b1, RNDD)
            mpfr_mul(tmp[1], a1, b0, RNDD)
            m = tmp[0]
            if mpfr_less_p(tmp[1], m) != 0:
                m = tmp[1]
            mpfr_mul(tmp[4], a0, b0, RNDU)
            mpfr_mul(tmp[5], a1, b1, RNDU)
            M = tmp[4]
            if mpfr_greater_p(tmp[5], M) != 0:
                M = tmp[5]
            return m, M
    mpfr_mul(tmp[0], lx, ly, RNDD)
    mpfr_mul(tmp[4], hx, hy, RNDU)
    return tmp[0], tmp[4]


@njit(nogil=True, fastmath=False, cache=False)
def _mul_point_interval(tmp, x, y0, y1, y_cls):
    if (mpfr_number_p(x) and mpfr_number_p(y0) and mpfr_number_p(y1)
            and (mpfr_zero_p(x) or (mpfr_zero_p(y0) and mpfr_zero_p(y1)))):
        sign = -1 if bool(mpfr_signbit(x)) != bool(mpfr_signbit(y0)) else 1
        mpfr_set_zero(tmp[0], sign)
        mpfr_set_zero(tmp[4], sign)
        return tmp[0], tmp[4]
    if y_cls != 0 and y_cls != 4 and mpfr_regular_p(x) != 0:
        ex = mpfr_get_exp(x)
        if -EXP_BAND < ex < EXP_BAND:
            if mpfr_sgn(x) > 0:
                mpfr_mul(tmp[0], x, y0, RNDD)
                mpfr_mul(tmp[4], x, y1, RNDU)
            else:
                mpfr_mul(tmp[0], x, y1, RNDD)
                mpfr_mul(tmp[4], x, y0, RNDU)
            return tmp[0], tmp[4]
    # Point interval has equal endpoints, so (x, y0) and (x, y1) determine min/max and -0/+0 order.
    mpfr_mul(tmp[0], x, y0, RNDD)
    mpfr_mul(tmp[1], x, y1, RNDD)
    m = tmp[1] if mpfr_less_p(tmp[1], tmp[0]) != 0 else tmp[0]
    mpfr_mul(tmp[4], x, y0, RNDU)
    mpfr_mul(tmp[5], x, y1, RNDU)
    M = tmp[5] if mpfr_greater_p(tmp[5], tmp[4]) != 0 else tmp[4]
    return m, M


@njit(nogil=True, fastmath=False, cache=False)
def _classes_sym(lo, hi):
    """0 = four-corner; 1 = >0; 2 = <0; 3 = mixed (lo<0<hi); 4 = exact (+0, +0)."""
    n, length = lo.shape
    out = np.zeros((n, length), dtype=np.int8)
    row_sym = np.ones(n, dtype=np.bool_)
    for i in range(n):
        for t in range(length):
            a0 = lo[i, t]
            a1 = hi[i, t]
            if mpfr_regular_p(a0) == 0 or mpfr_regular_p(a1) == 0:
                if (mpfr_zero_p(a0) != 0 and mpfr_zero_p(a1) != 0
                        and mpfr_signbit(a0) == 0 and mpfr_signbit(a1) == 0):
                    out[i, t] = 4
                else:
                    row_sym[i] = False
                continue
            e0 = mpfr_get_exp(a0)
            e1 = mpfr_get_exp(a1)
            if e0 >= EXP_BAND or e0 <= -EXP_BAND or e1 >= EXP_BAND or e1 <= -EXP_BAND:
                row_sym[i] = False
                continue
            if mpfr_lessequal_p(a0, a1) == 0:
                row_sym[i] = False
                continue
            if mpfr_sgn(a0) > 0:
                out[i, t] = 1
            elif mpfr_sgn(a1) < 0:
                out[i, t] = 2
            else:
                out[i, t] = 3
    return out, row_sym


@njit(nogil=True, fastmath=False, cache=False)
def _gram_dots(x_lo, x_hi, x_cls, row_sym, out_lo, out_hi, rcs_lo, rcs_hi, tmp, n, store_rc):
    """Symmetric Gram matrix of rows x_lo/x_hi; skips exact (+0,+0) adds to finite nonzero accumulators."""
    length = x_lo.shape[1]
    for i in range(n):
        for j in range(n):
            k = i*n+j
            acc_lo = out_lo[k]
            acc_hi = out_hi[k]
            if j < i and row_sym[i] and row_sym[j]:
                source = j*n+i
                mpfr_set(acc_lo, out_lo[source], RNDD)
                mpfr_set(acc_hi, out_hi[source], RNDU)
                rcs_lo[k] = rcs_lo[source]
                rcs_hi[k] = rcs_hi[source]
            else:
                mpfr_set_zero(acc_lo, 1)
                mpfr_set_zero(acc_hi, 1)
                rl = np.int32(0)
                rh = np.int32(0)
                for t in range(length):
                    ca = x_cls[i, t]
                    cb = x_cls[j, t]
                    a0 = x_lo[i, t]
                    b0 = x_lo[j, t]
                    if (ca == 4 or cb == 4) and ca != 0 and cb != 0:
                        if mpfr_regular_p(acc_lo) != 0 and mpfr_regular_p(acc_hi) != 0:
                            rl = np.int32(0)
                            rh = np.int32(0)
                            continue
                        sign = -1 if bool(mpfr_signbit(a0)) != bool(mpfr_signbit(b0)) else 1
                        mpfr_set_zero(tmp[0], sign)
                        mpfr_set_zero(tmp[4], sign)
                        m, M = tmp[0], tmp[4]
                    else:
                        m, M = _product(tmp, ca, cb, a0, x_hi[i, t], b0, x_hi[j, t])
                    rl = np.int32(mpfr_add(acc_lo, acc_lo, m, RNDD))
                    rh = np.int32(mpfr_add(acc_hi, acc_hi, M, RNDU))
                rcs_lo[k] = rl
                rcs_hi[k] = rh
            if store_rc:
                _store_i32(acc_lo+RC_FROM_MPFR, rcs_lo[k])
                _store_i32(acc_hi+RC_FROM_MPFR, rcs_hi[k])
    return mpfr_flags_save()


@njit(nogil=True, fastmath=False, cache=False)
def _approx_inv_c(a_lo, a_hi, a_work, r_out, rcs_r, perm, tmp, n, store_rc):
    """Gauss-Jordan inverse on midpoints. Returns 0, -1 (bad flags), -2 (zero pivot)."""
    for i in range(n):
        perm[i] = i
        base = i*n
        for j in range(n):
            k = base+j
            mpfr_add(tmp[0], a_lo[k], a_hi[k], RNDN)
            mpfr_div_ui(a_work[k], tmp[0], 2, RNDN)
            mpfr_set_ui(r_out[k], 1 if i == j else 0, RNDN)
            rcs_r[k] = np.int32(0)
    if mpfr_flags_save() & FLAGS_BAD:
        return -1
    for j in range(n):
        best_i = j
        best_p = a_work[perm[j]*n+j]
        if mpfr_number_p(best_p) == 0:
            return -1
        for i in range(j+1, n):
            p = a_work[perm[i]*n+j]
            if mpfr_number_p(p) == 0:
                return -1
            if mpfr_cmpabs(p, best_p) > 0:
                best_i = i
                best_p = p
        if mpfr_flags_save() & FLAGS_BAD:
            return -1
        if mpfr_zero_p(best_p) != 0:
            return -2
        if best_i != j:
            t_perm = perm[j]
            perm[j] = perm[best_i]
            perm[best_i] = t_perm
        rj = perm[j]
        rjb = rj*n
        pivot = a_work[rjb+j]
        for k in range(j+1, n):
            mpfr_div(a_work[rjb+k], a_work[rjb+k], pivot, RNDN)
        for c in range(n):
            idx = rjb+c
            rcs_r[idx] = np.int32(mpfr_div(r_out[idx], r_out[idx], pivot, RNDN))
        for i in range(n):
            if i == j:
                continue
            ri = perm[i]
            rib = ri*n
            factor = a_work[rib+j]
            for k in range(j+1, n):
                mpfr_mul(tmp[0], factor, a_work[rjb+k], RNDN)
                mpfr_sub(a_work[rib+k], a_work[rib+k], tmp[0], RNDN)
            for c in range(n):
                mpfr_mul(tmp[0], factor, r_out[rjb+c], RNDN)
                idx = rib+c
                rcs_r[idx] = np.int32(mpfr_sub(r_out[idx], r_out[idx], tmp[0], RNDN))
        if mpfr_flags_save() & FLAGS_BAD:
            return -1
    if store_rc:
        for i in range(n):
            rib = perm[i]*n
            for c in range(n):
                idx = rib+c
                _store_i32(r_out[idx]+RC_FROM_MPFR, rcs_r[idx])
    return 0


@njit(nogil=True, fastmath=False, cache=False)
def _enclosure_tail(a_lo, a_hi, a_cls, r_out, r_cls, perm, b_lo, b_hi,
                    mids, xhat, xhat_cls, res_lo, res_hi, out_blo, out_bhi, rho_out, rad_out, tmp, n):
    """xhat, rho, residual, eta, radius and dual bounds in Python solve_enclosure order.

    Returns 0 on success, -1 on exceptional MPFR flags, -3 if rho >= 1, -4 if radius nonfinite.
    """
    for j in range(n):
        mpfr_add(tmp[0], b_lo[j], b_hi[j], RNDN)
        mpfr_div_ui(mids[j], tmp[0], 2, RNDN)
    for i in range(n):
        ri = perm[i]*n
        xi = xhat[i]
        mpfr_set_zero(xi, 1)
        for j in range(n):
            mpfr_mul(tmp[0], r_out[ri+j], mids[j], RNDN)
            mpfr_add(xi, xi, tmp[0], RNDN)
    if mpfr_flags_save() & FLAGS_BAD:
        return -1

    # Classify permuted r_out entries once (n*n checks instead of n*n*n inside rho loop).
    for i in range(n):
        ri = perm[i]*n
        for t in range(n):
            rv = r_out[ri+t]
            if mpfr_regular_p(rv) == 0:
                r_cls[i, t] = 4 if (mpfr_zero_p(rv) != 0 and mpfr_signbit(rv) == 0) else 0
            else:
                ex = mpfr_get_exp(rv)
                if -EXP_BAND < ex < EXP_BAND:
                    r_cls[i, t] = 1 if mpfr_sgn(rv) > 0 else 2
                else:
                    r_cls[i, t] = 0

    mpfr_set_zero(rho_out, 1)
    rho_rc = np.int32(0)
    acc_lo = tmp[8]
    acc_hi = tmp[9]
    total = tmp[10]
    for i in range(n):
        ri = perm[i]*n
        mpfr_set_zero(total, 1)
        total_rc = np.int32(0)
        for j in range(n):
            mpfr_set_zero(acc_lo, 1)
            mpfr_set_zero(acc_hi, 1)
            for t in range(n):
                aij = t*n+j
                rc_val = r_cls[i, t]
                ac_val = a_cls[t, j]
                rv = r_out[ri+t]
                a0 = a_lo[aij]
                a1 = a_hi[aij]
                if rc_val != 0 and ac_val != 0:
                    if rc_val == 4 or ac_val == 4:
                        if mpfr_regular_p(acc_lo) != 0 and mpfr_regular_p(acc_hi) != 0:
                            continue
                        sign = -1 if bool(mpfr_signbit(rv)) != bool(mpfr_signbit(a0)) else 1
                        mpfr_set_zero(tmp[0], sign)
                        mpfr_set_zero(tmp[4], sign)
                        m, M = tmp[0], tmp[4]
                    elif rc_val == 1:
                        mpfr_mul(tmp[0], rv, a0, RNDD)
                        mpfr_mul(tmp[4], rv, a1, RNDU)
                        m, M = tmp[0], tmp[4]
                    else:
                        mpfr_mul(tmp[0], rv, a1, RNDD)
                        mpfr_mul(tmp[4], rv, a0, RNDU)
                        m, M = tmp[0], tmp[4]
                else:
                    m, M = _mul_point_interval(tmp, rv, a0, a1, ac_val)
                mpfr_add(acc_lo, acc_lo, m, RNDD)
                mpfr_add(acc_hi, acc_hi, M, RNDU)
            mpfr_set_ui(tmp[0], 1 if i == j else 0, RNDN)
            mpfr_sub(tmp[1], tmp[0], acc_hi, RNDD)
            mpfr_sub(tmp[2], tmp[0], acc_lo, RNDU)
            mpfr_abs(tmp[3], tmp[1], RNDU)
            mpfr_abs(tmp[4], tmp[2], RNDU)
            am = tmp[4] if mpfr_greater_p(tmp[4], tmp[3]) != 0 else tmp[3]
            total_rc = np.int32(mpfr_add(total, total, am, RNDU))
        if mpfr_flags_save() & FLAGS_BAD:
            return -1
        if mpfr_greater_p(total, rho_out) != 0:
            mpfr_set(rho_out, total, RNDU)
            rho_rc = total_rc
    mpfr_set_ui(tmp[0], 1, RNDN)
    if mpfr_number_p(rho_out) == 0 or mpfr_lessequal_p(tmp[0], rho_out) != 0:
        _store_i32(rho_out+RC_FROM_MPFR, rho_rc)
        return -3

    for t in range(n):
        xv = xhat[t]
        if mpfr_regular_p(xv) == 0:
            xhat_cls[t] = 4 if (mpfr_zero_p(xv) != 0 and mpfr_signbit(xv) == 0) else 0
        else:
            ex = mpfr_get_exp(xv)
            if -EXP_BAND < ex < EXP_BAND:
                xhat_cls[t] = 1 if mpfr_sgn(xv) > 0 else 2
            else:
                xhat_cls[t] = 0

    for i in range(n):
        mpfr_set_zero(acc_lo, 1)
        mpfr_set_zero(acc_hi, 1)
        row_base = i*n
        for t in range(n):
            ait = row_base+t
            xc = xhat_cls[t]
            ac = a_cls[i, t]
            xv = xhat[t]
            a0 = a_lo[ait]
            a1 = a_hi[ait]
            if xc != 0 and ac != 0 and xc != 4 and ac != 4:
                if xc == 1:
                    mpfr_mul(tmp[0], xv, a0, RNDD)
                    mpfr_mul(tmp[4], xv, a1, RNDU)
                else:
                    mpfr_mul(tmp[0], xv, a1, RNDD)
                    mpfr_mul(tmp[4], xv, a0, RNDU)
                m, M = tmp[0], tmp[4]
            else:
                m, M = _mul_point_interval(tmp, xv, a0, a1, ac)
            mpfr_add(acc_lo, acc_lo, m, RNDD)
            mpfr_add(acc_hi, acc_hi, M, RNDU)
        mpfr_sub(res_lo[i], b_lo[i], acc_hi, RNDD)
        mpfr_sub(res_hi[i], b_hi[i], acc_lo, RNDU)

    eta = tmp[10]
    for i in range(n):
        ri = perm[i]*n
        mpfr_set_zero(acc_lo, 1)
        mpfr_set_zero(acc_hi, 1)
        for t in range(n):
            m, M = _mul_point_interval(tmp, r_out[ri+t], res_lo[t], res_hi[t], 0)
            mpfr_add(acc_lo, acc_lo, m, RNDD)
            mpfr_add(acc_hi, acc_hi, M, RNDU)
        mpfr_abs(tmp[3], acc_lo, RNDU)
        mpfr_abs(tmp[4], acc_hi, RNDU)
        am = tmp[4] if mpfr_greater_p(tmp[4], tmp[3]) != 0 else tmp[3]
        if i == 0 or mpfr_greater_p(am, eta) != 0:
            mpfr_set(eta, am, RNDU)

    mpfr_set_ui(tmp[0], 1, RNDN)
    mpfr_sub(tmp[1], tmp[0], rho_out, RNDD)
    rad_rc = np.int32(mpfr_div(rad_out, eta, tmp[1], RNDU))
    if mpfr_flags_save() & FLAGS_BAD:
        return -1
    if mpfr_number_p(rad_out) == 0:
        return -4

    _store_i32(rho_out+RC_FROM_MPFR, rho_rc)
    _store_i32(rad_out+RC_FROM_MPFR, rad_rc)
    for i in range(n):
        blo_rc = np.int32(mpfr_sub(out_blo[i], xhat[i], rad_out, RNDD))
        bhi_rc = np.int32(mpfr_add(out_bhi[i], xhat[i], rad_out, RNDU))
        _store_i32(out_blo[i]+RC_FROM_MPFR, blo_rc)
        _store_i32(out_bhi[i]+RC_FROM_MPFR, bhi_rc)
    if mpfr_flags_save() & FLAGS_BAD:
        return -1
    return 0


@njit(nogil=True, fastmath=False, cache=False)
def _matvec_dots(m_lo, m_hi, m_cls, v_lo, v_hi, v_cls, out_lo, out_hi, tmp):
    """Interval matrix-vector product M @ v matching Arithmetic.dot on preclassified M."""
    nrows, length = m_lo.shape
    for i in range(nrows):
        acc_lo = out_lo[i]
        acc_hi = out_hi[i]
        mpfr_set_zero(acc_lo, 1)
        mpfr_set_zero(acc_hi, 1)
        rl = np.int32(0)
        rh = np.int32(0)
        for t in range(length):
            ca = m_cls[i, t]
            cb = v_cls[t]
            a0 = m_lo[i, t]
            b0 = v_lo[t]
            if (ca == 4 or cb == 4) and ca != 0 and cb != 0:
                if mpfr_regular_p(acc_lo) != 0 and mpfr_regular_p(acc_hi) != 0:
                    rl = np.int32(0)
                    rh = np.int32(0)
                    continue
                sign = -1 if bool(mpfr_signbit(a0)) != bool(mpfr_signbit(b0)) else 1
                mpfr_set_zero(tmp[0], sign)
                mpfr_set_zero(tmp[4], sign)
                m, M = tmp[0], tmp[4]
            else:
                m, M = _product(tmp, ca, cb, a0, m_hi[i, t], b0, v_hi[t])
            rl = np.int32(mpfr_add(acc_lo, acc_lo, m, RNDD))
            rh = np.int32(mpfr_add(acc_hi, acc_hi, M, RNDU))
        _store_i32(acc_lo+RC_FROM_MPFR, rl)
        _store_i32(acc_hi+RC_FROM_MPFR, rh)
    return mpfr_flags_save()


_COMPILED_ENCLOSURE = (
    _four, _product, _mul_point_interval, _classes_sym, _gram_dots, _approx_inv_c, _enclosure_tail, _matvec_dots
)


def _ptr_array(objs):
    arr = np.fromiter(map(id, objs), dtype=np.int64, count=len(objs))
    arr += MPFR_OFFSET
    return arr


def _new_enclosure_ws(precision, n):
    nn = n*n
    mpfr = G.mpfr
    a_lo_objs = [mpfr(0, precision) for _ in range(nn)]
    a_hi_objs = [mpfr(0, precision) for _ in range(nn)]
    a_work_objs = [mpfr(0, precision) for _ in range(nn)]
    r_objs = [mpfr(0, precision) for _ in range(nn)]
    pool_objs = [mpfr(0, precision) for _ in range(4*n+12)]
    pool_ptr = _ptr_array(pool_objs)
    a_lo_ptr = _ptr_array(a_lo_objs)
    a_hi_ptr = _ptr_array(a_hi_objs)
    return dict(
        keep=(a_lo_objs, a_hi_objs, a_work_objs, r_objs, pool_objs),
        a_lo_ptr=a_lo_ptr,
        a_hi_ptr=a_hi_ptr,
        a_lo_2d=a_lo_ptr.reshape((n, n)),
        a_hi_2d=a_hi_ptr.reshape((n, n)),
        a_work_ptr=_ptr_array(a_work_objs),
        r_ptr=_ptr_array(r_objs),
        mids_ptr=pool_ptr[:n],
        xhat_ptr=pool_ptr[n:2*n],
        res_lo_ptr=pool_ptr[2*n:3*n],
        res_hi_ptr=pool_ptr[3*n:4*n],
        tmp_ptr=pool_ptr[4*n:],
        rcs_lo=np.zeros(nn, dtype=np.int32),
        rcs_hi=np.zeros(nn, dtype=np.int32),
        rcs_r=np.zeros(nn, dtype=np.int32),
        perm=np.empty(n, dtype=np.int64),
        r_cls=np.empty((n, n), dtype=np.int8),
        xhat_cls=np.empty(n, dtype=np.int8),
    )


def solve_enclosure_batch(m_rows, b_list, precision, check=None):
    """Compiled symmetric Gram + Gauss-Jordan inverse + enclosure tail for plain Arithmetic.

    Returns ``(0, bounds, rho, radius, (m_lo, m_hi, m_cls_rowmajor))`` or
    ``(status, None, None, None, None)`` for expected Unresolved statuses
    (-2 zero pivot, -3 rho >= 1, -4 nonfinite radius). Raises Unavailable cleanly
    if fallback is required.
    """
    n_obs = len(m_rows)
    n = len(b_list)
    if not n_obs or not n:
        raise Unavailable('empty enclosure batch')
    keep = []
    b_lo_2d, b_hi_2d = _extract_matrix((b_list,), n, keep)
    b_lo_ptr, b_hi_ptr = b_lo_2d[0], b_hi_2d[0]
    m_lo, m_hi = _extract_matrix(m_rows, n, keep)
    col_lo = np.ascontiguousarray(m_lo.T)
    col_hi = np.ascontiguousarray(m_hi.T)
    mpfr = G.mpfr
    b_lo_objs = [mpfr(0, precision) for _ in range(n)]
    b_hi_objs = [mpfr(0, precision) for _ in range(n)]
    rho_obj = mpfr(0, precision)
    rad_obj = mpfr(0, precision)
    out_blo_ptr = _ptr_array(b_lo_objs)
    out_bhi_ptr = _ptr_array(b_hi_objs)
    rho_ptr = np.int64(id(rho_obj)+MPFR_OFFSET)
    rad_ptr = np.int64(id(rad_obj)+MPFR_OFFSET)

    ws = _new_enclosure_ws(precision, n)
    ok = False
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    try:
        m_cls_cols, row_sym = _classes_sym(col_lo, col_hi)
        flags = _gram_dots(col_lo, col_hi, m_cls_cols, row_sym,
                           ws['a_lo_ptr'], ws['a_hi_ptr'], ws['rcs_lo'], ws['rcs_hi'],
                           ws['tmp_ptr'], n, 0)
        if flags & FLAGS_BAD:
            raise Unavailable('exceptional MPFR flag %d' % flags)
        if check is not None:
            check('approximate-inverse-pivot')
        inv_status = _approx_inv_c(ws['a_lo_ptr'], ws['a_hi_ptr'], ws['a_work_ptr'],
                                   ws['r_ptr'], ws['rcs_r'], ws['perm'], ws['tmp_ptr'], n, 0)
        if inv_status == -1:
            raise Unavailable('exceptional MPFR flag in approximate_inverse')
        if inv_status == -2:
            return -2, None, None, None, None
        a_cls, _ = _classes_sym(ws['a_lo_2d'], ws['a_hi_2d'])
        tail_status = _enclosure_tail(
            ws['a_lo_ptr'], ws['a_hi_ptr'], a_cls, ws['r_ptr'], ws['r_cls'], ws['perm'],
            b_lo_ptr, b_hi_ptr, ws['mids_ptr'], ws['xhat_ptr'], ws['xhat_cls'],
            ws['res_lo_ptr'], ws['res_hi_ptr'], out_blo_ptr, out_bhi_ptr,
            rho_ptr, rad_ptr, ws['tmp_ptr'], n,
        )
        if tail_status == -1:
            raise Unavailable('exceptional MPFR flag in enclosure tail')
        if tail_status != 0:
            return tail_status, None, None, None, None
        ok = True
    finally:
        mpfr_flags_restore(saved, FLAGS_ALL)
        ws.clear()
        keep.clear()
        if not ok:
            b_lo_objs.clear()
            b_hi_objs.clear()
    m_cls_rows = np.ascontiguousarray(m_cls_cols.T)
    return 0, list(zip(b_lo_objs, b_hi_objs, strict=True)), rho_obj, rad_obj, (m_lo, m_hi, m_cls_rows)


def matvec_dots(m_rows, m_lo, m_hi, m_cls, vec, precision):
    """Compute [dot(row, vec) for row in m_rows] reusing pre-extracted m_lo/m_hi/m_cls."""
    nrows, ncols = m_lo.shape
    if len(m_rows) != nrows or len(vec) != ncols or not nrows or not ncols:
        raise Unavailable('shape mismatch in matvec_dots')
    keep = [pair for row in m_rows for pair in row]
    v_lo_2d, v_hi_2d = _extract_matrix((vec,), ncols, keep)
    mpfr = G.mpfr
    out_lo_objs = [mpfr(0, precision) for _ in range(nrows)]
    out_hi_objs = [mpfr(0, precision) for _ in range(nrows)]
    tmp_objs = [mpfr(0, precision) for _ in range(8)]
    out_lo_ptr = _ptr_array(out_lo_objs)
    out_hi_ptr = _ptr_array(out_hi_objs)
    tmp_ptr = _ptr_array(tmp_objs)
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    try:
        v_cls_2d, _ = _classes_sym(v_lo_2d, v_hi_2d)
        flags = _matvec_dots(m_lo, m_hi, m_cls, v_lo_2d[0], v_hi_2d[0], v_cls_2d[0], out_lo_ptr, out_hi_ptr, tmp_ptr)
        if flags & FLAGS_BAD:
            raise Unavailable('exceptional MPFR flag %d' % flags)
    finally:
        mpfr_flags_restore(saved, FLAGS_ALL)
        keep.clear()
    return list(zip(out_lo_objs, out_hi_objs, strict=True))


def approximate_inverse_batch(a_rows, precision):
    """Compiled Gauss-Jordan midpoint inverse of square interval matrix ``a_rows``."""
    n = len(a_rows)
    if not n:
        raise Unavailable('empty matrix')
    keep = []
    a_lo_2d, a_hi_2d = _extract_matrix(a_rows, n, keep)
    a_lo_ptr = a_lo_2d.ravel()
    a_hi_ptr = a_hi_2d.ravel()
    nn = n*n
    mpfr = G.mpfr
    a_work_objs = [mpfr(0, precision) for _ in range(nn)]
    r_objs = [mpfr(0, precision) for _ in range(nn)]
    tmp_objs = [mpfr(0, precision) for _ in range(4)]
    a_work_ptr = _ptr_array(a_work_objs)
    r_ptr = _ptr_array(r_objs)
    tmp_ptr = _ptr_array(tmp_objs)
    rcs_r = np.zeros(nn, dtype=np.int32)
    perm = np.empty(n, dtype=np.int64)
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    try:
        status = _approx_inv_c(a_lo_ptr, a_hi_ptr, a_work_ptr, r_ptr, rcs_r, perm, tmp_ptr, n, 1)
        if status == -1:
            raise Unavailable('exceptional MPFR flag in approximate_inverse')
        if status == -2:
            return -2, None
    finally:
        mpfr_flags_restore(saved, FLAGS_ALL)
        keep.clear()
    return 0, [r_objs[int(perm[i])*n:int(perm[i])*n+n] for i in range(n)]


def _self_test():
    """Verify bit-for-bit equality (bits, rc, signed zero, Unresolved, Unavailable) at multiple precisions."""
    if (G.RoundToNearest, G.RoundUp, G.RoundDown) != (RNDN, RNDU, RNDD):
        return False
    traps = dict(trap_underflow=True, trap_overflow=True, trap_invalid=True, trap_divzero=True, trap_erange=True)

    def same_mpfr(a, b):
        return mpfr_key(a, include_rc=True) == mpfr_key(b, include_rc=True)

    def ref_dot(x, y, down, up, zero):
        lo = hi = zero
        for a, b in zip(x, y, strict=True):
            p0 = min(down.mul(u, v) for u in a for v in b)
            p1 = max(up.mul(u, v) for u in a for v in b)
            lo, hi = down.add(lo, p0), up.add(hi, p1)
        return lo, hi

    def ref_approx_inv(a, near, zero, one):
        n = len(a)
        rows = [[near.div(near.add(*v), 2) for v in row] + [one if i == j else zero for j in range(n)]
                for i, row in enumerate(a)]
        for j in range(n):
            idx = max(range(j, n), key=lambda i: near.abs(rows[i][j]))
            if not rows[idx][j]:
                return -2, None
            rows[j], rows[idx] = rows[idx], rows[j]
            piv = rows[j][j]
            rows[j][j+1:] = [near.div(v, piv) for v in rows[j][j+1:]]
            for i in range(n):
                if i != j:
                    val = rows[i][j]
                    rows[i][j+1:] = [near.sub(x, near.mul(val, y))
                                     for x, y in zip(rows[i][j+1:], rows[j][j+1:], strict=True)]
        return 0, [row[n:] for row in rows]

    def ref_solve(m_rows, b_list, down, up, near, zero, one):
        n = len(b_list)
        cols = list(zip(*m_rows, strict=True))
        a = [[ref_dot(x, y, down, up, zero) for y in cols] for x in cols]
        st, r = ref_approx_inv(a, near, zero, one)
        if st != 0:
            return st, None, None, None
        mids = [near.div(near.add(*bnd), 2) for bnd in b_list]
        xhat = []
        for row in r:
            v = zero
            for rv, mid in zip(row, mids, strict=True):
                v = near.add(v, near.mul(rv, mid))
            xhat.append(v)
        a_cols = list(zip(*a, strict=True))
        rho = zero
        for i, row in enumerate([(v, v) for v in r[row_i]] for row_i in range(n)):
            total = zero
            for j, col in enumerate(a_cols):
                eye = one if i == j else zero
                d0, d1 = ref_dot(row, col, down, up, zero)
                it0, it1 = down.sub(eye, d1), up.sub(eye, d0)
                total = up.add(total, max(up.abs(it0), up.abs(it1)))
            rho = max(rho, total)
        if not G.is_finite(rho) or rho >= one:
            return -3, None, None, None
        xv = [(x, x) for x in xhat]
        residual = []
        for row, v in zip(a, b_list, strict=True):
            d0, d1 = ref_dot(row, xv, down, up, zero)
            residual.append((down.sub(v[0], d1), up.sub(v[1], d0)))
        eta = max(max(up.abs(d0), up.abs(d1))
                  for row in [[(v, v) for v in rrow] for rrow in r]
                  for d0, d1 in (ref_dot(row, residual, down, up, zero),))
        rad = up.div(eta, down.sub(one, rho))
        if not G.is_finite(rad):
            return -4, None, None, None
        bounds = [(down.sub(x, rad), up.add(x, rad)) for x in xhat]
        return 0, bounds, rho, rad

    for prec in (53, 200):
        down = G.context(precision=prec, round=G.RoundDown, **traps)
        up = G.context(precision=prec, round=G.RoundUp, **traps)
        near = G.context(precision=prec, round=G.RoundToNearest, **traps)
        zero = G.mpfr(0, prec)
        negzero = near.minus(zero)
        one = G.mpfr(1, prec)
        def pt(p, q):
            return down.div(p, q), up.div(p, q)
        m_rows = [
            [(pt(7, 3)[0], pt(7, 3)[1]), (zero, zero), (down.div(-1, 5), up.div(1, 7))],
            [(zero, zero), (pt(-8, 3)[0], pt(-8, 3)[1]), (pt(1, 9)[0], pt(1, 9)[1])],
            [(negzero, zero), (pt(1, 5)[0], pt(1, 5)[1]), (pt(9, 4)[0], pt(9, 4)[1])],
            [(pt(1, 3)[0], pt(1, 3)[1]), (zero, zero), (pt(-1, 3)[0], pt(-1, 3)[1])],
        ]
        b_list = [pt(3, 5), (negzero, zero), pt(-2, 7)]
        got_s, got_b, got_rho, got_rad, m_meta = solve_enclosure_batch(m_rows, b_list, prec)
        ref_s, ref_b, ref_rho, ref_rad = ref_solve(m_rows, b_list, down, up, near, zero, one)
        if got_s != ref_s or not same_mpfr(got_rho, ref_rho) or not same_mpfr(got_rad, ref_rad):
            return False
        for (gl, gh), (rl, rh) in zip(got_b, ref_b, strict=True):
            if not (same_mpfr(gl, rl) and same_mpfr(gh, rh)):
                return False
        mv_got = matvec_dots(m_rows, m_meta[0], m_meta[1], m_meta[2], got_b, prec)
        mv_want = [ref_dot(row, got_b, down, up, zero) for row in m_rows]
        for (gl, gh), (rl, rh) in zip(mv_got, mv_want, strict=True):
            if not (same_mpfr(gl, rl) and same_mpfr(gh, rh)):
                return False
        cols_m = list(zip(*m_rows, strict=True))
        gram_ref = [[ref_dot(x, y, down, up, zero) for y in cols_m] for x in cols_m]
        inv_st, inv_got = approximate_inverse_batch(gram_ref, prec)
        ref_inv_st, inv_want = ref_approx_inv(gram_ref, near, zero, one)
        if inv_st != ref_inv_st:
            return False
        for grow, wrow in zip(inv_got, inv_want, strict=True):
            for gx, wx in zip(grow, wrow, strict=True):
                if not same_mpfr(gx, wx):
                    return False
        zero_col = [[(one, one), (zero, zero)], [(one, one), (zero, zero)]]
        if solve_enclosure_batch(zero_col, [(one, one), (zero, zero)], prec)[0] != -2:
            return False
        ill_m = [[(one, one), (one, one)], [(one, one), (down.sub(one, down.mul_2exp(1, -(prec//2-2))), one)]]
        if solve_enclosure_batch(ill_m, [(one, one), (one, one)], prec)[0] != -3:
            return False
        neg_one = (down.minus(one), up.minus(one))
        pos_one = (one, one)
        cancel_rows = [
            [pos_one, pos_one],
            [neg_one, pos_one],
            [(zero, zero), neg_one],
        ]
        cl, ch = _extract_matrix(cancel_rows, 2, [])
        col_l = np.ascontiguousarray(cl.T)
        col_h = np.ascontiguousarray(ch.T)
        al = [G.mpfr(0, prec) for _ in range(4)]
        ah = [G.mpfr(0, prec) for _ in range(4)]
        tt = [G.mpfr(0, prec) for _ in range(8)]
        rc_l, rc_h = np.zeros(4, dtype=np.int32), np.zeros(4, dtype=np.int32)
        c_cls, c_sym = _classes_sym(col_l, col_h)
        _gram_dots(col_l, col_h, c_cls, c_sym, _ptr_array(al), _ptr_array(ah), rc_l, rc_h, _ptr_array(tt), 2, 1)
        for i in range(2):
            for j in range(2):
                col_i = [row[i] for row in cancel_rows]
                col_j = [row[j] for row in cancel_rows]
                wl, wh = ref_dot(col_i, col_j, down, up, zero)
                if not (same_mpfr(al[i*2+j], wl) and same_mpfr(ah[i*2+j], wh)):
                    return False
        tiny = down.mul_2exp(1, -600000000)
        bad_m = [[(down.minus(tiny), one)], [(tiny, one)]]
        try:
            solve_enclosure_batch(bad_m, [(one, one)], prec)
        except Unavailable:
            pass
        else:
            return False
    return True


try:
    _passed = _self_test()
except ImportError:
    raise
except Exception as error:
    raise ImportError('compiled enclosure could not be built: %s: %s' % (type(error).__name__, error)) from error
if not _passed:
    raise ImportError('compiled enclosure self-test differs from reference')
for _fn in _COMPILED_ENCLOSURE:
    _fn.disable_compile()
