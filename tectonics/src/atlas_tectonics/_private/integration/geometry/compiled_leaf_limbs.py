"""Compiled 80-digit base-10^9 directed-rounding Decimal interval and jet kernels.

- Scalar record: int64[11] = [sign, exp, limb0..limb8], base 10^9 little-endian.
- Interval pair: int64[2, 11] = [lo_rec, hi_rec].
- Jet: int64[13, 2, 11] (ORDER = 12, N1 = 13).
- Status codes: OK (0), OVERFLOW (1), FALLBACK (2), BRANCH (3).

Optional external compiled route for J-3 leaf evaluation under moving_interface_moments.
"""
from __future__ import annotations

import contextlib
from decimal import Clamped, Context, Decimal, Overflow, ROUND_CEILING, ROUND_FLOOR, Subnormal
from fractions import Fraction
import math
import os
import numba
import numpy as np
from numba import njit

from atlas_tectonics._exact_runtime import selected as _EXACT_RUNTIME

B = 1000000000
NL = 9
W = 20
R = 2 + NL
PREC = 80
EMAX = 999999
EMIN = -999999
ETINY = EMIN - PREC + 1
ORDER = 12
N1 = ORDER + 1

OK, OVERFLOW, FALLBACK, BRANCH = 0, 1, 2, 3

POW10 = np.array([10 ** i for i in range(10)], dtype=np.int64)

_LO_CTX = Context(prec=PREC, rounding=ROUND_FLOOR)
_HI_CTX = Context(prec=PREC, rounding=ROUND_CEILING)
_DEFAULT_LO_TRAPS = dict(_LO_CTX.traps)
_DEFAULT_HI_TRAPS = dict(_HI_CTX.traps)

ZERO_LIMB = np.zeros(R, dtype=np.int64)
ZERO_PAIR = np.zeros((2, R), dtype=np.int64)
ZERO_JET = np.zeros((N1, 2, R), dtype=np.int64)

TWO_LIMB = np.zeros(R, dtype=np.int64)
TWO_LIMB[2] = 2

_LOG2_10_LO = 33219280
_LOG2_10_HI = 33219281
_LOG2_10_SCALE = 10000000

_GMP = _EXACT_RUNTIME.library()
_MPZ = _GMP.mpz if _GMP is not None else None
_T_DIVMOD = _GMP.t_divmod if _GMP is not None else None
_MPZ_10 = _MPZ(10) if _MPZ is not None else None
_POW10_MPZ = tuple(_MPZ(10 ** k) for k in range(513)) if _MPZ is not None else ()
_TEN79 = 10 ** 79
_TEN80 = 10 ** 80
_LOG10_2 = 0.3010299956639812


# ---- low-level digit/limb primitives ----

@njit(cache=True)
def _limbs_count(r):
    i = NL - 1
    while i >= 0 and r[2 + i] == 0:
        i -= 1
    return i + 1


@njit(cache=True)
def _nd(c, n):
    i = n - 1
    while i >= 0 and c[i] == 0:
        i -= 1
    if i < 0:
        return 0
    top = c[i]
    d = 0
    while top > 0:
        top //= 10
        d += 1
    return i * 9 + d


@njit(cache=True)
def _nd_from_limbs(r, nlimbs):
    if nlimbs == 0:
        return 0
    top = r[2 + nlimbs - 1]
    d = 0
    while top > 0:
        top //= 10
        d += 1
    return (nlimbs - 1) * 9 + d


@njit(cache=True)
def _shr10(c, n, d):
    """c //= 10**d in place across c[0:n]; True if a nonzero digit was dropped."""
    q, r = d // 9, d % 9
    sticky = False
    if q > 0:
        lim = q if q < n else n
        for i in range(lim):
            if c[i] != 0:
                sticky = True
        rem_n = n - q if n > q else 0
        for i in range(rem_n):
            c[i] = c[i + q]
        for i in range(rem_n, n):
            c[i] = 0
        n = rem_n
    if r > 0 and n > 0:
        div = POW10[r]
        rem = 0
        for i in range(n - 1, -1, -1):
            t = rem * B + c[i]
            c[i] = t // div
            rem = t % div
        if rem != 0:
            sticky = True
    return sticky


@njit(cache=True)
def _shl10(c, n, d):
    q, r = d // 9, d % 9
    if q > 0:
        for i in range(n - 1, -1, -1):
            c[i] = c[i - q] if i - q >= 0 else 0
    if r > 0:
        m = POW10[r]
        carry = 0
        for i in range(n):
            t = c[i] * m + carry
            c[i] = t % B
            carry = t // B


@njit(cache=True)
def _cmp_mag(a, b, n):
    for i in range(n - 1, -1, -1):
        if a[i] != b[i]:
            return 1 if a[i] > b[i] else -1
    return 0


@njit(cache=True)
def _add_mag(a, b, n):
    carry = 0
    for i in range(n):
        t = a[i] + b[i] + carry
        a[i] = t % B
        carry = t // B


@njit(cache=True)
def _sub_mag(a, b, n):
    """a -= b, assuming a >= b across n limbs."""
    borrow = 0
    for i in range(n):
        t = a[i] - b[i] - borrow
        if t < 0:
            t += B
            borrow = 1
        else:
            borrow = 0
        a[i] = t


@njit(cache=True)
def _iszero(x):
    for i in range(NL):
        if x[2 + i] != 0:
            return False
    return True


@njit(cache=True)
def _copy(dst, src):
    for i in range(R):
        dst[i] = src[i]


@njit(cache=True)
def _rec_eq(a, b):
    for i in range(R):
        if a[i] != b[i]:
            return False
    return True


@njit(cache=True)
def _neg_rec(dst, src):
    dst[0] = 1 - src[0]
    for i in range(1, R):
        dst[i] = src[i]


@njit(cache=True)
def _finish_sticky_n(c, nc, sign, exp, floor, sticky_in, out):
    i = nc - 1
    while i >= 0 and c[i] == 0:
        i -= 1
    nl = i + 1
    if nl == 0:
        if exp < ETINY or exp > EMAX:
            return FALLBACK
        out[0] = sign
        out[1] = exp
        for k in range(NL):
            out[2 + k] = 0
        return OK
    top = c[nl - 1]
    d_top = 0
    while top > 0:
        top //= 10
        d_top += 1
    nd = (nl - 1) * 9 + d_top
    if exp + nd - 1 > EMAX:
        return OVERFLOW
    if exp + nd - 1 < EMIN:
        return FALLBACK
    if nd > PREC:
        d = nd - PREC
        sticky = _shr10(c, nl, d) or sticky_in
        exp += d
        if sticky and ((sign == 1) == floor):
            carry = 1
            k = 0
            while carry:
                t = c[k] + 1
                c[k] = t % B
                carry = t // B
                k += 1
            if c[NL - 1] >= 100000000:
                _shr10(c, NL, 1)
                exp += 1
        if exp + PREC - 1 > EMAX:
            return OVERFLOW
        nl = NL
    out[0] = sign
    out[1] = exp
    lim = nl if nl < NL else NL
    for k in range(lim):
        out[2 + k] = c[k]
    for k in range(lim, NL):
        out[2 + k] = 0
    return OK


# ---- scalar operations ----

@njit(cache=True)
def neg(a, out):
    _neg_rec(out, a)
    return OK


@njit(cache=True)
def mul(a, b, floor, out, c):
    la = _limbs_count(a)
    lb = _limbs_count(b)
    if la == 0 or lb == 0:
        exp = a[1] + b[1]
        if exp < ETINY or exp > EMAX:
            return FALLBACK
        out[0] = a[0] ^ b[0]
        out[1] = exp
        for i in range(NL):
            out[2 + i] = 0
        return OK
    if la == 1 and lb == 1:
        p = a[2] * b[2]
        c[0] = p % B
        c[1] = p // B
        nc = 2 if c[1] > 0 else 1
        return _finish_sticky_n(c, nc, a[0] ^ b[0], a[1] + b[1], floor, False, out)
    nc = la + lb
    for i in range(nc):
        c[i] = 0
    for i in range(la):
        ai = a[2 + i]
        if ai == 0:
            continue
        carry = 0
        for j in range(lb):
            t = c[i + j] + ai * b[2 + j] + carry
            c[i + j] = t % B
            carry = t // B
        k = i + lb
        while carry:
            t = c[k] + carry
            c[k] = t % B
            carry = t // B
            k += 1
    return _finish_sticky_n(c, nc, a[0] ^ b[0], a[1] + b[1], floor, False, out)


@njit(cache=True)
def add(a, b, floor, out, c, t):
    la = _limbs_count(a)
    lb = _limbs_count(b)
    if la == 0 and lb == 0:
        s = a[0] if a[0] == b[0] else (1 if floor else 0)
        exp = a[1] if a[1] <= b[1] else b[1]
        if exp < ETINY or exp > EMAX:
            return FALLBACK
        out[0] = s
        out[1] = exp
        for i in range(NL):
            out[2 + i] = 0
        return OK
    if a[1] >= b[1]:
        L, S, lL, lS = a, b, la, lb
    else:
        L, S, lL, lS = b, a, lb, la
    sL, eL, sS, eS = L[0], L[1], S[0], S[1]
    if lS == 0:
        nL = _nd_from_limbs(L, lL)
        sh = eL - eS
        if sh > PREC - nL:
            sh = PREC - nL
        nc = (nL + sh + 8) // 9
        if nc < lL:
            nc = lL
        for i in range(lL):
            c[i] = L[2 + i]
        for i in range(lL, nc):
            c[i] = 0
        _shl10(c, nc, sh)
        return _finish_sticky_n(c, nc, sL, eL - sh, floor, False, out)
    if lL == 0:
        for i in range(lS):
            c[i] = S[2 + i]
        return _finish_sticky_n(c, lS, sS, eS, floor, False, out)
    nL = _nd_from_limbs(L, lL)
    nS = _nd_from_limbs(S, lS)
    if eS + nS <= eL + nL - 82:
        e2 = eL + nL - 83
        nc = 10
        for i in range(lL):
            c[i] = L[2 + i]
        for i in range(lL, nc):
            c[i] = 0
        t[0] = 1
        for i in range(1, nc):
            t[i] = 0
    else:
        e2 = eS
        sh = eL - e2
        nc = (nL + sh + 8) // 9 + 1
        if nc <= lS:
            nc = lS + 1
        if nc > W:
            nc = W
        for i in range(lL):
            c[i] = L[2 + i]
        for i in range(lL, nc):
            c[i] = 0
        for i in range(lS):
            t[i] = S[2 + i]
        for i in range(lS, nc):
            t[i] = 0
    if eL > e2:
        _shl10(c, nc, eL - e2)
    if sL == sS:
        _add_mag(c, t, nc)
        s = sL
    else:
        k = _cmp_mag(c, t, nc)
        if k == 0:
            if e2 < ETINY or e2 > EMAX:
                return FALLBACK
            out[0] = 1 if floor else 0
            out[1] = e2
            for i in range(NL):
                out[2 + i] = 0
            return OK
        elif k > 0:
            _sub_mag(c, t, nc)
            s = sL
        else:
            _sub_mag(t, c, nc)
            for i in range(nc):
                c[i] = t[i]
            s = sS
    return _finish_sticky_n(c, nc, s, e2, floor, False, out)


@njit(cache=True)
def sub(a, b, floor, out, c, t, nb):
    _neg_rec(nb, b)
    return add(a, nb, floor, out, c, t)


@njit(cache=True)
def cmp(a, b, wa, wb):
    """Numeric compare: -1, 0, 1 (signed zeros equal)."""
    if a[0] == b[0] and a[1] == b[1]:
        m = 0
        for i in range(NL - 1, -1, -1):
            if a[2 + i] != b[2 + i]:
                m = 1 if a[2 + i] > b[2 + i] else -1
                break
        return -m if a[0] == 1 else m
    la = _limbs_count(a)
    lb = _limbs_count(b)
    if la == 0 and lb == 0:
        return 0
    if la == 0:
        return -1 if b[0] == 0 else 1
    if lb == 0:
        return 1 if a[0] == 0 else -1
    if a[0] != b[0]:
        return -1 if a[0] == 1 else 1
    na = _nd_from_limbs(a, la)
    nb = _nd_from_limbs(b, lb)
    adja = a[1] + na - 1
    adjb = b[1] + nb - 1
    if adja != adjb:
        m = 1 if adja > adjb else -1
    else:
        for i in range(W):
            wa[i] = a[2 + i] if i < la else 0
            wb[i] = b[2 + i] if i < lb else 0
        if na < nb:
            _shl10(wa, W, nb - na)
        elif nb < na:
            _shl10(wb, W, na - nb)
        m = _cmp_mag(wa, wb, W)
    return -m if a[0] == 1 else m


@njit(cache=True)
def div(a, b, floor, out, u, v, c):
    """Exact 80-digit directed-rounding scalar division a / b."""
    la = _limbs_count(a)
    lb = _limbs_count(b)
    if lb == 0:
        return BRANCH
    sign = a[0] ^ b[0]
    ideal_exp = a[1] - b[1]
    if la == 0:
        if ideal_exp < ETINY or ideal_exp > EMAX:
            return FALLBACK
        out[0] = sign
        out[1] = ideal_exp
        for i in range(NL):
            out[2 + i] = 0
        return OK
    na = _nd_from_limbs(a, la)
    nb = _nd_from_limbs(b, lb)
    shift = nb - na + PREC + 1
    exp = ideal_exp - shift
    nu_max = (na + shift + 8) // 9
    for i in range(nu_max + 2):
        u[i] = 0
    for i in range(la):
        u[i] = a[2 + i]
    _shl10(u, nu_max, shift)
    nu = nu_max
    while nu > 0 and u[nu - 1] == 0:
        nu -= 1
    if lb == 1:
        v0 = b[2]
        rem = 0
        for i in range(nu - 1, -1, -1):
            t = rem * B + u[i]
            c[i] = t // v0
            rem = t % v0
        rem_nonzero = rem != 0
        nc = nu
    else:
        n = lb
        m = nu - n
        d = B // (b[2 + n - 1] + 1)
        if d > 1:
            carry = 0
            for i in range(n):
                t = b[2 + i] * d + carry
                v[i] = t % B
                carry = t // B
            carry = 0
            for i in range(nu):
                t = u[i] * d + carry
                u[i] = t % B
                carry = t // B
            u[nu] = carry
        else:
            for i in range(n):
                v[i] = b[2 + i]
            u[nu] = 0
        vn1 = v[n - 1]
        vn2 = v[n - 2]
        for j in range(m, -1, -1):
            t2 = u[j + n] * B + u[j + n - 1]
            qhat = t2 // vn1
            rhat = t2 - qhat * vn1
            if qhat >= B:
                qhat = B - 1
                rhat = t2 - qhat * vn1
            while rhat < B and qhat * vn2 > rhat * B + u[j + n - 2]:
                qhat -= 1
                rhat += vn1
            borrow = 0
            for i in range(n):
                p = qhat * v[i] + borrow
                p_lo = p % B
                p_hi = p // B
                diff = u[j + i] - p_lo
                if diff < 0:
                    u[j + i] = diff + B
                    borrow = p_hi + 1
                else:
                    u[j + i] = diff
                    borrow = p_hi
            diff = u[j + n] - borrow
            if diff < 0:
                qhat -= 1
                carry = 0
                for i in range(n):
                    t = u[j + i] + v[i] + carry
                    if t >= B:
                        u[j + i] = t - B
                        carry = 1
                    else:
                        u[j + i] = t
                        carry = 0
                u[j + n] = diff + carry
            else:
                u[j + n] = diff
            c[j] = qhat
        rem_nonzero = False
        for i in range(n):
            if u[i] != 0:
                rem_nonzero = True
                break
        nc = m + 1
    if not rem_nonzero:
        qz = 0
        max_qz = (ideal_exp - exp) // 9
        while qz < max_qz and qz < nc and c[qz] == 0:
            qz += 1
        if qz > 0:
            for i in range(nc - qz):
                c[i] = c[i + qz]
            for i in range(nc - qz, nc):
                c[i] = 0
            nc -= qz
            exp += 9 * qz
        if exp < ideal_exp and nc > 0:
            c0 = c[0]
            if c0 == 0:
                tz = 9
            else:
                tz = 0
                while c0 % 10 == 0:
                    c0 //= 10
                    tz += 1
            rem_exp = ideal_exp - exp
            d_strip = tz if tz < rem_exp else rem_exp
            if d_strip > 0:
                _shr10(c, nc, d_strip)
                exp += d_strip
    return _finish_sticky_n(c, nc, sign, exp, floor, rem_nonzero, out)


# ---- interval operations ----

@njit(cache=True)
def _classify_ends(x0, x1, wa, wb):
    z0, z1 = _iszero(x0), _iszero(x1)
    live = not (z0 and z1)
    pt = cmp(x0, x1, wa, wb) == 0
    if z0 or z1:
        cls = 0
    elif x0[0] == 0:
        cls = 1
    elif x1[0] == 1:
        cls = 2
    else:
        cls = 3
    return live, pt, cls


@njit(cache=True)
def _product_ends(x0, x1, kx_pt, cx, y0, y1, ky_pt, cy, p0, p1, tmp, c, wa, wb):
    """_Intervals.mul((x0, x1), (y0, y1)) preserving exact corner-tie conventions."""
    if kx_pt and ky_pt:
        s = mul(x0, y0, True, p0, c)
        if s:
            return s
        return mul(x0, y0, False, p1, c)
    if cx == 0 or cy == 0:
        s = mul(x0, y0, True, p0, c)
        if s:
            return s
        s = mul(x0, y1, True, tmp, c)
        if s:
            return s
        if cmp(tmp, p0, wa, wb) < 0:
            _copy(p0, tmp)
        s = mul(x1, y0, True, tmp, c)
        if s:
            return s
        if cmp(tmp, p0, wa, wb) < 0:
            _copy(p0, tmp)
        s = mul(x1, y1, True, tmp, c)
        if s:
            return s
        if cmp(tmp, p0, wa, wb) < 0:
            _copy(p0, tmp)

        s = mul(x0, y0, False, p1, c)
        if s:
            return s
        s = mul(x0, y1, False, tmp, c)
        if s:
            return s
        if cmp(tmp, p1, wa, wb) > 0:
            _copy(p1, tmp)
        s = mul(x1, y0, False, tmp, c)
        if s:
            return s
        if cmp(tmp, p1, wa, wb) > 0:
            _copy(p1, tmp)
        s = mul(x1, y1, False, tmp, c)
        if s:
            return s
        if cmp(tmp, p1, wa, wb) > 0:
            _copy(p1, tmp)
        return OK
    if cx == 3 and cy == 3:
        s = mul(x0, y1, True, p0, c)
        if s:
            return s
        s = mul(x1, y0, True, tmp, c)
        if s:
            return s
        if cmp(tmp, p0, wa, wb) < 0:
            _copy(p0, tmp)
        s = mul(x0, y0, False, p1, c)
        if s:
            return s
        s = mul(x1, y1, False, tmp, c)
        if s:
            return s
        if cmp(tmp, p1, wa, wb) > 0:
            _copy(p1, tmp)
        return OK
    if cx == 1:
        if cy == 1:
            lx, ly, hx, hy = x0, y0, x1, y1
        elif cy == 2:
            lx, ly, hx, hy = x1, y0, x0, y1
        else:
            lx, ly, hx, hy = x1, y0, x1, y1
    elif cx == 2:
        if cy == 1:
            lx, ly, hx, hy = x0, y1, x1, y0
        elif cy == 2:
            lx, ly, hx, hy = x1, y1, x0, y0
        else:
            lx, ly, hx, hy = x0, y1, x0, y0
    else:
        if cy == 1:
            lx, ly, hx, hy = x0, y1, x1, y1
        else:
            lx, ly, hx, hy = x1, y0, x0, y0
    s = mul(lx, ly, True, p0, c)
    if s:
        return s
    return mul(hx, hy, False, p1, c)


@njit(cache=True)
def _product(x, kx_pt, cx, y, ky_pt, cy, p0, p1, tmp, c, wa, wb):
    return _product_ends(x[0], x[1], kx_pt, cx, y[0], y[1], ky_pt, cy, p0, p1, tmp, c, wa, wb)


@njit(cache=True)
def _add_zero_to_rec(p, floor, out, c):
    """Exact result of Decimal(0) + p for a valid OK record p."""
    lp = _limbs_count(p)
    if lp == 0:
        exp = p[1] if p[1] < 0 else 0
        if exp < ETINY or exp > EMAX:
            return FALLBACK
        out[0] = p[0] if floor else 0
        out[1] = exp
        for i in range(NL):
            out[2 + i] = 0
        return OK
    if p[1] <= 0:
        _copy(out, p)
        return OK
    nL = _nd_from_limbs(p, lp)
    sh = p[1]
    if sh > PREC - nL:
        sh = PREC - nL
    nc = (nL + sh + 8) // 9
    if nc < lp:
        nc = lp
    for i in range(lp):
        c[i] = p[2 + i]
    for i in range(lp, nc):
        c[i] = 0
    _shl10(c, nc, sh)
    return _finish_sticky_n(c, nc, p[0], p[1] - sh, floor, False, out)


@njit(cache=True)
def _div_ends(a0, a1, b0, b1, p0, p1, tmp, u, v, c, wa, wb):
    """_Intervals.div((a0, a1), (b0, b1)) into p0, p1 (p0/p1 must not alias inputs)."""
    if (_iszero(b0) or b0[0] == 1) and (_iszero(b1) or b1[0] == 0):
        return BRANCH
    if _rec_eq(a0, a1) and _rec_eq(b0, b1):
        s = div(a0, b0, True, p0, u, v, c)
        if s == OVERFLOW:
            return OVERFLOW
        s2 = div(a0, b0, False, p1, u, v, c)
        if s2 == OVERFLOW:
            return OVERFLOW
        if s or s2:
            return s if s else s2
        return OK
    fallback = False
    # lo: (0,0), (0,1), (1,0), (1,1)
    s = div(a0, b0, True, p0, u, v, c)
    if s == OVERFLOW:
        return OVERFLOW
    if s == FALLBACK:
        fallback = True
    for i in range(2):
        ai = a0 if i == 0 else a1
        for j in range(2):
            if i == 0 and j == 0:
                continue
            bj = b0 if j == 0 else b1
            s = div(ai, bj, True, tmp, u, v, c)
            if s == OVERFLOW:
                return OVERFLOW
            if s == FALLBACK:
                fallback = True
            elif not fallback and cmp(tmp, p0, wa, wb) < 0:
                _copy(p0, tmp)
    # hi: (0,0), (0,1), (1,0), (1,1)
    s = div(a0, b0, False, p1, u, v, c)
    if s == OVERFLOW:
        return OVERFLOW
    if s == FALLBACK:
        fallback = True
    for i in range(2):
        ai = a0 if i == 0 else a1
        for j in range(2):
            if i == 0 and j == 0:
                continue
            bj = b0 if j == 0 else b1
            s = div(ai, bj, False, tmp, u, v, c)
            if s == OVERFLOW:
                return OVERFLOW
            if s == FALLBACK:
                fallback = True
            elif not fallback and cmp(tmp, p1, wa, wb) > 0:
                _copy(p1, tmp)
    return FALLBACK if fallback else OK


@njit(cache=True)
def div_interval(a, b, out, ws):
    u, v, c = ws[0], ws[1], ws[2]
    wa, wb = ws[3], ws[4]
    tmp, p0, p1 = ws[5, :R], ws[6, :R], ws[7, :R]
    s = _div_ends(a[0], a[1], b[0], b[1], p0, p1, tmp, u, v, c, wa, wb)
    if s:
        return s
    _copy(out[0], p0)
    _copy(out[1], p1)
    return OK


@njit(cache=True)
def mul_interval(a, b, out, ws):
    c, wa, wb = ws[0], ws[2], ws[3]
    p0, p1, tmp = ws[4, :R], ws[5, :R], ws[6, :R]
    _, pa, ca = _classify_ends(a[0], a[1], wa, wb)
    _, pb, cb = _classify_ends(b[0], b[1], wa, wb)
    s = _product_ends(a[0], a[1], pa, ca, b[0], b[1], pb, cb, p0, p1, tmp, c, wa, wb)
    if s:
        return s
    _copy(out[0], p0)
    _copy(out[1], p1)
    return OK


@njit(cache=True)
def add_interval(a, b, out, ws):
    c, t = ws[0], ws[1]
    p0, p1 = ws[4, :R], ws[5, :R]
    s = add(a[0], b[0], True, p0, c, t)
    if s:
        return s
    s = add(a[1], b[1], False, p1, c, t)
    if s:
        return s
    _copy(out[0], p0)
    _copy(out[1], p1)
    return OK


@njit(cache=True)
def neg_interval(a, out):
    for i in range(R):
        v0 = a[0, i]
        v1 = a[1, i]
        out[0, i] = (1 - v1) if i == 0 else v1
        out[1, i] = (1 - v0) if i == 0 else v0
    return OK


@njit(cache=True)
def sub_interval(a, b, out, ws):
    c, t = ws[0], ws[1]
    p0, p1, nb = ws[4, :R], ws[5, :R], ws[6, :R]
    s = sub(a[0], b[1], True, p0, c, t, nb)
    if s:
        return s
    s = sub(a[1], b[0], False, p1, c, t, nb)
    if s:
        return s
    _copy(out[0], p0)
    _copy(out[1], p1)
    return OK


# ---- jet operations ----

@njit(cache=True)
def _classes(a, live, pt, cl, wa, wb):
    for k in range(N1):
        live[k], pt[k], cl[k] = _classify_ends(a[k, 0], a[k, 1], wa, wb)


@njit(cache=True)
def _jet_is_zero(a):
    for k in range(N1):
        if not _iszero(a[k, 0]) or not _iszero(a[k, 1]):
            return False
    return True


@njit(cache=True)
def _zero_jet(out):
    for k in range(N1):
        for e in range(2):
            for i in range(R):
                out[k, e, i] = 0


@njit(cache=True)
def _copy_jet(dst, src):
    for k in range(N1):
        for e in range(2):
            for i in range(R):
                dst[k, e, i] = src[k, e, i]


@njit(cache=True)
def jet_mul(a, b, out, ws, iws):
    """Tuned out[:] = _gpy_mul(J, a, b) for plain Decimal jets; returns status."""
    c, t, wa, wb = ws[0], ws[1], ws[2], ws[3]
    p0, p1, tmp = ws[4, :R], ws[5, :R], ws[6, :R]
    la, pa, ca, lb, pb, cb = iws[0], iws[1], iws[2], iws[3], iws[4], iws[5]
    la_idx, lb_idx = iws[6], iws[7]
    _classes(a, la, pa, ca, wa, wb)
    _classes(b, lb, pb, cb, wa, wb)
    nla = 0
    nlb = 0
    for k in range(N1):
        if la[k]:
            la_idx[nla] = k
            nla += 1
        if lb[k]:
            lb_idx[nlb] = k
            nlb += 1
    if nla == 0 or nlb == 0:
        _zero_jet(out)
        return OK
    if nla == 1:
        fa = la_idx[0]
        for k in range(fa):
            for e in range(2):
                for r in range(R):
                    out[k, e, r] = 0
        for k in range(fa, N1):
            j = k - fa
            if lb[j]:
                s = _product(a[fa], pa[fa], ca[fa], b[j], pb[j], cb[j], p0, p1, tmp, c, wa, wb)
                if s:
                    return s
                s = _add_zero_to_rec(p0, True, out[k, 0], c)
                if s:
                    return s
                s = _add_zero_to_rec(p1, False, out[k, 1], c)
                if s:
                    return s
            else:
                for e in range(2):
                    for r in range(R):
                        out[k, e, r] = 0
        return OK
    if nlb == 1:
        fb = lb_idx[0]
        for k in range(fb):
            for e in range(2):
                for r in range(R):
                    out[k, e, r] = 0
        for k in range(fb, N1):
            i = k - fb
            if la[i]:
                s = _product(a[i], pa[i], ca[i], b[fb], pb[fb], cb[fb], p0, p1, tmp, c, wa, wb)
                if s:
                    return s
                s = _add_zero_to_rec(p0, True, out[k, 0], c)
                if s:
                    return s
                s = _add_zero_to_rec(p1, False, out[k, 1], c)
                if s:
                    return s
            else:
                for e in range(2):
                    for r in range(R):
                        out[k, e, r] = 0
        return OK
    if nla == N1 and nlb == N1:
        for k in range(N1):
            s = _product(a[0], pa[0], ca[0], b[k], pb[k], cb[k], p0, p1, tmp, c, wa, wb)
            if s:
                return s
            s = _add_zero_to_rec(p0, True, out[k, 0], c)
            if s:
                return s
            s = _add_zero_to_rec(p1, False, out[k, 1], c)
            if s:
                return s
            for i in range(1, k + 1):
                j = k - i
                s = _product(a[i], pa[i], ca[i], b[j], pb[j], cb[j], p0, p1, tmp, c, wa, wb)
                if s:
                    return s
                s = add(out[k, 0], p0, True, out[k, 0], c, t)
                if s:
                    return s
                s = add(out[k, 1], p1, False, out[k, 1], c, t)
                if s:
                    return s
        return OK
    use_a = nla <= nlb
    for k in range(N1):
        live = False
        if use_a:
            for idx in range(nla):
                i = la_idx[idx]
                if i > k:
                    break
                j = k - i
                if not lb[j]:
                    continue
                s = _product(a[i], pa[i], ca[i], b[j], pb[j], cb[j], p0, p1, tmp, c, wa, wb)
                if s:
                    return s
                if not live:
                    s = _add_zero_to_rec(p0, True, out[k, 0], c)
                    if s:
                        return s
                    s = _add_zero_to_rec(p1, False, out[k, 1], c)
                    if s:
                        return s
                    live = True
                else:
                    s = add(out[k, 0], p0, True, out[k, 0], c, t)
                    if s:
                        return s
                    s = add(out[k, 1], p1, False, out[k, 1], c, t)
                    if s:
                        return s
        else:
            for idx in range(nlb - 1, -1, -1):
                j = lb_idx[idx]
                if j > k:
                    continue
                i = k - j
                if not la[i]:
                    continue
                s = _product(a[i], pa[i], ca[i], b[j], pb[j], cb[j], p0, p1, tmp, c, wa, wb)
                if s:
                    return s
                if not live:
                    s = _add_zero_to_rec(p0, True, out[k, 0], c)
                    if s:
                        return s
                    s = _add_zero_to_rec(p1, False, out[k, 1], c)
                    if s:
                        return s
                    live = True
                else:
                    s = add(out[k, 0], p0, True, out[k, 0], c, t)
                    if s:
                        return s
                    s = add(out[k, 1], p1, False, out[k, 1], c, t)
                    if s:
                        return s
        if not live:
            for e in range(2):
                for r in range(R):
                    out[k, e, r] = 0
    return OK


@njit(cache=True)
def jet_div(a, b, out, ws, iws):
    """Exact out[:] = J.div(a, b) preserving DecimalIntervals.div and _gpy_div semantics."""
    b0 = b[0]
    if (_iszero(b0[0]) or b0[0, 0] == 1) and (_iszero(b0[1]) or b0[1, 0] == 0):
        return BRANCH
    u, v, c = ws[0], ws[1], ws[2]
    wa, wb = ws[3], ws[4]
    tmp, p0, p1 = ws[5, :R], ws[6, :R], ws[7, :R]
    t0, t1 = ws[8, :R], ws[9, :R]
    num0, num1, nb_rec = ws[10, :R], ws[11, :R], ws[12, :R]
    lb, pb, cb, pr, cr = iws[0], iws[1], iws[2], iws[4], iws[5]
    _classes(b, lb, pb, cb, wa, wb)
    for k in range(N1):
        for r in range(R):
            t0[r] = 0
            t1[r] = 0
        for i in range(1, k + 1):
            s = _product(b[i], pb[i], cb[i], out[k - i], pr[k - i], cr[k - i], p0, p1, tmp, c, wa, wb)
            if s:
                return s
            s = add(t0, p0, True, t0, u, v)
            if s:
                return s
            s = add(t1, p1, False, t1, u, v)
            if s:
                return s
        s = sub(a[k, 0], t1, True, num0, u, v, nb_rec)
        if s:
            return s
        s = sub(a[k, 1], t0, False, num1, u, v, nb_rec)
        if s:
            return s
        s = _div_ends(num0, num1, b0[0], b0[1], p0, p1, tmp, u, v, c, wa, wb)
        if s:
            return s
        _copy(out[k, 0], p0)
        _copy(out[k, 1], p1)
        _, pr[k], cr[k] = _classify_ends(out[k, 0], out[k, 1], wa, wb)
    return OK


@njit(cache=True)
def jet_neg(a, out):
    for k in range(N1):
        for r in range(R):
            v0 = a[k, 0, r]
            v1 = a[k, 1, r]
            out[k, 0, r] = (1 - v1) if r == 0 else v1
            out[k, 1, r] = (1 - v0) if r == 0 else v0
    return OK


@njit(cache=True)
def jet_add(a, b, out, ws):
    if _jet_is_zero(a):
        _copy_jet(out, b)
        return OK
    if _jet_is_zero(b):
        _copy_jet(out, a)
        return OK
    c, t = ws[0], ws[1]
    p0, p1 = ws[4, :R], ws[5, :R]
    for k in range(N1):
        s = add(a[k, 0], b[k, 0], True, p0, c, t)
        if s:
            return s
        s = add(a[k, 1], b[k, 1], False, p1, c, t)
        if s:
            return s
        _copy(out[k, 0], p0)
        _copy(out[k, 1], p1)
    return OK


@njit(cache=True)
def jet_sub(a, b, out, ws):
    if _jet_is_zero(a):
        return jet_neg(b, out)
    if _jet_is_zero(b):
        _copy_jet(out, a)
        return OK
    c, t = ws[0], ws[1]
    p0, p1, nb = ws[4, :R], ws[5, :R], ws[6, :R]
    for k in range(N1):
        s = sub(a[k, 0], b[k, 1], True, p0, c, t, nb)
        if s:
            return s
        s = sub(a[k, 1], b[k, 0], False, p1, c, t, nb)
        if s:
            return s
        _copy(out[k, 0], p0)
        _copy(out[k, 1], p1)
    return OK


@njit(cache=True)
def jet_scale_pair(a, factor, out, ws):
    """Scale jet a by already-converted interval factor (2, R), matching I.mul(v, factor) per coeff."""
    c, wa, wb = ws[0], ws[2], ws[3]
    p0, p1, tmp = ws[4, :R], ws[5, :R], ws[6, :R]
    _, pf, cf = _classify_ends(factor[0], factor[1], wa, wb)
    for k in range(N1):
        _, pa, ca = _classify_ends(a[k, 0], a[k, 1], wa, wb)
        s = _product_ends(a[k, 0], a[k, 1], pa, ca, factor[0], factor[1], pf, cf, p0, p1, tmp, c, wa, wb)
        if s:
            return s
        _copy(out[k, 0], p0)
        _copy(out[k, 1], p1)
    return OK


@njit(cache=True)
def _jet_sqrt_tail(value, two, out, ws, iws):
    """Compute k=1..12 coefficients of circular_moments._sqrt assuming out[0] is already filled."""
    u, v, c = ws[0], ws[1], ws[2]
    wa, wb = ws[3], ws[4]
    tmp, p0, p1 = ws[5, :R], ws[6, :R], ws[7, :R]
    t0, t1 = ws[8, :R], ws[9, :R]
    num0, num1, nb_rec = ws[10, :R], ws[11, :R], ws[12, :R]
    denom0, denom1 = ws[13, :R], ws[14, :R]
    pr, cr = iws[4], iws[5]
    _, pt0, cls0 = _classify_ends(out[0, 0], out[0, 1], wa, wb)
    pr[0] = pt0
    cr[0] = cls0
    s = _product_ends(two, two, True, 1, out[0, 0], out[0, 1], pt0, cls0, denom0, denom1, tmp, c, wa, wb)
    if s:
        return s
    if (_iszero(denom0) or denom0[0] == 1) and (_iszero(denom1) or denom1[0] == 0):
        return BRANCH
    for k in range(1, N1):
        for r in range(R):
            t0[r] = 0
            t1[r] = 0
        for i in range(1, k):
            s = _product(out[i], pr[i], cr[i], out[k - i], pr[k - i], cr[k - i], p0, p1, tmp, c, wa, wb)
            if s:
                return s
            s = add(t0, p0, True, t0, u, v)
            if s:
                return s
            s = add(t1, p1, False, t1, u, v)
            if s:
                return s
        s = sub(value[k, 0], t1, True, num0, u, v, nb_rec)
        if s:
            return s
        s = sub(value[k, 1], t0, False, num1, u, v, nb_rec)
        if s:
            return s
        s = _div_ends(num0, num1, denom0, denom1, p0, p1, tmp, u, v, c, wa, wb)
        if s:
            return s
        _copy(out[k, 0], p0)
        _copy(out[k, 1], p1)
        _, pr[k], cr[k] = _classify_ends(out[k, 0], out[k, 1], wa, wb)
    return OK


@njit(cache=True)
def _rot_step(rA, pt_rA, cls_rA, pB, pt_pB, cls_pB,
              rB, pt_rB, cls_rB, pA, pt_pA, cls_pA,
              inv, pt_inv, cls_inv, dst, ws):
    c, t, wa, wb = ws[0], ws[1], ws[3], ws[4]
    tmp, p0, p1 = ws[5, :R], ws[6, :R], ws[7, :R]
    pA0, pA1 = ws[8, :R], ws[9, :R]
    d0, d1, nb_rec = ws[10, :R], ws[11, :R], ws[12, :R]
    s = _product(rA, pt_rA, cls_rA, pB, pt_pB, cls_pB, pA0, pA1, tmp, c, wa, wb)
    if s:
        return s
    s = _product(rB, pt_rB, cls_rB, pA, pt_pA, cls_pA, p0, p1, tmp, c, wa, wb)
    if s:
        return s
    s = sub(pA0, p1, True, d0, c, t, nb_rec)
    if s:
        return s
    s = sub(pA1, p0, False, d1, c, t, nb_rec)
    if s:
        return s
    _, pt_d, cls_d = _classify_ends(d0, d1, wa, wb)
    s = _product_ends(d0, d1, pt_d, cls_d, inv[0], inv[1], pt_inv, cls_inv, p0, p1, tmp, c, wa, wb)
    if s:
        return s
    _copy(dst[0], p0)
    _copy(dst[1], p1)
    return OK


@njit(cache=True)
def rotated_limb_jets_kernel(posed_k0, rates, inverses, c0, c1, c2, ws):
    """Fused T._rotated loop filling owning (13, 2, R) arrays c0, c1, c2."""
    wa, wb = ws[3], ws[4]
    _copy(c0[0, 0], posed_k0[0, 0])
    _copy(c0[0, 1], posed_k0[0, 1])
    _copy(c1[0, 0], posed_k0[1, 0])
    _copy(c1[0, 1], posed_k0[1, 1])
    _copy(c2[0, 0], posed_k0[2, 0])
    _copy(c2[0, 1], posed_k0[2, 1])
    _, pt_r0, cls_r0 = _classify_ends(rates[0, 0], rates[0, 1], wa, wb)
    _, pt_r1, cls_r1 = _classify_ends(rates[1, 0], rates[1, 1], wa, wb)
    _, pt_r2, cls_r2 = _classify_ends(rates[2, 0], rates[2, 1], wa, wb)
    for k in range(1, N1):
        km1 = k - 1
        _, pt_p0, cls_p0 = _classify_ends(c0[km1, 0], c0[km1, 1], wa, wb)
        _, pt_p1, cls_p1 = _classify_ends(c1[km1, 0], c1[km1, 1], wa, wb)
        _, pt_p2, cls_p2 = _classify_ends(c2[km1, 0], c2[km1, 1], wa, wb)
        _, pt_inv, cls_inv = _classify_ends(inverses[k, 0], inverses[k, 1], wa, wb)
        # j = 0: rates[1]*prev[2] - rates[2]*prev[1]
        s = _rot_step(rates[1], pt_r1, cls_r1, c2[km1], pt_p2, cls_p2,
                      rates[2], pt_r2, cls_r2, c1[km1], pt_p1, cls_p1,
                      inverses[k], pt_inv, cls_inv, c0[k], ws)
        if s:
            return s
        # j = 1: rates[2]*prev[0] - rates[0]*prev[2]
        s = _rot_step(rates[2], pt_r2, cls_r2, c0[km1], pt_p0, cls_p0,
                      rates[0], pt_r0, cls_r0, c2[km1], pt_p2, cls_p2,
                      inverses[k], pt_inv, cls_inv, c1[k], ws)
        if s:
            return s
        # j = 2: rates[0]*prev[1] - rates[1]*prev[0]
        s = _rot_step(rates[0], pt_r0, cls_r0, c1[km1], pt_p1, cls_p1,
                      rates[1], pt_r1, cls_r1, c0[km1], pt_p0, cls_p0,
                      inverses[k], pt_inv, cls_inv, c2[k], ws)
        if s:
            return s
    return OK


# ---- conversion & Fraction comparisons (Python) ----

def work():
    return np.zeros((16, W), np.int64), np.zeros((8, N1), np.int64)


def to_rec(d, out):
    """Decimal -> record; False if not finite or more than 80 digits."""
    s, digits, e = d.as_tuple()
    if type(e) is not int or len(digits) > PREC:
        return False
    cc = int(''.join(map(str, digits)))
    out[0] = s
    out[1] = e
    for i in range(NL):
        out[2 + i] = cc % B
        cc //= B
    return True


def from_rec(r):
    cc = 0
    for i in range(NL - 1, -1, -1):
        cc = cc * B + int(r[2 + i])
    return Decimal(('-' if r[0] else '') + str(cc) + 'E' + str(int(r[1])))


def pair_to_arr(pair, out):
    return to_rec(pair[0], out[0]) and to_rec(pair[1], out[1])


def arr_to_pair(arr):
    return (from_rec(arr[0]), from_rec(arr[1]))


def jet_to_arr(J_vals, out):
    if len(J_vals) != N1:
        return False
    for k in range(N1):
        pair = J_vals[k]
        if len(pair) != 2 or not to_rec(pair[0], out[k, 0]) or not to_rec(pair[1], out[k, 1]):
            return False
    return True


def arr_to_jet(arr):
    return tuple((from_rec(arr[k, 0]), from_rec(arr[k, 1])) for k in range(N1))


def _rec_to_q(r):
    cc = 0
    for i in range(NL - 1, -1, -1):
        cc = cc * B + int(r[2 + i])
    if cc == 0:
        return Fraction(0)
    if r[0]:
        cc = -cc
    exp = int(r[1])
    if exp >= 0:
        return Fraction(cc * (10 ** exp))
    return Fraction(cc, 10 ** (-exp))


def limb_to_q_pair(pair):
    """Convert a (2, R) limb interval pair directly to (Fraction, Fraction)."""
    return (_rec_to_q(pair[0]), _rec_to_q(pair[1]))


def _pack_limbs(m, sign, exp, out):
    out[0] = sign
    out[1] = exp
    m, out[2] = divmod(m, B)
    m, out[3] = divmod(m, B)
    m, out[4] = divmod(m, B)
    m, out[5] = divmod(m, B)
    m, out[6] = divmod(m, B)
    m, out[7] = divmod(m, B)
    m, out[8] = divmod(m, B)
    m, out[9] = divmod(m, B)
    out[10] = m


def _norm_80_mpz(an, d):
    """Return (qv, adj) for inexact normal abs_r = an / d, or None to delegate to Decimal."""
    dbits = an.bit_length() - d.bit_length()
    if dbits > 65000 or dbits < -65000:
        return None
    mpz, t_divmod, mpz_10 = _MPZ, _T_DIVMOD, _MPZ_10
    assert mpz is not None and t_divmod is not None and mpz_10 is not None
    est = math.floor(dbits * _LOG10_2)
    shift = 79 - est
    if shift >= 0:
        p10 = _POW10_MPZ[shift] if shift <= 512 else (mpz_10 ** shift)
        md = mpz(d)
        qv, rem = t_divmod(mpz(an) * p10, md)
    else:
        nshift = -shift
        p10 = _POW10_MPZ[nshift] if nshift <= 512 else (mpz_10 ** nshift)
        md = mpz(d) * p10
        qv, rem = t_divmod(mpz(an), md)
    adj = est
    if qv >= _TEN80:
        qv_i = int(qv)
        while qv_i >= _TEN80:
            qv_i, r2 = divmod(qv_i, 10)
            if r2:
                rem = 1
            adj += 1
        qv = qv_i
    elif qv < _TEN79:
        qv_i = int(qv)
        while qv_i < _TEN79:
            eq, rem = t_divmod(rem * mpz_10, md)
            qv_i = qv_i * 10 + int(eq)
            adj -= 1
        qv = qv_i
    else:
        qv = int(qv)
    if not rem or adj < EMIN or adj > EMAX:
        return None
    return qv, adj


def _fast_q_to_iv(num, den, out):
    neg = num < 0
    an = -num if neg else num
    norm = _norm_80_mpz(an, den)
    if norm is None:
        return None
    qv, adj = norm
    trunc_exp = adj - 79
    away_m = qv + 1
    if away_m == _TEN80:
        away_m = _TEN79
        away_exp = trunc_exp + 1
        if adj + 1 > EMAX:
            return None
    else:
        away_exp = trunc_exp
    if neg:
        _pack_limbs(away_m, 1, away_exp, out[0])
        _pack_limbs(qv, 1, trunc_exp, out[1])
    else:
        _pack_limbs(qv, 0, trunc_exp, out[0])
        _pack_limbs(away_m, 0, away_exp, out[1])
    return OK


def _fast_q_endpoint_to_rec(num, den, floor, out):
    neg = num < 0
    an = -num if neg else num
    norm = _norm_80_mpz(an, den)
    if norm is None:
        return None
    qv, adj = norm
    exp = adj - 79
    sign = 1 if neg else 0
    if neg == floor:
        m = qv + 1
        if m == _TEN80:
            if adj + 1 > EMAX:
                return None
            m = _TEN79
            exp += 1
        _pack_limbs(m, sign, exp, out)
    else:
        _pack_limbs(qv, sign, exp, out)
    return OK


def _q_endpoint_to_rec(num, den, floor, out):
    ctx = _LO_CTX if floor else _HI_CTX
    ctx.clear_flags()
    try:
        d = ctx.divide(Decimal(num), Decimal(den))
    except Overflow:
        return OVERFLOW
    if ctx.flags[Subnormal] or ctx.flags[Clamped]:
        return FALLBACK
    if not to_rec(d, out):
        return FALLBACK
    return OK


def q_endpoint_to_rec(q, floor, out):
    """Convert rational q to a single directed-rounded 80-digit scalar limb record in out (R,)."""
    if type(q) is not Fraction:
        q = Fraction(q)
    num, den = q.numerator, q.denominator
    if num == 0:
        out.fill(0)
        return OK
    if _GMP is not None and den != 1:
        st = _fast_q_endpoint_to_rec(num, den, bool(floor), out)
        if st is not None:
            return st
    return _q_endpoint_to_rec(num, den, floor, out)


def q_to_limb_point_into(q, out):
    """Convert rational q to (2, R) limb point interval [lo(q), hi(q)]; returns status."""
    if type(q) is not Fraction:
        q = Fraction(q)
    num, den = q.numerator, q.denominator
    if num == 0:
        out.fill(0)
        return OK
    if _GMP is not None and den != 1:
        st = _fast_q_to_iv(num, den, out)
        if st is not None:
            return st
    d_num = Decimal(num)
    d_den = Decimal(den)
    _LO_CTX.clear_flags()
    _HI_CTX.clear_flags()
    try:
        lo_d = _LO_CTX.divide(d_num, d_den)
        hi_d = _HI_CTX.divide(d_num, d_den)
    except Overflow:
        return OVERFLOW
    if (_LO_CTX.flags[Subnormal] or _LO_CTX.flags[Clamped]
            or _HI_CTX.flags[Subnormal] or _HI_CTX.flags[Clamped]):
        return FALLBACK
    if not to_rec(lo_d, out[0]) or not to_rec(hi_d, out[1]):
        return FALLBACK
    return OK


def q_to_limb_point(q, out=None):
    """Convert rational q to (status, arr) where arr is (2, R) int64."""
    if out is None:
        out = np.zeros((2, R), dtype=np.int64)
    st = q_to_limb_point_into(q, out)
    return st, out


def q_pair_to_limb_into(lo_q, hi_q, out):
    """Convert (lo_q, hi_q) rational pair to (lo(lo_q), hi(hi_q)) in out (2, R)."""
    if type(lo_q) is not Fraction:
        lo_q = Fraction(lo_q)
    if type(hi_q) is not Fraction:
        hi_q = Fraction(hi_q)
    if lo_q == hi_q:
        return q_to_limb_point_into(lo_q, out)
    s1 = q_endpoint_to_rec(lo_q, True, out[0])
    if s1 == OVERFLOW:
        return OVERFLOW
    s2 = q_endpoint_to_rec(hi_q, False, out[1])
    if s2 == OVERFLOW:
        return OVERFLOW
    if s1 or s2:
        return FALLBACK
    return OK


def q_to_limb_jet_into(q, out):
    out.fill(0)
    return q_to_limb_point_into(q, out[0])


def limb_hi_le_fraction(rec, q):
    """Exact Decimal <= Fraction comparison parity on a limb record (e.g. dot(i)[0][1] <= r2)."""
    if type(q) is not Fraction:
        q = Fraction(q)
    num = q.numerator
    den = q.denominator
    sign_rec, exp, l0, l1, l2, l3, l4, l5, l6, l7, l8 = rec.tolist() if hasattr(rec, 'tolist') else rec
    if l8:
        nl, top = 9, l8
    elif l7:
        nl, top = 8, l7
    elif l6:
        nl, top = 7, l6
    elif l5:
        nl, top = 6, l5
    elif l4:
        nl, top = 5, l4
    elif l3:
        nl, top = 4, l3
    elif l2:
        nl, top = 3, l2
    elif l1:
        nl, top = 2, l1
    elif l0:
        nl, top = 1, l0
    else:
        return 0 <= num
    if num == 0:
        return sign_rec == 1
    if sign_rec == 1 and num > 0:
        return True
    if sign_rec == 0 and num < 0:
        return False
    abs_num = -num if num < 0 else num
    if top < 10000:
        if top < 100:
            d_top = 1 if top < 10 else 2
        else:
            d_top = 3 if top < 1000 else 4
    else:
        if top < 1000000:
            d_top = 5 if top < 100000 else 6
        elif top < 100000000:
            d_top = 7 if top < 10000000 else 8
        else:
            d_top = 9
    nd = (nl - 1) * 9 + d_top
    adj = exp + nd - 1
    diff_bits = abs_num.bit_length() - den.bit_length()
    lo_bits_rec = (adj * (_LOG2_10_LO if adj >= 0 else _LOG2_10_HI)) // _LOG2_10_SCALE
    adj1 = adj + 1
    hi_bits_rec = (adj1 * (_LOG2_10_HI if adj1 >= 0 else _LOG2_10_LO)) // _LOG2_10_SCALE + 1
    if hi_bits_rec <= diff_bits - 1:
        return sign_rec == 0
    if lo_bits_rec >= diff_bits + 1:
        return sign_rec == 1
    mant = (((((((l8 * B + l7) * B + l6) * B + l5) * B + l4) * B + l3) * B + l2) * B + l1) * B + l0
    if exp >= 0:
        lhs = mant * (10 ** exp) * den
        rhs = abs_num
    else:
        lhs = mant * den
        rhs = abs_num * (10 ** (-exp))
    if sign_rec == 0:
        return lhs <= rhs
    return rhs <= lhs


limb_le_fraction = limb_hi_le_fraction


def _build_inverse_limbs():
    arr = np.zeros((N1, 2, R), dtype=np.int64)
    for k in range(1, N1):
        st = q_to_limb_point_into(Fraction(1, k), arr[k])
        assert st == OK
    return arr


INVERSE_LIMBS = _build_inverse_limbs()


def jet_sqrt(value, out, ws, iws):
    """Exact 80-digit jet sqrt matching circular_moments._sqrt (k=0 via Decimal sqrt + k=1..12 limbs)."""
    if _jet_is_zero(value):
        _zero_jet(out)
        return OK
    if _iszero(value[0, 0]) or value[0, 0, 0] == 1:
        return BRANCH
    d0 = from_rec(value[0, 0])
    d1 = from_rec(value[0, 1])
    _LO_CTX.clear_flags()
    _HI_CTX.clear_flags()
    try:
        lo0 = _LO_CTX.next_minus(_LO_CTX.sqrt(d0))
        hi0 = _HI_CTX.next_plus(_HI_CTX.sqrt(d1))
    except Overflow:
        return OVERFLOW
    if (_LO_CTX.flags[Subnormal] or _LO_CTX.flags[Clamped]
            or _HI_CTX.flags[Subnormal] or _HI_CTX.flags[Clamped]):
        return FALLBACK
    if not to_rec(lo0, out[0, 0]) or not to_rec(hi0, out[0, 1]):
        return FALLBACK
    return _jet_sqrt_tail(value, TWO_LIMB, out, ws, iws)


def rotated_limb_jets(posed, omega, ws=None):
    """Fused T._rotated returning (status, (c0, c1, c2)) with owning (13, 2, R) ndarrays."""
    if ws is None:
        ws, _ = work()
    posed_k0 = np.zeros((3, 2, R), dtype=np.int64)
    rates = np.zeros((3, 2, R), dtype=np.int64)
    for j in range(3):
        st = q_pair_to_limb_into(posed[j][0], posed[j][1], posed_k0[j])
        if st:
            return st, None
        st = q_to_limb_point_into(omega[j], rates[j])
        if st:
            return st, None
    c0 = np.zeros((N1, 2, R), dtype=np.int64)
    c1 = np.zeros((N1, 2, R), dtype=np.int64)
    c2 = np.zeros((N1, 2, R), dtype=np.int64)
    st = rotated_limb_jets_kernel(posed_k0, rates, INVERSE_LIMBS, c0, c1, c2, ws)
    if st:
        return st, None
    return OK, (c0, c1, c2)


# ---- DecimalIntervals compatibility & FALLBACK/OVERFLOW delegation helpers ----

def is_plain_decimal_intervals(I):
    lo = getattr(I, 'lo', None)
    hi = getattr(I, 'hi', None)
    if type(lo) is not Context or type(hi) is not Context:
        return False
    idict = I.__dict__
    if any(k in idict for k in ('point', 'add', 'neg', 'sub', 'mul', 'div', 'sqrt')):
        return False
    return (lo.prec == PREC and hi.prec == PREC
            and lo.rounding == ROUND_FLOOR and hi.rounding == ROUND_CEILING
            and lo.Emin == EMIN and hi.Emin == EMIN
            and lo.Emax == EMAX and hi.Emax == EMAX
            and lo.clamp == 0 and hi.clamp == 0
            and lo.traps == _DEFAULT_LO_TRAPS and hi.traps == _DEFAULT_HI_TRAPS)


def is_plain_decimal_jets(J):
    zero = getattr(J, 'zero', None)
    if not is_plain_decimal_intervals(getattr(J, 'I', None)):
        return False
    if getattr(J, '_convolution_budget', None) is not None:
        return False
    jdict = J.__dict__
    if any(k in jdict for k in ('add', 'neg', 'sub', 'scale', 'mul', 'div')):
        return False
    return (type(zero) is tuple and len(zero) == 2
            and type(zero[0]) is Decimal and type(zero[1]) is Decimal
            and not zero[0] and not zero[1])


_DEFAULT_WS, _DEFAULT_IWS = work()
_TMP_A = np.zeros((N1, 2, R), dtype=np.int64)
_TMP_B = np.zeros((N1, 2, R), dtype=np.int64)
_TMP_OUT = np.zeros((N1, 2, R), dtype=np.int64)
_PAIR_A = np.zeros((2, R), dtype=np.int64)
_PAIR_B = np.zeros((2, R), dtype=np.int64)
_PAIR_OUT = np.zeros((2, R), dtype=np.int64)


def _check_dec_pair(pair):
    return (type(pair) is tuple and len(pair) == 2
            and type(pair[0]) is Decimal and type(pair[1]) is Decimal)


def dec_mul(I, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_intervals(I) and _check_dec_pair(a) and _check_dec_pair(b)
            and pair_to_arr(a, _PAIR_A) and pair_to_arr(b, _PAIR_B)):
        st = mul_interval(_PAIR_A, _PAIR_B, _PAIR_OUT, ws)
        if st == OK:
            return arr_to_pair(_PAIR_OUT)
    return I.mul(a, b)


def dec_add(I, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_intervals(I) and _check_dec_pair(a) and _check_dec_pair(b)
            and pair_to_arr(a, _PAIR_A) and pair_to_arr(b, _PAIR_B)):
        st = add_interval(_PAIR_A, _PAIR_B, _PAIR_OUT, ws)
        if st == OK:
            return arr_to_pair(_PAIR_OUT)
    return I.add(a, b)


def dec_neg(I, a):
    if is_plain_decimal_intervals(I) and _check_dec_pair(a) and pair_to_arr(a, _PAIR_A):
        neg_interval(_PAIR_A, _PAIR_OUT)
        return arr_to_pair(_PAIR_OUT)
    return I.neg(a)


def dec_sub(I, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_intervals(I) and _check_dec_pair(a) and _check_dec_pair(b)
            and pair_to_arr(a, _PAIR_A) and pair_to_arr(b, _PAIR_B)):
        st = sub_interval(_PAIR_A, _PAIR_B, _PAIR_OUT, ws)
        if st == OK:
            return arr_to_pair(_PAIR_OUT)
    return I.sub(a, b)


def dec_div(I, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_intervals(I) and _check_dec_pair(a) and _check_dec_pair(b)
            and pair_to_arr(a, _PAIR_A) and pair_to_arr(b, _PAIR_B)):
        st = div_interval(_PAIR_A, _PAIR_B, _PAIR_OUT, ws)
        if st == OK:
            return arr_to_pair(_PAIR_OUT)
        if st == BRANCH:
            raise I.branch_error()
    return I.div(a, b)


def dec_sqrt(I, a):
    if is_plain_decimal_intervals(I) and _check_dec_pair(a):
        if a[0] <= 0:
            raise I.branch_error()
        return I.sqrt(a)
    return I.sqrt(a)


def dec_jet_mul(J, a, b, *, ws=_DEFAULT_WS, iws=_DEFAULT_IWS):
    if (is_plain_decimal_jets(J) and type(a) is tuple and type(b) is tuple
            and jet_to_arr(a, _TMP_A) and jet_to_arr(b, _TMP_B)):
        st = jet_mul(_TMP_A, _TMP_B, _TMP_OUT, ws, iws)
        if st == OK:
            return arr_to_jet(_TMP_OUT)
    return J.mul(a, b)


def dec_jet_div(J, a, b, *, ws=_DEFAULT_WS, iws=_DEFAULT_IWS):
    if (is_plain_decimal_jets(J) and type(a) is tuple and type(b) is tuple
            and jet_to_arr(a, _TMP_A) and jet_to_arr(b, _TMP_B)):
        st = jet_div(_TMP_A, _TMP_B, _TMP_OUT, ws, iws)
        if st == OK:
            return arr_to_jet(_TMP_OUT)
        if st == BRANCH:
            raise J.I.branch_error()
    return J.div(a, b)


def dec_jet_add(J, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_jets(J) and type(a) is tuple and type(b) is tuple
            and jet_to_arr(a, _TMP_A) and jet_to_arr(b, _TMP_B)):
        st = jet_add(_TMP_A, _TMP_B, _TMP_OUT, ws)
        if st == OK:
            return arr_to_jet(_TMP_OUT)
    return J.add(a, b)


def dec_jet_neg(J, a):
    if is_plain_decimal_jets(J) and type(a) is tuple and jet_to_arr(a, _TMP_A):
        jet_neg(_TMP_A, _TMP_OUT)
        return arr_to_jet(_TMP_OUT)
    return J.neg(a)


def dec_jet_sub(J, a, b, *, ws=_DEFAULT_WS):
    if (is_plain_decimal_jets(J) and type(a) is tuple and type(b) is tuple
            and jet_to_arr(a, _TMP_A) and jet_to_arr(b, _TMP_B)):
        st = jet_sub(_TMP_A, _TMP_B, _TMP_OUT, ws)
        if st == OK:
            return arr_to_jet(_TMP_OUT)
    return J.sub(a, b)


def dec_jet_scale(J, a, q, *, ws=_DEFAULT_WS):
    if is_plain_decimal_jets(J) and type(a) is tuple and jet_to_arr(a, _TMP_A):
        if not q:
            return J.z
        if q == 1:
            return a
        st = q_to_limb_point_into(q, _PAIR_B)
        if st == OK:
            st2 = jet_scale_pair(_TMP_A, _PAIR_B, _TMP_OUT, ws)
            if st2 == OK:
                return arr_to_jet(_TMP_OUT)
    return J.scale(a, q)


def dec_jet_sqrt(J, a, *, ws=_DEFAULT_WS, iws=_DEFAULT_IWS):
    if is_plain_decimal_jets(J) and type(a) is tuple and jet_to_arr(a, _TMP_A):
        st = jet_sqrt(_TMP_A, _TMP_OUT, ws, iws)
        if st == OK:
            return arr_to_jet(_TMP_OUT)
        if st == BRANCH:
            raise J.I.branch_error()
    if a == J.z:
        return J.z
    coeffs = [J.I.sqrt(a[0])]
    denom = J.I.mul(J.I.point(2), coeffs[0])
    for k in range(1, N1):
        tail = J.zero
        for i in range(1, k):
            tail = J.I.add(tail, J.I.mul(coeffs[i], coeffs[k - i]))
        coeffs.append(J.I.div(J.I.sub(a[k], tail), denom))
    return tuple(coeffs)


def dec_rotated_jets(J, posed, omega, *, ws=_DEFAULT_WS):
    if is_plain_decimal_jets(J):
        st, cols = rotated_limb_jets(posed, omega, ws=ws)
        if st == OK:
            return tuple(arr_to_jet(c) for c in cols)
    I = J.I
    point, mul_i, sub_i = I.point, I.mul, I.sub
    columns = [[(point(lo)[0], point(hi)[1])] for lo, hi in posed]
    rates = (point(omega[0]), point(omega[1]), point(omega[2]))
    for k in range(1, N1):
        previous = [c[-1] for c in columns]
        inverse = point(Fraction(1, k))
        for j in range(3):
            derivative = sub_i(mul_i(rates[(j + 1) % 3], previous[(j + 2) % 3]),
                               mul_i(rates[(j + 2) % 3], previous[(j + 1) % 3]))
            columns[j].append(mul_i(derivative, inverse))
    return tuple(tuple(col) for col in columns)


# ---- limb-native delegation helpers (operate on (13, 2, R) arrays directly) ----

def limb_jet_mul(a_arr, b_arr, out_arr, ws, iws, J):
    st = jet_mul(a_arr, b_arr, out_arr, ws, iws)
    if st == OK:
        return out_arr
    res = J.mul(arr_to_jet(a_arr), arr_to_jet(b_arr))
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_jet_div(a_arr, b_arr, out_arr, ws, iws, J):
    st = jet_div(a_arr, b_arr, out_arr, ws, iws)
    if st == OK:
        return out_arr
    if st == BRANCH:
        raise J.I.branch_error()
    res = J.div(arr_to_jet(a_arr), arr_to_jet(b_arr))
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_jet_add(a_arr, b_arr, out_arr, ws, J):
    st = jet_add(a_arr, b_arr, out_arr, ws)
    if st == OK:
        return out_arr
    res = J.add(arr_to_jet(a_arr), arr_to_jet(b_arr))
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_jet_sub(a_arr, b_arr, out_arr, ws, J):
    st = jet_sub(a_arr, b_arr, out_arr, ws)
    if st == OK:
        return out_arr
    res = J.sub(arr_to_jet(a_arr), arr_to_jet(b_arr))
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_jet_neg(a_arr, out_arr):
    jet_neg(a_arr, out_arr)
    return out_arr


def limb_jet_scale(a_arr, q, out_arr, ws, J):
    if not q:
        _zero_jet(out_arr)
        return out_arr
    if q == 1:
        _copy_jet(out_arr, a_arr)
        return out_arr
    st = q_to_limb_point_into(q, _PAIR_B)
    if st == OK:
        st2 = jet_scale_pair(a_arr, _PAIR_B, out_arr, ws)
        if st2 == OK:
            return out_arr
    res = J.scale(arr_to_jet(a_arr), q)
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_jet_sqrt(a_arr, out_arr, ws, iws, J):
    st = jet_sqrt(a_arr, out_arr, ws, iws)
    if st == OK:
        return out_arr
    if st == BRANCH:
        raise J.I.branch_error()
    res = dec_jet_sqrt(J, arr_to_jet(a_arr), ws=ws, iws=iws)
    assert jet_to_arr(res, out_arr)
    return out_arr


def limb_rotated_jets(posed, omega, J, ws=None):
    """Return 3 owning (13, 2, R) ndarrays matching T._rotated, delegating on OVERFLOW/FALLBACK."""
    if ws is None:
        ws = _DEFAULT_WS
    st, cols = rotated_limb_jets(posed, omega, ws=ws)
    if st == OK:
        return cols
    I = J.I
    point, mul_i, sub_i = I.point, I.mul, I.sub
    columns = [[(point(lo)[0], point(hi)[1])] for lo, hi in posed]
    rates = (point(omega[0]), point(omega[1]), point(omega[2]))
    for k in range(1, N1):
        previous = [c[-1] for c in columns]
        inverse = point(Fraction(1, k))
        for j in range(3):
            derivative = sub_i(mul_i(rates[(j + 1) % 3], previous[(j + 2) % 3]),
                               mul_i(rates[(j + 2) % 3], previous[(j + 1) % 3]))
            columns[j].append(mul_i(derivative, inverse))
    out = []
    for col in columns:
        arr = np.zeros((N1, 2, R), dtype=np.int64)
        assert jet_to_arr(tuple(col), arr)
        out.append(arr)
    return tuple(out)


_ALL_NJITS = (
    _limbs_count, _nd, _nd_from_limbs, _shr10, _shl10,
    _cmp_mag, _add_mag, _sub_mag, _iszero, _copy, _rec_eq, _neg_rec, _finish_sticky_n,
    neg, mul, add, sub, cmp, div,
    _classify_ends, _product_ends, _product, _add_zero_to_rec, _div_ends,
    div_interval, mul_interval, add_interval, neg_interval, sub_interval,
    _classes, _jet_is_zero, _zero_jet, _copy_jet,
    jet_mul, jet_div, jet_neg, jet_add, jet_sub, jet_scale_pair,
    _jet_sqrt_tail, _rot_step, rotated_limb_jets_kernel,
)

# Python-called @njit entrypoints warmed into the keyed cache and locked via disable_compile().
_ENTRYPOINTS = (
    _iszero, _rec_eq, cmp,
    div_interval, mul_interval, add_interval, neg_interval, sub_interval,
    _jet_is_zero, _zero_jet, _copy_jet,
    jet_mul, jet_div, jet_neg, jet_add, jet_sub, jet_scale_pair,
    _jet_sqrt_tail, rotated_limb_jets_kernel,
)


def rebind_cache_dir(cache_dir: str | os.PathLike[str]) -> str:
    """Bind NUMBA_CACHE_DIR and re-attach caching locators for every @njit dispatcher."""
    target = os.fspath(cache_dir)
    os.environ['NUMBA_CACHE_DIR'] = target
    numba.config.CACHE_DIR = target
    for fn in _ALL_NJITS:
        fn.enable_caching()
    return target


class _CacheOnlyCompilerProxy:
    """Compiler proxy that refuses JIT compilation so cache misses fail fast without writes."""

    def __init__(self, name: str) -> None:
        self._name = name

    def compile(self, *args, **kwargs):
        raise FileNotFoundError(f'compiled_leaf_limbs cache miss for {self._name}')


@contextlib.contextmanager
def cache_load_only():
    """Force every @njit dispatcher to load from disk cache only, blocking fallback compile."""
    saved = [(fn, fn._compiler) for fn in _ALL_NJITS]
    for fn, _ in saved:
        fn._compiler = _CacheOnlyCompilerProxy(fn.__name__)
    try:
        yield
    finally:
        for fn, orig in saved:
            fn._compiler = orig


def disable_compile(*, require_entrypoints: bool = True) -> list[str]:
    """Lock compilation on every populated dispatcher after warmup/self-test."""
    if require_entrypoints:
        missing = [fn.__name__ for fn in _ENTRYPOINTS if not fn.signatures]
        if missing:
            raise RuntimeError(f'compiled_leaf_limbs entrypoints not warmed: {missing}')
    locked: list[str] = []
    for fn in _ALL_NJITS:
        if fn.signatures:
            fn.disable_compile()
            locked.append(fn.__name__)
    return locked

