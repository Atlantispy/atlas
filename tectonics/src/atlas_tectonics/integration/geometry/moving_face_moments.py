"""Certified time integrals of a moving angular polygon on a fixed face.

Scalar moments require the COMPLETE face inside its radial layer. Rigid normal
flux also admits an exact disk-clipped first-moment formula on radial-cut faces.
Interval signs must prove one clipping topology on the time subinterval. The
polygon moment formula is then analytic and Taylor's theorem bounds its time
integral. Branch uncertainty falls back to the original geometric enclosure;
it is never a guessed sign, a removed component or a new physical tolerance.
SPDX-License-Identifier: AGPL-3.0-only
"""
from fractions import Fraction as Q
from math import gcd
import sys
import heapq
from itertools import combinations
from typing import cast

from atlas_tectonics.integration.coupling.q2_directed import _Intervals, _Branch
from . import volume as V, volume_overlap as O
from atlas_tectonics._validation import _arithmetic_sub

ORDER = 12
POSE_LEVEL = 128
_compiled_leaf_factory = None  # set only by _private/integration/geometry/compiled_leaf_jets.install()


# G-PY: jet products by per-coefficient interval classes (T/ck/transforms/gpy_q2_jets.py).
from decimal import Context, Decimal as _GPY_DECIMAL

_GPY_ZERO = (_GPY_DECIMAL(0), _GPY_DECIMAL(0))
_GPY_ZERO_CMP = _GPY_ZERO[0]
# (low corner, high corner) of _Intervals.mul per sign-class pair; mixed x mixed is separate.
_GPY_CORNERS = {(1, 1): ((0, 0), (1, 1)), (1, 2): ((1, 0), (0, 1)), (1, 3): ((1, 0), (1, 1)),
                (2, 1): ((0, 1), (1, 0)), (2, 2): ((1, 1), (0, 0)), (2, 3): ((0, 1), (0, 0)),
                (3, 1): ((0, 1), (1, 1)), (3, 2): ((1, 0), (0, 0))}


def _build_gpy_rows():
    """Precompute 6x6 corner dispatch rows for codes 0=zero-end, 1=pos, 2=neg, 3=mix, 4=pt-pos, 5=pt-neg."""
    base_cls = (0, 1, 2, 3, 1, 2)
    rows = []
    for cx in range(6):
        row = []
        for cy in range(6):
            if cx >= 4 and cy >= 4:
                row.append((0, 0, 0, 0))
            else:
                bcx, bcy = base_cls[cx], base_cls[cy]
                if bcx == 0 or bcy == 0:
                    row.append(None)
                elif bcx == 3 and bcy == 3:
                    row.append(False)
                else:
                    (li, lj), (hi, hj) = _GPY_CORNERS[bcx, bcy]
                    row.append((li, lj, hi, hj))
        rows.append(tuple(row))
    return tuple(rows)


_GPY_ROWS = _build_gpy_rows()


def _gpy_plain(J):
    """True when J is an unsubclassed _Jets settled at construction over plain Decimal _Intervals."""
    return type(J) is _Jets and J._plain_decimal


def _gpy_class(x):
    """(live, point, class) as _Intervals.mul tests them; class 0 = a zero endpoint, 1 > 0, 2 < 0, 3 mixed."""
    if type(x) is not tuple or len(x) != 2 or type(x[0]) is not _GPY_DECIMAL or type(x[1]) is not _GPY_DECIMAL:
        return None
    x0, x1 = x
    if not (x0.is_finite() and x1.is_finite()):
        return None
    if x0.is_zero() or x1.is_zero():
        cls = 0
    elif x0 > 0:
        cls = 1
    elif x1 < 0:
        cls = 2
    else:
        cls = 3
    return (x != _GPY_ZERO, x0 == x1, cls)


def _gpy_zero_corners(lm, hm, x, y):
    """4-corner min/max for _Intervals.mul when at least one operand has a zero endpoint."""
    x0, x1 = x
    y0, y1 = y
    p0 = lm(x0, y0)
    t = lm(x0, y1)
    if t < p0:
        p0 = t
    t = lm(x1, y0)
    if t < p0:
        p0 = t
    t = lm(x1, y1)
    if t < p0:
        p0 = t
    p1 = hm(x0, y0)
    t = hm(x0, y1)
    if t > p1:
        p1 = t
    t = hm(x1, y0)
    if t > p1:
        p1 = t
    t = hm(x1, y1)
    if t > p1:
        p1 = t
    return p0, p1


def _gpy_product(lm, hm, x, kx, y, ky):
    """_Intervals.mul(x, y) from the classes of x and y."""
    if kx[1] and ky[1]:
        return lm(x[0], y[0]), hm(x[0], y[0])
    cx, cy = kx[2], ky[2]
    if cx == 0 or cy == 0:
        return _gpy_zero_corners(lm, hm, x, y)
    if cx == 3 and cy == 3:
        return min(lm(x[0], y[1]), lm(x[1], y[0])), max(hm(x[0], y[0]), hm(x[1], y[1]))
    (li, lj), (hi, hj) = _GPY_CORNERS[cx, cy]
    return lm(x[li], y[lj]), hm(x[hi], y[hj])


def _gpy_mul(J, a, b):
    """J.mul(a, b) for a plain J after its zero/convolution routes, or None for the original."""
    n = ORDER+1
    if type(a) is not tuple or type(b) is not tuple or len(a) != n or len(b) != n:
        return None
    zero = J.zero
    dec = _GPY_DECIMAL
    isf = dec.is_finite
    z_cmp = _GPY_ZERO_CMP
    r0, r1, r2, r3, r4, r5 = _GPY_ROWS
    ka = [None]*n
    kb = [-1]*n
    la_idx = []
    lb_idx = []
    app_a = la_idx.append
    app_b = lb_idx.append
    for i, x in enumerate(a):
        if x is zero:
            continue
        if type(x) is not tuple or len(x) != 2:
            return None
        x0, x1 = x
        if type(x0) is not dec or type(x1) is not dec or not (isf(x0) and isf(x1)):
            return None
        if not x0:
            if not x1:
                continue
            ka[i] = r0
        elif not x1:
            ka[i] = r0
        elif x0 > z_cmp:
            ka[i] = r4 if x0 == x1 else r1
        elif x1 < z_cmp:
            ka[i] = r5 if x0 == x1 else r2
        else:
            ka[i] = r3
        app_a(i)
    for j, y in enumerate(b):
        if y is zero:
            continue
        if type(y) is not tuple or len(y) != 2:
            return None
        y0, y1 = y
        if type(y0) is not dec or type(y1) is not dec or not (isf(y0) and isf(y1)):
            return None
        if not y0:
            if not y1:
                continue
            kb[j] = 0
        elif not y1:
            kb[j] = 0
        elif y0 > z_cmp:
            kb[j] = 4 if y0 == y1 else 1
        elif y1 < z_cmp:
            kb[j] = 5 if y0 == y1 else 2
        else:
            kb[j] = 3
        app_b(j)

    na = len(la_idx)
    nb = len(lb_idx)
    if not na or not nb:
        return (zero,)*n
    I = J.I
    lm, hm, la, ha = I.lo.multiply, I.hi.multiply, I.lo.add, I.hi.add
    z0, z1 = zero

    if na == 1 or nb == 1:
        # One live coefficient: each result coefficient has at most one live pair;
        # it is added to zero by the same two context adds as the full walk.
        result = [zero]*n
        if na == 1:
            ia = la_idx[0]
            x = a[ia]
            row = ka[ia]
            for j in lb_idx:
                k = ia+j
                if k > ORDER:
                    break
                y = b[j]
                spec = row[kb[j]]
                if spec:
                    li, lj, hi, hj = spec
                    p0 = lm(x[li], y[lj])
                    p1 = hm(x[hi], y[hj])
                elif spec is False:
                    p0 = min(lm(x[0], y[1]), lm(x[1], y[0]))
                    p1 = max(hm(x[0], y[0]), hm(x[1], y[1]))
                else:
                    p0, p1 = _gpy_zero_corners(lm, hm, x, y)
                result[k] = (la(z0, p0), ha(z1, p1))
        else:
            jb = lb_idx[0]
            y = b[jb]
            cy = kb[jb]
            for i in la_idx:
                k = i+jb
                if k > ORDER:
                    break
                x = a[i]
                spec = ka[i][cy]
                if spec:
                    li, lj, hi, hj = spec
                    p0 = lm(x[li], y[lj])
                    p1 = hm(x[hi], y[hj])
                elif spec is False:
                    p0 = min(lm(x[0], y[1]), lm(x[1], y[0]))
                    p1 = max(hm(x[0], y[0]), hm(x[1], y[1]))
                else:
                    p0, p1 = _gpy_zero_corners(lm, hm, x, y)
                result[k] = (la(z0, p0), ha(z1, p1))
        return tuple(result)

    result = []
    if na == n and nb == n:
        for k in range(n):
            v0, v1 = z0, z1
            for i in range(k+1):
                j = k-i
                x = a[i]
                y = b[j]
                spec = ka[i][kb[j]]
                if spec:
                    li, lj, hi, hj = spec
                    p0 = lm(x[li], y[lj])
                    p1 = hm(x[hi], y[hj])
                elif spec is False:
                    p0 = min(lm(x[0], y[1]), lm(x[1], y[0]))
                    p1 = max(hm(x[0], y[0]), hm(x[1], y[1]))
                else:
                    p0, p1 = _gpy_zero_corners(lm, hm, x, y)
                v0 = la(v0, p0)
                v1 = ha(v1, p1)
            result.append((v0, v1))
        return tuple(result)

    use_a = na <= nb
    # Walk reverse live_b when nb < na so i = k - j still increases across 0..k.
    iter_idx = la_idx if use_a else lb_idx[::-1]
    for k in range(n):
        v0, v1, live = z0, z1, False
        for idx in iter_idx:
            if use_a:
                i = idx
                if i > k:
                    break
                j = k-i
                cy = kb[j]
                if cy < 0:
                    continue
            else:
                j = idx
                if j > k:
                    continue
                i = k-j
                if ka[i] is None:
                    continue
                cy = kb[j]
            x = a[i]
            y = b[j]
            spec = ka[i][cy]
            if spec:
                li, lj, hi, hj = spec
                p0 = lm(x[li], y[lj])
                p1 = hm(x[hi], y[hj])
            elif spec is False:
                p0 = min(lm(x[0], y[1]), lm(x[1], y[0]))
                p1 = max(hm(x[0], y[0]), hm(x[1], y[1]))
            else:
                p0, p1 = _gpy_zero_corners(lm, hm, x, y)
            v0 = la(v0, p0)
            v1 = ha(v1, p1)
            live = True
        result.append((v0, v1) if live else zero)
    return tuple(result)


def _build_div_spec():
    """Precompute 7x7 corner dispatch rows for codes 0=zero-end, 1=pos, 2=neg, 3=mix, 4=pt-zero, 5=pt-pos, 6=pt-neg."""
    base = (0, 1, 2, 3, 0, 1, 2)
    rows = []
    for cx in range(7):
        row = []
        for cy in range(7):
            if cx >= 4 and cy >= 4:
                row.append((0, 0, 0, 0))
            else:
                bx, by = base[cx], base[cy]
                if bx == 0 or by == 0:
                    row.append(None)
                elif bx == 3 and by == 3:
                    row.append(False)
                else:
                    (li, lj), (hi, hj) = _GPY_CORNERS[bx, by]
                    row.append((li, lj, hi, hj))
        rows.append(tuple(row))
    return tuple(rows)


_GPY_DIV_SPEC = _build_div_spec()


def _is_plain_i(I):
    if type(I) is not _Intervals:
        return False
    idict = I.__dict__
    return (len(idict) == 2 and 'lo' in idict and 'hi' in idict
            and type(I.lo) is Context and type(I.hi) is Context)


def _fast_gpy_div(J, a, b):
    """J.div(a, b) for a plain J, or None for the original."""
    n = ORDER + 1
    if type(a) is not tuple or type(b) is not tuple or len(a) != n or len(b) != n:
        return None
    dec = _GPY_DECIMAL
    isf = dec.is_finite
    z_cmp = _GPY_ZERO_CMP
    div_spec = _GPY_DIV_SPEC
    kb = []
    for y in b:
        if type(y) is not tuple or len(y) != 2:
            return None
        y0, y1 = y
        if type(y0) is not dec or type(y1) is not dec or not (isf(y0) and isf(y1)):
            return None
        if y0 == y1:
            if not y0:
                kb.append(4)
            elif y0 > z_cmp:
                kb.append(5)
            else:
                kb.append(6)
        elif not y0 or not y1:
            kb.append(0)
        elif y0 > z_cmp:
            kb.append(1)
        elif y1 < z_cmp:
            kb.append(2)
        else:
            kb.append(3)
    I = J.I
    lm, hm, la, ha = I.lo.multiply, I.hi.multiply, I.lo.add, I.hi.add
    idiv = I.div
    isub = I.sub
    z0, z1 = J.zero
    b0 = b[0]
    result = []
    kr = []
    for k in range(n):
        t0, t1 = z0, z1
        for i in range(1, k + 1):
            x = b[i]
            y = result[k - i]
            spec = div_spec[kb[i]][kr[k - i]]
            if spec:
                li, lj, hi, hj = spec
                p0 = lm(x[li], y[lj])
                p1 = hm(x[hi], y[hj])
            elif spec is False:
                p0 = min(lm(x[0], y[1]), lm(x[1], y[0]))
                p1 = max(hm(x[0], y[0]), hm(x[1], y[1]))
            else:
                p0, p1 = _gpy_zero_corners(lm, hm, x, y)
            t0 = la(t0, p0)
            t1 = ha(t1, p1)
        value = idiv(isub(a[k], (t0, t1)), b0)
        if type(value) is not tuple or len(value) != 2:
            return None
        v0, v1 = value
        if type(v0) is not dec or type(v1) is not dec or not (isf(v0) and isf(v1)):
            return None
        if v0 == v1:
            kc = 4 if not v0 else (5 if v0 > z_cmp else 6)
        elif not v0 or not v1:
            kc = 0
        elif v0 > z_cmp:
            kc = 1
        elif v1 < z_cmp:
            kc = 2
        else:
            kc = 3
        result.append(value)
        kr.append(kc)
    return tuple(result)


def _context_key(ctx):
    return (ctx.prec, ctx.rounding, ctx.Emin, ctx.Emax, ctx.clamp,
            tuple(sorted((k.__name__, v) for k, v in ctx.traps.items())))


class _Jets:
    def __init__(self, intervals=None, *, budget=None):
        I = _Intervals() if intervals is None else intervals
        self.I = I
        zero = I.point(0)
        self.zero = zero
        self.z = (zero,)*(ORDER+1)
        # Only an explicit owner can admit the extra integer workspace. Other
        # callers, rounded intervals and custom algebras retain the old route.
        self._convolution_budget = budget
        plain_decimal = (
            type(self) is _Jets
            and budget is None
            and (intervals is None or _is_plain_i(I))
            and type(zero) is tuple and len(zero) == 2
            and type(zero[0]) is _GPY_DECIMAL and type(zero[1]) is _GPY_DECIMAL
            and zero[0].is_finite() and zero[1].is_finite()
            and not zero[0] and not zero[1]
        )
        self._plain_decimal = plain_decimal
        if plain_decimal:
            self._interval_key = ('decimal', _context_key(I.lo), _context_key(I.hi))
        elif type(self) is _Jets and budget is None and type(I) is _RationalIntervals and not I.__dict__:
            self._interval_key = ('rational',)
        else:
            self._interval_key = None
        self._plain_jets = self._interval_key is not None

    def constant(self, q):
        return (self.I.point(q),)+(self.zero,)*ORDER

    def add(self, a, b):
        z = self.z
        if a is z or a == z:
            return b
        if b is z or b == z:
            return a
        I = self.I
        if self._plain_decimal:
            la, ha = I.lo.add, I.hi.add
            return tuple((la(x[0], y[0]), ha(x[1], y[1])) for x, y in zip(a, b, strict=False))
        return tuple(I.add(x, y) for x, y in zip(a, b, strict=False))

    def neg(self, a):
        if self._plain_decimal:
            return tuple((q[1].copy_negate(), q[0].copy_negate()) for q in a)
        return tuple(self.I.neg(q) for q in a)

    def sub(self, a, b):
        if self._plain_decimal:
            z = self.z
            if a is z or a == z:
                return tuple((q[1].copy_negate(), q[0].copy_negate()) for q in b)
            if b is z or b == z:
                return a
            I = self.I
            la, ha = I.lo.add, I.hi.add
            return tuple((la(x[0], y[1].copy_negate()), ha(x[1], y[0].copy_negate()))
                         for x, y in zip(a, b, strict=False))
        return self.add(a, self.neg(b))

    def scale(self, a, q):
        if not q:
            return self.z
        if q == 1:
            return a
        I = self.I
        factor = I.point(q)
        if self._plain_decimal and isinstance(a, (tuple, list)):
            dec = _GPY_DECIMAL
            isf = dec.is_finite
            f0, f1 = factor
            if type(f0) is dec and type(f1) is dec and isf(f0) and isf(f1):
                f_z = f0.is_zero() or f1.is_zero()
                if not f_z:
                    lm, hm = I.lo.multiply, I.hi.multiply
                    f_eq = (f0 == f1)
                    f_pos = f0 > 0
                    f_neg = f1 < 0
                    out = []
                    for v in a:
                        if not isinstance(v, (tuple, list)) or len(v) != 2:
                            break
                        v0, v1 = v
                        if type(v0) is not dec or type(v1) is not dec or not (isf(v0) and isf(v1)):
                            break
                        if v0 == v1 and f_eq:
                            out.append((lm(v0, f0), hm(v0, f0)))
                        elif v0.is_zero() or v1.is_zero():
                            out.append(_gpy_zero_corners(lm, hm, v, factor))
                        elif v0 > 0:
                            if f_pos:
                                out.append((lm(v0, f0), hm(v1, f1)))
                            elif f_neg:
                                out.append((lm(v1, f0), hm(v0, f1)))
                            else:
                                out.append((lm(v1, f0), hm(v1, f1)))
                        elif v1 < 0:
                            if f_pos:
                                out.append((lm(v0, f1), hm(v1, f0)))
                            elif f_neg:
                                out.append((lm(v1, f1), hm(v0, f0)))
                            else:
                                out.append((lm(v0, f1), hm(v0, f0)))
                        elif f_pos:
                            out.append((lm(v0, f1), hm(v1, f1)))
                        elif f_neg:
                            out.append((lm(v1, f0), hm(v0, f0)))
                        else:
                            out.append((min(lm(v0, f1), lm(v1, f0)), max(hm(v0, f0), hm(v1, f1))))
                    else:
                        return tuple(out)
        return tuple(I.mul(x, factor) for x in a)

    def mul(self, a, b):
        z = self.z
        if a is z or a == z or b is z or b == z:
            return z
        # Do not repeat the leading equality checks: custom inputs may observe
        # them. Declining an optimisation is not a physical-resource refusal.
        if type(self) is not _Jets:
            return tuple(self._sum(self.I.mul(a[i], b[k-i]) for i in range(k+1)
                         if a[i] != self.zero and b[k-i] != self.zero) for k in range(ORDER+1))
        if (self._convolution_budget is not None
                and type(self.I) is _RationalIntervals
                and sys.implementation.name == 'cpython'
                and type(a) is tuple and type(b) is tuple
                and len(a) == len(b) == ORDER+1
                and all(type(pair) is tuple and len(pair) == 2
                        and type(pair[0]) is type(pair[1]) is Q and pair[0] == pair[1]
                        for jet in (a, b) for pair in jet)):
            # For each coefficient every input occurs at most once. The
            # running denominator divides the product of those denominators;
            # at most 13 products need four extra numerator bits. No large
            # integer arithmetic happens before optional atomic admission.
            bits = 4
            for jet in (a, b):
                bits += sum(pair[0].denominator.bit_length() for pair in jet)
                bits += max(pair[0].numerator.bit_length() for pair in jet)
            digits = (bits+sys.int_info.bits_per_digit-1)//sys.int_info.bits_per_digit
            scratch = 8192+128*(64+digits*sys.int_info.sizeof_digit)
            with self._convolution_budget.try_reserve(
                    scratch, category='exact-jet-convolution') as admitted:
                if admitted:
                    return self._point_convolution(a, b)
        if self._plain_decimal:
            classed = _gpy_mul(self, a, b)
            if classed is not None:
                return classed
        # Same products, same order, same zero start as the line above; each
        # coefficient is compared with zero once instead of once per k.
        zero, multiply, add = self.zero, self.I.mul, self.I.add
        live_a = [x != zero for x in a]
        live_b = [y != zero for y in b]
        result = []
        for k in range(ORDER+1):
            value = zero
            for i in range(k+1):
                if live_a[i] and live_b[k-i]:
                    value = add(value, multiply(a[i], b[k-i]))
            result.append(value)
        return tuple(result)

    def _point_convolution(self, a, b):
        """Exact array-free convolution, called only inside its workspace lease.

        Normalise once per coefficient, not once per product and partial sum.
        The reservation includes completed coefficients until transfer to the
        caller's existing jet owner. Clear extra locals even with a held trace.
        """
        result = []
        numerator = denominator = terms = p = d = q = e = c = common = None
        c_reduced = denominator_reduced = product = left = right = value = None
        try:
            for k in range(ORDER+1):
                numerator, denominator, terms = 0, 1, 0
                for i in range(k+1):
                    if a[i] == self.zero or b[k-i] == self.zero:
                        continue
                    p, d = a[i][0].numerator, a[i][0].denominator
                    q, e = b[k-i][0].numerator, b[k-i][0].denominator
                    c = d*e
                    common = gcd(denominator, c)
                    c_reduced = c//common
                    denominator_reduced = denominator//common
                    product = p*q
                    left = numerator*c_reduced
                    right = product*denominator_reduced
                    numerator = left+right
                    denominator = denominator_reduced*c
                    terms += 1
                if terms:
                    # Reduce before entering Fraction's Python frame, so an
                    # allocation-error traceback there cannot retain our larger
                    # deferred-denominator integers beyond this lease.
                    common = gcd(numerator, denominator)
                    numerator //= common
                    denominator //= common
                    value = Q(numerator, denominator)
                    result.append((value, value))
                else:
                    result.append(self.zero)
            return tuple(result)
        finally:
            result.clear()
            numerator = denominator = terms = p = d = q = e = c = common = None
            c_reduced = denominator_reduced = product = left = right = value = None

    def _sum(self, values):
        result = self.zero
        for value in values:
            result = self.I.add(result, value)
        return result

    def div(self, a, b):
        if self._plain_decimal:
            classed = _fast_gpy_div(self, a, b)
            if classed is not None:
                return classed
        result = []
        for k in range(ORDER+1):
            tail = self._sum(self.I.mul(b[i], result[k-i]) for i in range(1, k+1))
            result.append(self.I.div(self.I.sub(a[k], tail), b[0]))
        return tuple(result)


def _cross(a, b, J):
    return tuple(J.sub(J.mul(a[(j+1) % 3], b[(j+2) % 3]),
                       J.mul(a[(j+2) % 3], b[(j+1) % 3])) for j in range(3))


def _interval_key(J):
    """Hashable key for plain _Jets without convolution budget or overridden arithmetic."""
    return J._interval_key if type(J) is _Jets else None


def _rotated(vector, omega, bounds, J, arena, *, exact=False):
    from . import differential_geometry as G
    posed = G._rotation_boxes(vector, omega, *bounds, POSE_LEVEL, arena)
    local_hoist = ((type(J.I) is _Intervals or type(J.I) is _RationalIntervals)
                   and type(omega) is tuple and len(omega) == 3 and all(type(w) is Q for w in omega))
    ikey = _interval_key(J) if local_hoist else None
    key = (posed, omega, ORDER, ikey) if ikey is not None else None
    entry = None if key is None else G._ROTATION_TABLE.get('b', key)
    columns = entry or [[J.I.outer(lo, hi)] for lo, hi in posed]
    if exact and any(c[0][0] != c[0][1] for c in columns):
        return None
    if entry is not None:
        return entry
    if not local_hoist:
        for k in range(1, ORDER+1):
            previous = [c[-1] for c in columns]
            for j in range(3):
                derivative = J.I.sub(J.I.mul(J.I.point(omega[(j+1) % 3]), previous[(j+2) % 3]),
                                    J.I.mul(J.I.point(omega[(j+2) % 3]), previous[(j+1) % 3]))
                columns[j].append(J.I.mul(derivative, J.I.point(Q(1, k))))
        return tuple(tuple(column) for column in columns)
    # D2 (16 Oct 2026): point() of these two algebras is a pure function of a Fraction,
    # so each omega component and each 1/k is converted once; the same mul/sub calls follow.
    point, mul, sub = J.I.point, J.I.mul, J.I.sub
    rates = (point(omega[0]), point(omega[1]), point(omega[2]))
    for k in range(1, ORDER+1):
        previous = [c[-1] for c in columns]
        inverse = point(Q(1, k))
        for j in range(3):
            derivative = sub(mul(rates[(j+1) % 3], previous[(j+2) % 3]),
                             mul(rates[(j+2) % 3], previous[(j+1) % 3]))
            columns[j].append(mul(derivative, inverse))
    entry = tuple(tuple(column) for column in columns)
    if key is not None:
        G._ROTATION_TABLE.put('b', key, entry)
    return entry


_undecoded_path = object()


def _normal(constraint, bounds, J, arena, *, path=_undecoded_path, preposed_rays=None, exact=False):
    from . import differential_geometry as G
    from . import wall_measures as W
    kind = constraint['kind']
    resolved_path = G._rigid_plane_path(constraint) if path is _undecoded_path else path
    ikey = _interval_key(J)
    cache_kind = (not exact and kind != 'fixed-plane' and ikey is not None
                  and (resolved_path is not None or kind == 'moving-ray-edge')
                  and type(bounds) is tuple and len(bounds) == 2
                  and type(bounds[0]) is Q and type(bounds[1]) is Q
                  and kind in ('rotated-normal', 'snapshot-rotated', 'moving-ray-edge'))
    key = (_constraint_key(constraint), resolved_path, bounds, ORDER, ikey) if cache_kind else None
    if key is not None:
        hit = G._ROTATION_TABLE.get('normal', key)
        if hit is not None:
            result, rot_calls = hit
            for vector, omega, a, b, level in rot_calls:
                G._rotation_boxes(vector, omega, a, b, level, arena)
            return result
    if resolved_path is not None:
        normal, theta, omega = resolved_path
        vector = tuple((q, q) for q in normal)
        rot_calls = []
        if any(theta):
            rot_calls.append((vector, theta, Q(1), Q(1), POSE_LEVEL))
            vector = G._rotation_boxes(vector, theta, Q(1), Q(1), POSE_LEVEL, arena)
        rot_calls.append((vector, omega, bounds[0], bounds[1], POSE_LEVEL))
        normal = _rotated(vector, omega, bounds, J, arena, exact=exact)
        if normal is None:
            return None
        result = normal, Q(0)
        if key is not None:
            G._ROTATION_TABLE.put('normal', key, (result, tuple(rot_calls)))
        return result
    if kind == 'fixed-plane':
        return tuple(J.constant(q) for q in G._load_vec(constraint['normal'])), W._decode(constraint['offset'])
    if kind == 'snapshot-rotated':
        at = W._decode(constraint['snapshot_offset_s'])
        vector, offset = G._constraint_boxes(constraint['constraint'], at, at, POSE_LEVEL, arena)
        normal = _rotated(vector, G._load_vec(constraint['angular_velocity_rad_s']), bounds, J, arena, exact=exact)
        return None if normal is None else (normal, offset)
    if kind == 'moving-ray-edge':
        rays = []
        rot_calls = []
        for index, ray in enumerate(constraint['rays']):
            if preposed_rays is not None:
                (vector, omega_ray, prior_charges, prior_rot_calls), replay = preposed_rays(index)
                if replay and prior_charges:
                    G._replay(arena, prior_charges)
                if prior_rot_calls:
                    rot_calls.extend(prior_rot_calls)
            else:
                vector = tuple((q, q) for q in G._load_vec(ray['direction']))
                for w, dt in G._history(ray.get('prior_rotations', ())):
                    rot_calls.append((vector, w, dt, dt, POSE_LEVEL))
                    vector = G._rotation_boxes(vector, w, dt, dt, POSE_LEVEL, arena)
                omega_ray = G._load_vec(ray['angular_velocity_rad_s'])
            rot_calls.append((vector, omega_ray, bounds[0], bounds[1], POSE_LEVEL))
            rays.append(_rotated(vector, omega_ray, bounds, J, arena))
        if exact:
            a, b = rays
            I = J.I
            for j in range(3):
                # Check k=0 cross product, not each ray, so zero factors keep exact collapse.
                c0 = I.sub(I.mul(a[(j+1) % 3][0], b[(j+2) % 3][0]),
                           I.mul(a[(j+2) % 3][0], b[(j+1) % 3][0]))
                if c0[0] != c0[1]:
                    return None
        result = _cross(*rays, J), Q(0)
        if key is not None:
            G._ROTATION_TABLE.put('normal', key, (result, tuple(rot_calls)))
        return result
    raise V.VolumeError('unsupported physical moving-plane record')


def _line(normal, offset, face, sign, J):
    result = []
    for point in (face[1], face[2], face[0]):
        value = J.z
        for coordinate, coefficient in zip(normal, point):
            value = J.add(value, J.scale(coordinate, coefficient))
        result.append(J.scale(value, sign))
    result[2] = J.sub(result[2], J.constant(sign*offset))
    return tuple(result)


def _constraint_key(record):
    """The exact numbers of a constraint, in a fixed order of fields. No name enters."""
    from . import differential_geometry as D
    from . import wall_measures as W
    kind = record['kind']
    if kind == 'fixed-plane':
        return 0, D._load_vec(record['normal']), W._decode(record['offset'])
    if kind == 'rotated-normal':
        return 1, D._load_vec(record['normal']), D._load_vec(record['angular_velocity_rad_s'])
    if kind == 'snapshot-rotated':
        return (2, W._decode(record['snapshot_offset_s']), D._load_vec(record['angular_velocity_rad_s']),
                _constraint_key(record['constraint']))
    if kind == 'moving-ray-edge':
        return 3, tuple((D._load_vec(ray['direction']), D._load_vec(ray['angular_velocity_rad_s']),
                         D._history(ray.get('prior_rotations', ()))) for ray in record['rays'])
    raise V.VolumeError('an edge constraint of unknown kind has no order')


_EDGE_CLASS = {'cone': 0, 'flow': 1, 'interface': 2, 'rectangle': 3, 'voxel': 4, 'certified-physical-origin': 5}


def _edge_order(constraints, literals):
    """A-16 (geometric order): the key of every sort over active edges, made once a call. A string name sorts by
    its constraint's numbers and sign, then by its place in ``literals`` (only names of one record and one sign get that
    far: they are one line, so the place decides only which name fills a cache first); a tuple label by its class. No
    name text and no set order enters."""
    keys = {}
    for position, (name, sign) in enumerate(literals):
        keys.setdefault(name, (0, _constraint_key(constraints[name]), sign, position))

    def order(name):
        if isinstance(name, tuple):
            edge_class = _EDGE_CLASS.get(name[0])
            return (1, edge_class, *name[1:])
        key = keys.get(name)
        return key
    return order


def _active_intersection(line, active, line_for, J, removable=None, *, order, ordered_all=None, ordered_rank=None):
    """Intersect two actual edge lines, only with a closed-interval inverse.

    A shrinking edge can have coincident endpoint vertices at t=0 although
    its supporting line intersects the new cut regularly. Cramer's rule
    avoids the removable 0/0 in endpoint interpolation. If the original
    determinant vanishes at the initial time, an optional exact algebraic
    cancellation may supply a closed-interval regular continuation. Prefer
    that identity even on leaves away from zero: the unreduced quotient can
    have artificial interval derivative growth despite a nonzero denominator.
    Neither route infers a shared edge from proximity.
    """
    if removable is not None:
        regular = removable()
        if regular is not None:
            return regular
    if ordered_rank is not None:
        n_act = len(active)
        if n_act == 0:
            names = ()
        elif n_act == 1:
            a = next(iter(active))
            names = (a,) if a in ordered_rank else ()
        elif n_act == 2:
            a, b = active
            ra, rb = ordered_rank.get(a), ordered_rank.get(b)
            if ra is not None and rb is not None:
                names = (a, b) if ra < rb else (b, a)
            elif ra is not None:
                names = (a,)
            elif rb is not None:
                names = (b,)
            else:
                names = ()
        else:
            names = sorted((n for n in active if n in ordered_rank), key=ordered_rank.__getitem__)
    elif ordered_all is not None:
        names = (n for n in ordered_all if n in active)
    else:
        names = sorted(active, key=order)
    j_mul, j_sub, j_neg, j_div = J.mul, J.sub, J.neg, J.div
    l0, l1, l2 = line[0], line[1], line[2]
    use_z_fast = type(J) is _Jets and J._plain_jets
    if not use_z_fast:
        for name in names:
            edge = line_for(name)
            determinant = j_sub(j_mul(l0, edge[1]), j_mul(l1, edge[0]))
            if determinant[0][0] <= 0 <= determinant[0][1]:
                continue
            return (
                j_div(j_sub(j_mul(l1, edge[2]), j_mul(l2, edge[1])), determinant),
                j_div(j_sub(j_mul(l2, edge[0]), j_mul(l0, edge[2])), determinant),
            )
        return None
    jz = J.z
    l0_z = (l0 == jz)
    l1_z = (l1 == jz)
    l2_z = (l2 == jz)
    for name in names:
        edge = line_for(name)
        e0, e1, e2 = edge[0], edge[1], edge[2]
        e0_z = (e0 == jz)
        e1_z = (e1 == jz)
        p0 = jz if (l0_z or e1_z) else j_mul(l0, e1)
        q0 = jz if (l1_z or e0_z) else j_mul(l1, e0)
        if p0 is jz and q0 is jz:
            continue
        determinant = j_neg(q0) if p0 is jz else (p0 if q0 is jz else j_sub(p0, q0))
        if determinant[0][0] <= 0 <= determinant[0][1]:
            continue
        e2_z = (e2 == jz)
        px = jz if (l1_z or e2_z) else j_mul(l1, e2)
        qx = jz if (l2_z or e1_z) else j_mul(l2, e1)
        num_x = (j_neg(jz) if qx is jz else j_neg(qx)) if px is jz else ((j_neg(jz) if px == jz else px) if qx is jz else j_sub(px, qx))
        x = j_div(num_x, determinant)
        py = jz if (l2_z or e0_z) else j_mul(l2, e0)
        qy = jz if (l0_z or e2_z) else j_mul(l0, e2)
        num_y = (j_neg(jz) if qy is jz else j_neg(qy)) if py is jz else ((j_neg(jz) if py == jz else py) if qy is jz else j_sub(py, qy))
        return x, j_div(num_y, determinant)
    return None


def _endpoint_departure(coefficients, derivatives, upper_time, J):
    """Exact signed Taylor prefix plus a rigorously enclosed remainder.

    For t>=0, a same-sign prefix and remainder certify that sign without
    discarding any small nonzero lower term. A negative result is strict only
    on t>0; the numerical enclosure still contains the exact f(0)=0. Mixed
    signs retain the enclosure but do not license a departure classification.
    Coefficients and derivative jets must have the SAME plane orientation.
    """
    bound = None
    prefix = J.zero
    positive = negative = False
    for degree in range(1, ORDER+1):
        coefficient = coefficients[degree-1]
        if degree == 1 and coefficient != 0:
            break
        positive = positive or coefficient > 0
        negative = negative or coefficient < 0
        if positive and negative:
            break
        if coefficient:
            prefix = J.I.add(prefix, J.I.mul(J.I.point(coefficient),
                J.I.outer(0, upper_time**(degree-1))))
        derivative = derivatives[degree]
        current = J.I.add(prefix, J.I.mul(
            J.I.outer(0, upper_time**degree), derivative))
        bound = current if bound is None else (max(bound[0], current[0]), min(bound[1], current[1]))
        if not positive and derivative[1] <= 0 and (negative or derivative[1] < 0):
            return bound, False
        if not negative and derivative[0] >= 0 and (positive or derivative[0] > 0):
            return bound, True
        if positive and derivative[1] < 0 or negative and derivative[0] > 0:
            break  # Opposing terms require a real crossing/sign proof, not this rule.
    return bound, None


def _fixed_corner_predicate(record, face, arena, *, rigid_path):
    """Signed value at an exact rectangle corner fixed by the actual pose.

    This is not incidence: tiny nonzero values retain their exact sign. Two
    unambiguous rectangle coordinates locate the physical point. Each of the
    authoritative rigid path's rotations must fix that point; otherwise this
    predicate declines. The caller intersects every returned jet coefficient.
    """
    from . import differential_geometry as G
    paths, corners, cache = {}, {}, {}
    zero = (Q(0),)*3
    def value(name, active, J):
        if name not in record['constraints']:
            return None
        ends = tuple(tuple(end for end in range(2) if ('rectangle', axis, end) in active)
                     for axis in range(2))
        if any(len(row) != 1 for row in ends):
            return None
        ends = tuple(row[0] for row in ends)
        if name not in paths:
            constraint = record['constraints'][name]
            if constraint['kind'] == 'fixed-plane':
                path = (G._load_vec(constraint['normal']), zero, zero, G.W._decode(constraint['offset']))
            else:
                rigid = rigid_path(constraint)
                path = None if rigid is None else (*rigid, Q(0))
            arena.keep(() if path is None else tuple(q for vector in path[:3] for q in vector)+(path[3],),
                       1 if path is None else 4)
            paths[name] = path
        path = paths[name]
        if path is None:
            return None
        key = name, ends
        if key not in cache:
            normal, theta, omega, offset = path
            values = (*normal, *theta, *omega, offset, *(q for row in face[:3] for q in row),
                      *(q for row in face[4] for q in row))
            arena.work(128)
            with V._work(values, arena.resource, convert_values=False):
                if ends not in corners:
                    u, v = (face[4][axis][end] for axis, end in enumerate(ends))
                    point = tuple(face[0][j]+u*face[1][j]+v*face[2][j] for j in range(3))
                    arena.keep(point, 1)
                    corners[ends] = point
                point = corners[ends]
                constant = None if any(O._cross(theta, point)) or any(O._cross(omega, point)) else O._dot(normal, point)-offset
                arena.keep(() if constant is None else (constant,), 1)
                cache[key] = constant
        return None if cache[key] is None else J.constant(cache[key])
    return value


def _shared_rotation_predicate(record, face, arena, *, order, rigid_path, ordered_edges=None):
    """Correlated value for shared-pose moving planes on a fixed Cartesian face w.x=h_w.

    One same-pose homogeneous plane m and rectangle edge e.x=h_e give
    n.x=((h_e*w-h_w*e).R*(m0 cross n0))/(e.(w cross m)). Two same-pose
    homogeneous planes m1, m2 meet the face at x=h_w*(m1 cross m2)/(w.(m1 cross m2)),
    giving n.x=h_w*(n0.(m10 cross m20))/(w.R*(m10 cross m20)), exactly zero only
    when n contains the m1, m2 line. Small cross products are taken in exact
    initial coordinates before rotation, so near-parallel determinants stay nonzero.
    """
    from . import differential_geometry as G
    w = face[3]
    hw = O._dot(face[0], w)
    paths, pairs, targets = {}, {}, {}
    def path(name):
        if name not in paths:
            decoded = rigid_path(record['constraints'][name])
            arena.keep(() if decoded is None else tuple(q for vector in decoded for q in vector),
                       1 if decoded is None else 4)
            paths[name] = decoded
        return paths[name]
    def rotate(vector, theta, omega, bounds, J):
        posed = tuple((q, q) for q in vector)
        if any(theta):
            posed = G._rotation_boxes(posed, theta, Q(1), Q(1), POSE_LEVEL, arena)
        return _rotated(posed, omega, bounds, J, arena)
    def dot(vector, weights, J):
        total = J.z
        for jet, weight in zip(vector, weights):
            total = J.add(total, J.scale(jet, weight))
        return total
    def value(name, active, bounds, J):
        if name not in record['constraints']:
            return None
        new = path(name)
        if new is None:
            return None
        theta, omega = new[1:]
        ordered_active = (tuple(e for e in ordered_edges if e in active)
                          if ordered_edges is not None else sorted(active, key=order))
        for edge in ordered_active:
            if not (isinstance(edge, tuple) and len(edge) == 3 and
                    edge[0] == 'rectangle'):
                continue
            _, axis, end = edge
            e = face[1+axis]
            h = O._dot(e, face[0])+face[4][axis][end] if hw == 0 else None    # offset faces cache h in targets
            for old_name in ordered_active:
                if old_name not in record['constraints']:
                    continue
                old = path(old_name)
                if old is None or old[1:] != new[1:]:
                    continue
                key = name, old_name
                if key not in pairs:
                    arena.work(128)
                    with V._work((*old[0], *new[0]), arena.resource, convert_values=False):
                        cross = O._cross(old[0], new[0])
                        arena.keep(cross, 1)
                        pairs[key] = cross
                cross = pairs[key]
                # Exact parallel planes are already covered by incidence.
                if not any(cross):
                    continue
                moving = rotate(old[0], theta, omega, bounds, J)
                w_cross_m = tuple(J.sub(J.scale(moving[(j+2) % 3], w[(j+1) % 3]),
                    J.scale(moving[(j+1) % 3], w[(j+2) % 3])) for j in range(3))
                denominator = dot(w_cross_m, e, J)
                if denominator[0][0] <= 0 <= denominator[0][1]:
                    continue
                # A singular/uncertain vertex cannot use this identity; do
                # not spend another rotation workspace on its numerator.
                determinant = rotate(cross, theta, omega, bounds, J)
                if hw == 0:
                    target = w
                else:
                    target = targets.get(edge)
                    if target is None:
                        h = O._dot(e, face[0])+face[4][axis][end]
                        with V._work((hw, h, *w, *e), arena.resource, convert_values=False):
                            target = tuple(h*w[j]-hw*e[j] for j in range(3))
                            arena.keep(target, 1)
                            targets[edge] = target
                numerator = dot(determinant, target, J)
                arena.work(64*(ORDER+1)**2)
                quotient = J.div(numerator, denominator)
                return J.scale(quotient, h) if hw == 0 else quotient
        if hw == 0:
            return None
        homos = [(edge, old) for edge in ordered_active if edge in record['constraints']
                 for old in (path(edge),) if old is not None and old[1:] == new[1:]]
        for (first_name, first), (second_name, second) in combinations(homos, 2):
            key = name, first_name, second_name
            if key not in pairs:
                arena.work(128)
                with V._work((*first[0], *second[0], *new[0], hw), arena.resource, convert_values=False):
                    cross = O._cross(first[0], second[0])
                    scalar = hw*O._dot(new[0], cross) if any(cross) else Q(0)
                    arena.keep((*cross, scalar), 1)
                    pairs[key] = (cross, scalar)
            cross, scalar = pairs[key]
            if not any(cross):
                continue
            direction = rotate(cross, theta, omega, bounds, J)
            denominator = dot(direction, w, J)
            if denominator[0][0] <= 0 <= denominator[0][1]:
                continue
            if not scalar:
                return J.z
            arena.work(64*(ORDER+1)**2)
            return J.div(J.constant(scalar), denominator)
        return None
    return value


_PHYSICAL_ORIGIN = ('certified-physical-origin',)


def _strict_interior_sign(value, bounds):
    """A weak closed bound plus strict monotonicity proves an interior sign.

    This changes topology metadata only. A point-time query or a derivative
    containing zero cannot establish this proof, however small its width.
    """
    if bounds[0] >= bounds[1] or value[1][0] <= 0 <= value[1][1]:
        return None
    if value[0][0] >= 0:
        return True
    if value[0][1] <= 0:
        return False
    return None


def _time_event_split(bounds, reference, derivative, arena):
    """An interior subdivision hint, never a root or topology certificate.

    A midpoint Newton estimate can put the next cut near a moving vertex
    event instead of spending many dyadic leaves finding it. Both resulting
    CLOSED intervals are still evaluated and certified independently. An
    inaccurate hint cannot discard time, select a sign or grant acceptance.
    Zero-containing derivatives and out-of-interval estimates use bisection.
    The hint is placed on a 16-bit relative dyadic grid so repeated Newton
    ratios do not multiply huge rational denominators in rotation bounds.
    This grid chooses work only; it is not an accuracy or geometry tolerance.
    """
    values = tuple(Q(q) for q in (*bounds, *reference, *derivative))
    arena.work(64)
    with V._work(values, arena.resource, convert_values=False):
        a, b, lo, hi, dlo, dhi = values
        if a >= b or dlo <= 0 <= dhi:
            return None
        split = (a+b)/2-(lo+hi)/(dlo+dhi)
        if not a < split < b:
            return None
        subdivisions = 1 << 16
        position = (split-a)/(b-a)*subdivisions
        index = max(1, min(subdivisions-1, round(position)))
        split = a+(b-a)*Q(index, subdivisions)
        arena.keep((split,), 1)
        return split


def _homogeneous_origin_proof(record, face, arena):
    """Exact physical origin and the cuts which contain it for all time.

    No pair of plane identities by itself locates a vertex at the origin:
    coincident planes can contain an entire non-origin edge. The caller tags
    only a constructed origin or an exactly authored rectangle corner.
    """
    from . import wall_measures as W
    values = tuple(q for vector in face[:4] for q in vector)
    values += tuple(q for pair in face[4] for q in pair)
    arena.work(64*(len(record['constraints'])+5))
    with V._work(values, arena.resource, convert_values=False):
        if O._dot(face[0], face[3]) != 0:
            return None
        point = tuple(-O._dot(face[0], tangent) for tangent in face[1:3])
        if not all(lo <= q <= hi for q, (lo, hi) in zip(point, face[4])):
            return None
        arena.keep(point, 1)
    def homogeneous(constraint):
        if constraint['kind'] == 'snapshot-rotated':
            return homogeneous(constraint['constraint'])
        if constraint['kind'] in ('moving-ray-edge', 'rotated-normal'):
            return True
        return constraint['kind'] == 'fixed-plane' and W._decode(constraint['offset']) == 0
    names = {name for name, constraint in record['constraints'].items() if homogeneous(constraint)}
    for axis in range(2):
        for end in range(2):
            # Physical offset is tangent.origin + local boundary, not just
            # the local rectangle coordinate (the chart need not be centred).
            if face[4][axis][end] == point[axis]:
                names.add(('rectangle', axis, end))
    return point, frozenset(names)


def _origin_crossing(proof, line_for, J, arena, bounds=None):
    """Called only for strictly opposite open-interval endpoint signs.

    A retained homogeneous edge and a new homogeneous cut then cannot be
    coincident on the open interval. Their unique intersection is the exact
    origin, also its continuous limit at a degenerate time endpoint.
    The retained edge's face normal remains nonzero on the closed interval.
    A new cut may vanish exactly at a time endpoint: the caller's opposite
    strict signs prove its nonzero normal and independence in the open
    interval. A point-time query cannot borrow this limiting construction.
    """
    if proof is None:
        return None
    point, names = proof
    origin = tuple(J.constant(q) for q in point)
    def nonzero(line):
        return any(q[0][0] > 0 or q[0][1] < 0 for q in line[:2])
    def crossing(identity, active, *, strict_crossing=False):
        arena.work(32*(len(active)+1))
        open_crossing = strict_crossing and bounds is not None and bounds[0] < bounds[1]
        if identity not in names or not (nonzero(line_for(identity)) or open_crossing):
            return None
        if any(name in names and nonzero(line_for(name)) for name in active):
            return origin
        return None
    return crossing


def _clip(poly, line, identity, J, incidence=None, guard=None, classification=None, intersection=None,
          origin_crossing=None):
    n_poly = len(poly)
    if not n_poly:
        return ()
    jz = J.z
    j_add, j_mul, j_sub, j_div = J.add, J.mul, J.sub, J.div
    l0, l1, l2 = line[0], line[1], line[2]
    orig_tok = _PHYSICAL_ORIGIN

    previous = poly[-1]
    p2 = previous[2]
    if identity in p2:
        old = jz
    else:
        proved_prev = incidence is not None and bool(incidence(identity, p2))
        old = jz if proved_prev else j_add(j_add(j_mul(l0, previous[0]), j_mul(l1, previous[1])), l2)
    if guard is not None:
        old = guard(identity, n_poly - 1, n_poly, old, p2)
    proved_cls = classification(identity, n_poly - 1, n_poly) if classification is not None else None
    if proved_cls is not None:
        old_inside = proved_cls
    elif old[0][0] >= 0:
        old_inside = True
    elif old[0][1] < 0:
        old_inside = False
    else:
        raise _Branch()

    out = []
    tag_last = False
    last_idx = n_poly - 1
    for index, point in enumerate(poly):
        p2 = point[2]
        if identity in p2:
            current, proved = jz, None
        else:
            proved = incidence is not None and bool(incidence(identity, p2))
            current = jz if proved else j_add(j_add(j_mul(l0, point[0]), j_mul(l1, point[1])), l2)
        if guard is not None:
            current = guard(identity, index, n_poly, current, p2)
        proved_cls = classification(identity, index, n_poly) if classification is not None else None
        if proved_cls is not None:
            current_inside = proved_cls
        elif current[0][0] >= 0:
            current_inside = True
        elif current[0][1] < 0:
            current_inside = False
        else:
            raise _Branch()
        skip_on_cut = False
        if current_inside != old_inside:
            # An exactly on-cut endpoint IS the crossing, including when the
            # other endpoint departs only on the open time interval. Retain
            # all its incidence identities; interpolating would form 0/0.
            on_cut = previous if old == jz else point if current == jz else None
            if on_cut is point and current_inside:
                skip_on_cut = True
            elif on_cut is previous and old_inside:
                skip_on_cut = True
                if index > 0:
                    out[-1] = (*out[-1][:2], out[-1][2] | {identity})
                else:
                    tag_last = True
            if not skip_on_cut:
                active = on_cut[2] if on_cut is not None else (previous[2] & p2) - {orig_tok}
                crossing = on_cut[:2] if on_cut is not None else None
                if crossing is None and origin_crossing is not None:
                    old_strict = (
                        True if (old[0][0] > 0 if old_inside else old[0][1] < 0)
                        else (classification(identity, (index - 1) % n_poly, n_poly) is old_inside
                              if classification is not None else False)
                    )
                    if old_strict:
                        cur_strict = (
                            True if (current[0][0] > 0 if current_inside else current[0][1] < 0)
                            else (classification(identity, index, n_poly) is current_inside
                                  if classification is not None else False)
                        )
                        if cur_strict:
                            crossing = origin_crossing(identity, active, strict_crossing=True)
                            if crossing is not None:
                                active = active | {orig_tok}
                if crossing is None and intersection is not None:
                    crossing = intersection(line, active)
                if crossing is None:
                    fraction = j_div(old, j_sub(old, current))
                    crossing = (
                        j_add(previous[0], j_mul(fraction, j_sub(point[0], previous[0]))),
                        j_add(previous[1], j_mul(fraction, j_sub(point[1], previous[1]))),
                    )
                out.append((*crossing, active | {identity}))
        if current_inside:
            # An explicit identity bypassed the first proof, so keep its first call here.
            if proved is None:
                proved = incidence is not None and incidence(identity, p2)
            if proved or skip_on_cut or (index == last_idx and tag_last):
                out.append((*point[:2], p2 | {identity}))
            else:
                out.append(point)
        previous, old, old_inside = point, current, current_inside
    if len(out) < 3 or (all(identity in p[2] for p in out) and (l0[0][0] > 0 or l0[0][1] < 0 or l1[0][0] > 0 or l1[0][1] < 0)):
        return ()
    return tuple(out)


def _invariant_edge_plane(constraint, arena, *, decoded_key=None):
    """Unoriented plane only: differential coaxial rays may reverse its normal.

    Every retained rotation must preserve the exact plane through both initial
    rays. The caller must still prove actual active-line independence and a
    nonzero actual edge normal over its closed time interval. This result must
    never replace a physical halfspace or its time-dependent sign.
    """
    from . import differential_geometry as G
    tag = decoded_key[0] if decoded_key is not None else None
    kind = constraint['kind'] if decoded_key is None else None
    if tag == 2 or kind == 'snapshot-rotated':
        normal = _invariant_edge_plane(
            constraint['constraint'], arena, decoded_key=decoded_key[3] if decoded_key is not None else None)
        if normal is None:
            return None
        omega = decoded_key[2] if decoded_key is not None else G._load_vec(constraint['angular_velocity_rad_s'])
        with V._work((*normal, *omega), arena.resource, convert_values=False):
            return None if any(O._cross(normal, omega)) else normal
    if tag != 3 and kind != 'moving-ray-edge':
        return None
    if decoded_key is not None:
        directions = tuple(d for d, _, _ in decoded_key[1])
        rotations = tuple(w for _, vel, history in decoded_key[1] for w in (*(w for w, _ in history), vel))
    else:
        rays = constraint['rays']
        directions = tuple(G._load_vec(ray['direction']) for ray in rays)
        rotations = tuple(w for ray in rays for w in
            (*tuple(w for w, _ in G._history(ray.get('prior_rotations', ()))),
             G._load_vec(ray['angular_velocity_rad_s'])))
    arena.work(128)
    with V._work(tuple(q for v in (*directions, *rotations) for q in v), arena.resource, convert_values=False):
        normal = O._cross(*directions)
        if not any(normal) or any(any(O._cross(normal, w)) for w in rotations):
            return None
        arena.keep(tuple(normal), 1)
        return normal


def _incidence_proof(record, face, arena, *, order, rigid_path, ordered_edges=None):
    """Exact moving-plane incidence, including invariant rectangle edges.

    Three planes sharing one actual rigid pose retain their constant linear
    relations. An invariant plane can use that same pose. This proves a new
    plane contains an existing two-plane intersection; it does not merge two
    nearby cuts or infer coincidence from a small interval residual.
    """
    from . import differential_geometry as G
    zero = (Q(0),)*3
    paths, unoriented = {}, set()
    for name, constraint in record['constraints'].items():
        path = rigid_path(constraint)
        if path is not None:
            paths[name] = (*path, Q(0))
        elif constraint['kind'] == 'fixed-plane':
            paths[name] = (G._load_vec(constraint['normal']), zero, zero,
                           G.W._decode(constraint['offset']))
        else:
            normal = _invariant_edge_plane(constraint, arena)
            if normal is not None:
                paths[name] = (normal, zero, zero, Q(0))
                unoriented.add(name)
    for axis in range(2):
        for end in range(2):
            normal = face[1+axis]
            paths[('rectangle', axis, end)] = (normal, zero, zero,
                O._dot(normal, face[0])+face[4][axis][end])
    cache = {}
    def contains(name, active, line_for=None, J=None):
        if name not in paths:
            return False
        edges = tuple(e for e in ordered_edges if e in active) if ordered_edges is not None else sorted(active, key=order)
        # One retained edge is sufficient when its complete physical plane
        # coincides with this cut. This is only an on-plane predicate: signs
        # and the actual time-dependent normals remain unchanged. In
        # particular, an offset fixed face does not require a second moving
        # edge merely to recognise its exactly authored rectangle boundary.
        for edge in edges:
            if edge not in paths:
                continue
            key = ('coincident-edge', name, edge)
            if key not in cache:
                arena.work(64)
                items = paths[name], paths[edge]
                values = tuple(q for n, t, w, d in items for q in (*n, *t, *w, d))
                proved = False
                with V._work(values, arena.resource, convert_values=False):
                    n, a = items[0][0], items[1][0]
                    if any(n) and any(a):
                        pivot = next(i for i, q in enumerate(a) if q)
                        scale = n[pivot]/a[pivot]
                        if (scale and all(n[i] == scale*a[i] for i in range(3)) and
                                items[0][3] == scale*items[1][3]):
                            proved = any(all((t == theta and w == omega) or
                                (not any(O._cross(m, t)) and not any(O._cross(m, w)) and
                                 not any(O._cross(m, theta)) and not any(O._cross(m, omega)))
                                for m, t, w, _ in items) for _, theta, omega, _ in items)
                cache[key] = proved
            if cache[key]:
                inferred = unoriented & {name, edge}
                if inferred and (line_for is None or J is None or not all(
                        any(q[0][0] > 0 or q[0][1] < 0 for q in line_for(item)[:2])
                        for item in inferred)):
                    continue
                return True
        for first, second in combinations(edges, 2):
            if first not in paths or second not in paths:
                continue
            key = name, first, second
            if key not in cache:
                arena.work(128)
                items = (paths[name], paths[first], paths[second])
                values = tuple(q for n, t, w, d in items for q in (*n, *t, *w, d))
                proved = False
                with V._work(values, arena.resource, convert_values=False):
                    for _, theta, omega, _ in items:
                        if not all((t == theta and w == omega) or
                            (not any(O._cross(n, t)) and not any(O._cross(n, w)) and
                             not any(O._cross(n, theta)) and not any(O._cross(n, omega)))
                            for n, t, w, _ in items):
                            continue
                        n, a, b = (item[0] for item in items)
                        for i, j in ((0, 1), (0, 2), (1, 2)):
                            determinant = a[i]*b[j]-a[j]*b[i]
                            if not determinant:
                                continue
                            alpha = (n[i]*b[j]-n[j]*b[i])/determinant
                            beta = (a[i]*n[j]-a[j]*n[i])/determinant
                            proved = (all(n[k] == alpha*a[k]+beta*b[k] for k in range(3)) and
                                      items[0][3] == alpha*items[1][3]+beta*items[2][3])
                            break
                        if proved:
                            break
                cache[key] = proved
            if cache[key]:
                inferred = unoriented & {name, first, second}
                if inferred:
                    if line_for is None or J is None:
                        continue
                    # The physical lines, not the surrogate unoriented plane,
                    # establish a unique vertex and exclude a zero/reversing
                    # normal throughout this particular closed time interval.
                    a, b = line_for(first), line_for(second)
                    det = J.sub(J.mul(a[0], b[1]), J.mul(a[1], b[0]))[0]
                    if not (det[0] > 0 or det[1] < 0):
                        continue
                    if not all(any(q[0][0] > 0 or q[0][1] < 0
                                   for q in line_for(item)[:2]) for item in inferred):
                        continue
                return True
        return False
    return contains


_FIXED_FACE_SECTION = ('fixed-face-ray-section',)


def _shared_ray_paths(record, face=None, arena=None, *, rigid_path=None, decoded_key=None):
    """Exact symbolic rays retained by edges, including frozen older edges.

    A shared ray normally requires two independent active face lines. If the
    ray itself lies in the fixed face, one nonzero retained face line suffices:
    both homogeneous cuts restrict to that same one-dimensional ray line.
    Ordered rotations remain distinct except for a proved stationary axis:
    every prior/current rotation must individually preserve the original ray.
    No approximate endpoint or cancellation of nonparallel turns is used.
    """
    from . import differential_geometry as G
    rays_memo = {}
    def rays(constraint, key=None):
        cid = id(constraint)
        if cid in rays_memo:
            return rays_memo[cid]
        if key is None and decoded_key is not None:
            key = decoded_key(constraint)
        tag = key[0] if key is not None else None
        kind = constraint['kind'] if key is None else None
        if tag == 3 or kind == 'moving-ray-edge':
            raw = key[1] if key is not None else (
                (G._load_vec(ray['direction']), G._load_vec(ray['angular_velocity_rad_s']),
                 G._history(ray.get('prior_rotations', ()))) for ray in constraint['rays'])
            result = []
            for direction, velocity, prior in raw:
                scale = next(q for q in direction if q)
                direction = tuple(q/scale for q in direction)
                history = tuple(tuple(q*dt if q else Q(0) for q in w) for w, dt in prior if dt and any(w))
                result.append((direction, history, velocity))
            out = frozenset(result)
        elif tag == 2 or kind == 'snapshot-rotated':
            _, at, current, inner = key if key is not None else (
                2, G.W._decode(constraint['snapshot_offset_s']),
                G._load_vec(constraint['angular_velocity_rad_s']), None)
            out = frozenset((direction, history+((tuple(q*at if q else Q(0) for q in w),) if at and any(w) else ()), current)
                            for direction, history, w in rays(constraint['constraint'], inner))
        else:
            out = frozenset()
        rays_memo[cid] = out
        return out
    def stationary(path):
        direction, history, omega = path
        values = (*direction, *(q for vector in (*history, omega) for q in vector))
        def proved():
            return all(not any(O._cross(direction, vector)) for vector in (*history, omega))
        if arena is None:
            constant = proved()
        else:
            arena.work(32*(len(history)+1))
            with V._work(values, arena.resource, convert_values=False):
                constant = proved()
        return (direction, (), (Q(0),)*3) if constant else path
    result = {name: frozenset(stationary(path) for path in rays(constraint))
              for name, constraint in record['constraints'].items()}
    known = frozenset().union(*result.values())
    # A moving plane may contain a known ray without having been authored
    # from that ray. Preserve exact common rigid action: R*n dot R*r is
    # n dot r. Ordered ray rotations may be summed ONLY after proving all
    # retained actions commute; equal vector sums alone are not authority.
    for name, constraint in record['constraints'].items():
        if arena is not None:
            arena.work(64*(len(known)+1))
        plane = G._rigid_plane_path(constraint) if rigid_path is None else rigid_path(constraint)
        if plane is None:
            continue
        normal, theta, omega = plane
        contained = []
        for ray in known:
            direction, history, velocity = ray
            if velocity != omega:
                continue
            values = (*normal, *theta, *omega, *direction,
                      *(q for vector in history for q in vector))
            def common_action():
                if O._dot(normal, direction) != 0:
                    return False
                vectors = (*history, theta, omega)
                axis = next((v for v in vectors if any(v)), (Q(0),)*3)
                if any(any(O._cross(axis, v)) for v in vectors):
                    return False
                return tuple(sum((v[j] for v in history), Q(0)) for j in range(3)) == theta
            if arena is None:
                proved = common_action()
            else:
                with V._work(values, arena.resource, pairs=4*(len(history)+1), convert_values=False):
                    proved = common_action()
            if proved:
                contained.append(ray)
        if contained:
            if arena is not None:
                arena.keep((), len(contained))
            result[name] = result.get(name, frozenset()) | frozenset(contained)
    rectangle_axes = set()
    fixed = {}
    for name, c in record['constraints'].items():
        if c['kind'] == 'fixed-plane':
            key = None if decoded_key is None else decoded_key(c)
            fixed[name] = (key[1], key[2]) if key is not None else (G._load_vec(c['normal']), G.W._decode(c['offset']))
    if arena is not None:
        # A declared moving edge may retain one exact unoriented plane even
        # though its authored rays move within it. Other known ray paths can
        # then be proved contained without claiming their histories identical.
        for name, constraint in record['constraints'].items():
            if name not in fixed:
                normal = _invariant_edge_plane(
                    constraint, arena, decoded_key=None if decoded_key is None else decoded_key(constraint))
                if normal is not None:
                    fixed[name] = (normal, Q(0))
    if face is not None:
        fixed[_FIXED_FACE_SECTION] = (face[3], O._dot(face[3], face[0]))
        for axis in range(2):
            for end in range(2):
                normal = face[1+axis]
                fixed[('rectangle', axis, end)] = (normal, O._dot(normal, face[0])+face[4][axis][end])
                if (fixed[_FIXED_FACE_SECTION][1] == 0 and
                        fixed[('rectangle', axis, end)][1] == 0):
                    # The intersection of these TWO exact fixed planes is
                    # a complete stationary axis, not a rounded corner ray.
                    direction = O._cross(face[3], normal)
                    if any(direction):
                        scale = next(q for q in direction if q)
                        direction = tuple(q/scale for q in direction)
                        if arena is not None:
                            arena.keep(direction, 1)
                        rectangle_axes.add((direction, (), (Q(0),)*3))
    known = known | frozenset(rectangle_axes)
    if rectangle_axes:
        for name, constraint in record['constraints'].items():
            path = G._rigid_plane_path(constraint) if rigid_path is None else rigid_path(constraint)
            if path is None:
                continue
            normal, theta, omega = path
            if arena is not None:
                arena.work(64*(len(rectangle_axes)+1))
            for ray in rectangle_axes:
                def contains_axis():
                    return O._dot(normal, ray[0]) == 0 and not any(O._cross(theta, ray[0])) and not any(O._cross(omega, ray[0]))
                if arena is None:
                    proved = contains_axis()
                else:
                    with V._work((*normal, *theta, *omega, *ray[0]), arena.resource, convert_values=False):
                        proved = contains_axis()
                if proved:
                    result[name] = result.get(name, frozenset()) | {ray}
    for name, (normal, offset) in fixed.items():
        if offset != 0:
            continue
        # A through-origin invariant plane contains the complete ray path,
        # not just its initial sample. Every ordered rotation must preserve
        # that plane; nearby rays and nonparallel rotation axes do not qualify.
        if arena is not None:
            arena.work(64*(len(known)+1))
        contained = []
        for ray in known:
            values = (*normal, *ray[0], *(q for vector in (*ray[1], ray[2]) for q in vector))
            def includes():
                return O._dot(normal, ray[0]) == 0 and all(
                    not any(O._cross(normal, theta)) for theta in (*ray[1], ray[2]))
            if arena is None:
                proved = includes()
            else:
                with V._work(values, arena.resource, convert_values=False):
                    proved = includes()
            if proved:
                contained.append(ray)
        result[name] = result.get(name, frozenset()) | frozenset(contained)
    return result


def _ray_incidence_proof(shared_rays, line_for, J, bounds=None, *, order, ordered_edges=None):
    cache = {}
    def nonzero(line):
        return any(q[0][0] > 0 or q[0][1] < 0 or
            bounds is not None and _strict_interior_sign(q, bounds) is not None for q in line[:2])
    def contains(name, active):
        # The actual fixed face is an additional homogeneous plane, not an
        # arbitrary vertex tag. A common nonzero ray in this face and both
        # cuts establishes the SAME face line, provided neither restricted
        # normal vanishes in the open interval. A strictly monotone one-sign
        # coefficient can prove endpoint-only departure; the bounded analytic
        # vertex then retains this incidence at the endpoint by continuity.
        # Point-time queries have no such open-interval authority.
        edges = tuple(e for e in ordered_edges if e in active) if ordered_edges is not None else sorted(active, key=order)
        for edge in edges:
            key = name, edge, _FIXED_FACE_SECTION
            if key not in cache:
                common = (shared_rays.get(name, frozenset()) & shared_rays.get(edge, frozenset()) &
                          shared_rays.get(_FIXED_FACE_SECTION, frozenset()))
                cache[key] = bool(common) and all(nonzero(line_for(item)) for item in (name, edge))
            if cache[key]:
                return True
        for first, second in combinations(edges, 2):
            key = name, first, second
            if key not in cache:
                common = (shared_rays.get(name, frozenset()) & shared_rays.get(first, frozenset()) &
                          shared_rays.get(second, frozenset()))
                proved = False
                if common:
                    a, b = line_for(first), line_for(second)
                    determinant = J.sub(J.mul(a[0], b[1]), J.mul(a[1], b[0]))[0]
                    proved = determinant[0] > 0 or determinant[1] < 0
                cache[key] = proved
            if cache[key]:
                return True
        return False
    return contains


def _start_plane_incidence(record, face, arena, *, order, ordered_edges=None):
    """Endpoint-only coincidence from the same two authored ray paths.

    Snapshot rotations are appended in their actual order; noncommuting
    histories are never summed or reordered. Equal unordered ray pairs give
    the same homogeneous plane up to orientation at t=0, even when its pose
    is irrational and the subsequent angular velocities differ. A second
    active line must prove a unique face vertex at that endpoint. This says
    nothing about incidence or sign at positive time.
    """
    from . import differential_geometry as G
    signatures, lines, cache = {}, {}, {}

    def rays_at(constraint, time):
        kind = constraint['kind']
        if kind == 'moving-ray-edge':
            result = []
            for ray in constraint['rays']:
                direction = G._load_vec(ray['direction'])
                history = (*G._history(ray.get('prior_rotations', ())),
                           (G._load_vec(ray['angular_velocity_rad_s']), time))
                values = (*direction, *(q for w, dt in history for q in (*w, dt)))
                arena.work(32*(len(history)+1))
                with V._work(values, arena.resource, convert_values=False):
                    turns = tuple(tuple(q*dt for q in w) for w, dt in history if dt and any(w))
                    arena.keep((*direction, *(q for w in turns for q in w)), len(turns)+2)
                result.append((direction, turns))
            return tuple(result)
        if kind == 'snapshot-rotated':
            result = rays_at(constraint['constraint'], G.W._decode(constraint['snapshot_offset_s']))
            if result is None:
                return None
            omega = G._load_vec(constraint['angular_velocity_rad_s'])
            if time and any(omega):
                arena.work(32)
                with V._work((*omega, time), arena.resource, convert_values=False):
                    turn = tuple(q*time for q in omega)
                    arena.keep(turn, 2*len(result)+1)
                result = tuple((direction, history+(turn,)) for direction, history in result)
            return result
        return None

    def signature(name):
        if name not in signatures:
            rays = rays_at(record['constraints'][name], Q(0)) if name in record['constraints'] else None
            pair = None if rays is None else frozenset(rays)
            # Keep the exact authored pair; do not infer a second ray from
            # one common path, nearby directions, or matching rotation sums.
            signatures[name] = pair if pair is not None and len(pair) == 2 else None
            arena.keep((), 3)
        return signatures[name]

    def line(name):
        if name not in lines:
            if isinstance(name, tuple) and len(name) == 3 and name[0] == 'rectangle':
                result = tuple((Q(axis == name[1]),)*2 for axis in range(2))
            elif name in record['constraints']:
                normal, _ = G._constraint_boxes(record['constraints'][name], Q(0), Q(0), POSE_LEVEL, arena)
                with V._work(tuple(q for pair in normal for q in pair)+tuple(q for p in face[1:3] for q in p),
                             arena.resource, convert_values=False):
                    result = tuple(G._dot_bounds(normal, tuple((q, q) for q in tangent))
                                   for tangent in face[1:3])
            else:
                result = None
            arena.keep(() if result is None else tuple(q for pair in result for q in pair), 1)
            lines[name] = result
        return lines[name]

    def contains(name, active):
        key = name, active
        if key in cache:
            return cache[key]
        pair, proved = signature(name), False
        if pair is not None:
            edges = tuple(e for e in ordered_edges if e in active) if ordered_edges is not None else sorted(active, key=order)
            for edge in edges:
                if signature(edge) != pair:
                    continue
                a = line(edge)
                for other in edges:
                    if other == edge:
                        continue
                    b = line(other)
                    if a is None or b is None:
                        continue
                    arena.work(64)
                    with V._work(tuple(q for row in (*a, *b) for q in row), arena.resource, convert_values=False):
                        first, second = G._product(a[0], b[1]), G._product(a[1], b[0])
                        determinant = first[0]-second[1], first[1]-second[0]
                        proved = determinant[0] > 0 or determinant[1] < 0
                    if proved:
                        break
                if proved:
                    break
        arena.keep((), len(active)+2)
        cache[key] = proved
        return proved
    return contains


def _exact_start_predicates(record, face, arena, *, order, rigid_path, ordered_edges=None):
    """Exact endpoint values on analytic vertices, never sampled zero tests."""
    from . import differential_geometry as G
    lines, cache, jet_lines, jet_cache = {}, {}, {}, {}
    E = _Jets(_RationalIntervals())
    start_incidence = _start_plane_incidence(record, face, arena, order=order, ordered_edges=ordered_edges)
    for axis in range(2):
        for end in range(2):
            lines[('rectangle', axis, end)] = (Q(axis == 0), Q(axis == 1), -face[4][axis][end])
    def line(name):
        if name not in lines:
            if name not in record['constraints']:
                return None
            normal, offset = G._constraint_boxes(record['constraints'][name], Q(0), Q(0), POSE_LEVEL, arena)
            if any(lo != hi for lo, hi in normal):
                lines[name] = None
            else:
                n = tuple(lo for lo, _ in normal)
                lines[name] = (O._dot(n, face[1]), O._dot(n, face[2]), O._dot(n, face[0])-offset)
        return lines[name]
    def jet_line(name):
        if name not in jet_lines:
            plain = line(name)
            if plain is None:
                jet_lines[name] = None
            elif isinstance(name, tuple):
                jet_lines[name] = tuple(E.constant(q) for q in plain)
            else:
                constraint = record['constraints'][name]
                normal, offset = _normal(constraint, (Q(0), Q(0)), E, arena, path=rigid_path(constraint))
                exact = _line(normal, offset, face, 1, E)
                jet_lines[name] = exact if all(lo == hi for c in exact for lo, hi in c) else None
        return jet_lines[name]
    def value(name, active, *, derivatives=False):
        key = name, active
        if derivatives:
            if key in jet_cache:
                return jet_cache[key]
            result, new = None, jet_line(name)
            if new is not None:
                edges = tuple(e for e in ordered_edges if e in active) if ordered_edges is not None else sorted(active, key=order)
                for first, second in combinations(edges, 2):
                    a, b = jet_line(first), jet_line(second)
                    if a is None or b is None:
                        continue
                    arena.work(128*(ORDER+1)**2)
                    determinant = E.sub(E.mul(a[0], b[1]), E.mul(a[1], b[0]))
                    if determinant[0] == E.zero:
                        continue
                    with V._work(tuple(q for c in (*a, *b, *new) for pair in c for q in pair), arena.resource, convert_values=False):
                        u = E.div(E.sub(E.mul(a[1], b[2]), E.mul(a[2], b[1])), determinant)
                        v = E.div(E.sub(E.mul(a[2], b[0]), E.mul(a[0], b[2])), determinant)
                        evaluated = E.add(E.add(E.mul(new[0], u), E.mul(new[1], v)), new[2])
                        if all(lo == hi for lo, hi in evaluated):
                            result = tuple(lo for lo, _ in evaluated)
                    break
            jet_cache[key] = result
            return result
        if key in cache:
            return cache[key]
        new = line(name)
        result = None
        if new is None and start_incidence(name, active):
            cache[key] = Q(0)
            return Q(0)
        if new is not None:
            edges = tuple(e for e in ordered_edges if e in active) if ordered_edges is not None else sorted(active, key=order)
            for first, second in combinations(edges, 2):
                a, b = line(first), line(second)
                if a is None or b is None:
                    continue
                arena.work(128)
                with V._work((*a, *b, *new), arena.resource, convert_values=False):
                    determinant = a[0]*b[1]-a[1]*b[0]
                    if not determinant:
                        continue
                    u = (a[1]*b[2]-a[2]*b[1])/determinant
                    v = (a[2]*b[0]-a[0]*b[2])/determinant
                    result = new[0]*u+new[1]*v+new[2]
                    break
        cache[key] = result
        return result
    return value


class _RationalIntervals:
    """Exact endpoint coefficient algebra, only used for a proved exact pose."""
    def point(self, q):
        value = Q(q)
        return value, value
    def outer(self, lo, hi):
        return Q(lo), Q(hi)
    def add(self, a, b):
        if (a[0] == a[1] and b[0] == b[1] and
                type(a[0]) is type(a[1]) is type(b[0]) is type(b[1]) is Q):
            value = a[0]+b[0]
            return value, value
        return a[0]+b[0], a[1]+b[1]
    def neg(self, a):
        if a[0] == a[1] and type(a[0]) is type(a[1]) is Q:
            value = -a[0]
            return value, value
        return -a[1], -a[0]
    sub = _arithmetic_sub
    def mul(self, a, b):
        if (a[0] == a[1] and b[0] == b[1] and
                type(a[0]) is type(a[1]) is type(b[0]) is type(b[1]) is Q):
            value = a[0]*b[0]
            return value, value
        values = tuple(x*y for x in a for y in b)
        return min(values), max(values)
    def div(self, a, b):
        if b[0] <= 0 <= b[1]:
            raise _Branch()
        # Mixed numeric endpoints can compare equal while their reciprocal
        # arithmetic differs. Only actual Fraction endpoints use this path.
        if (a[0] == a[1] and b[0] == b[1] and
                type(a[0]) is type(a[1]) is type(b[0]) is type(b[1]) is Q):
            value = a[0]/b[0]
            return value, value
        return self.mul(a, (1/b[1], 1/b[0]))


def _multiply(a, b, J):
    out = {}
    for (i, j), x in a.items():
        for (k, l), y in b.items():
            key = i+k, j+l
            out[key] = J.add(out.get(key, J.z), J.mul(x, y))
    return out


def _moment(poly, polynomial, J):
    if len(poly) < 3 or not polynomial:
        return J.z
    from atlas_tectonics.integration.geometry.differential_geometry import _simplex_weight

    result, a = J.z, poly[0]
    for b, c in zip(poly[1:-1], poly[2:]):
        bu, bv = J.sub(b[0], a[0]), J.sub(b[1], a[1])
        cu, cv = J.sub(c[0], a[0]), J.sub(c[1], a[1])
        determinant = J.sub(J.mul(bu, cv), J.mul(bv, cu))
        up = {(0, 0): a[0], (1, 0): bu, (0, 1): cu}
        vp = {(0, 0): a[1], (1, 0): bv, (0, 1): cv}
        powers_u, powers_v = [{(0, 0): J.constant(1)}], [{(0, 0): J.constant(1)}]
        for _ in range(max(i for i, _ in polynomial)):
            powers_u.append(_multiply(powers_u[-1], up, J))
        for _ in range(max(j for _, j in polynomial)):
            powers_v.append(_multiply(powers_v[-1], vp, J))
        value = J.z
        for (i, j), coefficient in polynomial.items():
            for (k, l), term in _multiply(powers_u[i], powers_v[j], J).items():
                weight = coefficient*_simplex_weight(k, l, coefficient)
                value = J.add(value, J.scale(term, weight))
        result = J.add(result, J.mul(determinant, value))
    return result


def _moments(poly, polynomials, J):
    """Same operation order per result, shared one-triangle power tables."""
    results = [J.z for _ in polynomials]
    if len(poly) < 3 or not polynomials:
        return tuple(results)
    keys = set().union(*(p.keys() for p in polynomials))
    if not keys:
        return tuple(results)
    from atlas_tectonics.integration.geometry.differential_geometry import _simplex_weight

    a = poly[0]
    for b, c in zip(poly[1:-1], poly[2:]):
        bu, bv = J.sub(b[0], a[0]), J.sub(b[1], a[1])
        cu, cv = J.sub(c[0], a[0]), J.sub(c[1], a[1])
        determinant = J.sub(J.mul(bu, cv), J.mul(bv, cu))
        up = {(0, 0): a[0], (1, 0): bu, (0, 1): cu}
        vp = {(0, 0): a[1], (1, 0): bv, (0, 1): cv}
        powers_u, powers_v = [{(0, 0): J.constant(1)}], [{(0, 0): J.constant(1)}]
        for _ in range(max(i for i, _ in keys)):
            powers_u.append(_multiply(powers_u[-1], up, J))
        for _ in range(max(j for _, j in keys)):
            powers_v.append(_multiply(powers_v[-1], vp, J))
        products = {key: _multiply(powers_u[key[0]], powers_v[key[1]], J) for key in keys}
        for index, polynomial in enumerate(polynomials):
            value = J.z
            for key, coefficient in polynomial.items():
                for (k, l), term in products[key].items():
                    weight = coefficient*_simplex_weight(k, l, coefficient)
                    value = J.add(value, J.scale(term, weight))
            results[index] = J.add(results[index], J.mul(determinant, value))
    return tuple(results)


def _face_in_layer(face, layer):
    # CartesianCell supplies exact orthonormal tangents and normal. The fixed
    # face's nearest point can lie in its interior, not necessarily a vertex.
    centre = O._dot(face[0], face[3])**2
    low = high = centre
    for tangent, (a, b) in zip(face[1:3], face[4]):
        shift = O._dot(face[0], tangent)
        a, b = a+shift, b+shift
        low += 0 if a <= 0 <= b else min(a*a, b*b)
        high += max(a*a, b*b)
    return low >= layer.bottom_radius_m**2 and high <= layer.top_radius_m**2


def _finite_cone_inside_inner_ball(generators, face, inner2, arena):
    """Bound a cone truncated by a coordinate cap of the actual rectangle.

    The caller supplies certified whole-time positive cone generators. If
    every generator has strictly positive projection onto one signed Cartesian
    axis, the capped cone is the convex hull of the origin and the generators
    scaled to that cap. Its radius is bounded by those vertices. The rectangle
    cap is evaluated in the physical frame, including origin and tangents.
    """
    from . import differential_geometry as G
    arena.work(128)
    with V._work((inner2, *(q for generator in generators for pair in generator for q in pair),
                  *(q for vector in face[:3] for q in vector),
                  *(q for pair in face[4] for q in pair)), arena.resource, convert_values=False):
        if inner2 <= 0:
            return False
        for axis in range(3):
            sign = (1 if all(g[axis][0] > 0 for g in generators) else
                    -1 if all(g[axis][1] < 0 for g in generators) else 0)
            if not sign:
                continue
            cap = sign*face[0][axis]+sum(max(sign*tangent[axis]*a, sign*tangent[axis]*b)
                for tangent, (a, b) in zip(face[1:3], face[4]))
            if cap <= 0:
                # A negative cap is disjoint; a zero cap retains only origin,
                # which the positive inner radius excludes exactly.
                return True
            proved = True
            for generator in generators:
                lo, hi = generator[axis] if sign > 0 else tuple(-q for q in reversed(generator[axis]))
                vertex = tuple(G._product(coordinate, (cap/hi, cap/lo)) for coordinate in generator)
                if sum(max(a*a, b*b) for a, b in vertex) >= inner2:
                    proved = False
                    break
            if proved:
                return True
    return False


def _variable_cone_inside_inner_ball(record, component, face, layer, duration, arena, *, order, sorted_literals=None):
    """Whole-time inverse-column certificate for actual variable halfspaces.

    N(t)x>=0 gives x=N(t)^-1*q, q>=0, whether or not its rows share a
    rigid pose. A nonzero determinant and strict same-side wall projections
    certify a compact triangular section. Alternatively an actual finite-face
    coordinate cap bounds a truncated cone. Interval vertex radii bound the
    complete convex hull. Midpoints select one candidate triple only; they
    supply no geometric predicate or motion approximation.
    """
    from . import differential_geometry as G
    inner2 = layer.bottom_radius_m**2
    offset = O._dot(face[0], face[3])
    if inner2 <= 0 or not offset:
        return False
    arena.work(256+128*len(component['constraints']))
    basis, representatives = [], []
    literals = sorted(component['constraints'], key=lambda literal: order(literal[0])) if sorted_literals is None else sorted_literals
    for name, sign in literals:   # k7
        normal, distance = G._constraint_boxes(record['constraints'][name], Q(0), duration, POSE_LEVEL, arena)
        if distance != 0:
            continue
        normal = tuple(pair if sign > 0 else (-pair[1], -pair[0]) for pair in normal)
        with V._work(tuple(q for pair in normal for q in pair)+
                     tuple(q for row in representatives for q in row), arena.resource, convert_values=False):
            middle = tuple((lo+hi)/2 for lo, hi in normal)
            independent = (any(middle) if not basis else
                any(O._cross(representatives[0], middle)) if len(basis) == 1 else
                O._dot(representatives[0], O._cross(representatives[1], middle)) != 0)
            if independent:
                arena.keep((*tuple(q for pair in normal for q in pair), *middle), 1)
                basis.append(normal); representatives.append(middle)
        if len(basis) == 3:
            break
    if len(basis) != 3:
        return False
    with V._work((offset, inner2, *(q for row in basis for pair in row for q in pair)), arena.resource, convert_values=False):
        generator = G._cross_bounds(basis[1], basis[2])  # the determinant's cross product is also the first generator
        determinant = G._dot_bounds(basis[0], generator)
        if determinant[0] <= 0 <= determinant[1]:
            return False
        orientation = 1 if determinant[0] > 0 else -1
        generators = []
        for j in range(3):
            if j:
                generator = G._cross_bounds(basis[(j+1) % 3], basis[(j+2) % 3])
            if orientation < 0:
                generator = tuple((-hi, -lo) for lo, hi in generator)
            generators.append(generator)
        proved = True
        for generator in generators:
            denominator = G._dot_bounds(tuple((q, q) for q in face[3]), generator)
            if not (denominator[0] > 0 if offset > 0 else denominator[1] < 0):
                proved = False
                break
            scale = tuple(sorted((offset/denominator[0], offset/denominator[1])))
            vertices = tuple(G._product(coordinate, scale) for coordinate in generator)
            if sum(max(a*a, b*b) for a, b in vertices) >= inner2:
                proved = False
                break
        if proved:
            return True
        return _finite_cone_inside_inner_ball(generators, face, inner2, arena)


def _cone_inside_inner_ball(record, component, face, layer, duration, arena, *, order, sorted_literals=None):
    """Prove an entire angular-cone section misses the actual radial shell.

    Three independent homogeneous halfspaces with one exact rigid pose give
    x=R*N^-1*q, q>=0. Equal strict signs of n_wall.R*N^-1 columns make the
    fixed-plane section the convex hull of their scaled intersections. The
    convex squared norm is bounded by its vertex values. Extra component
    constraints and the finite face rectangle can only shrink this section.
    One deterministic independent triple per pose is tried, not all triples.
    """
    from . import differential_geometry as G
    inner2 = layer.bottom_radius_m**2
    offset = O._dot(face[0], face[3])
    if inner2 <= 0 or not offset:
        return False
    arena.work(256+128*len(component['constraints']))
    groups = {}
    literals = sorted(component['constraints'], key=lambda literal: order(literal[0])) if sorted_literals is None else sorted_literals
    for name, sign in literals:   # k7
        path = G._rigid_plane_path(record['constraints'][name])
        if path is None:
            continue
        normal, theta, omega = path
        normal = tuple(sign*q for q in normal)
        basis = groups.setdefault((theta, omega), [])
        if len(basis) == 3:
            continue
        with V._work((*normal, *(q for row in basis for q in row)), arena.resource, convert_values=False):
            independent = (not basis or (any(O._cross(basis[0], normal)) if len(basis) == 1
                else O._dot(basis[0], O._cross(basis[1], normal)) != 0))
            if independent:
                arena.keep(tuple(normal), 1)
                basis.append(normal)
    for (theta, omega), basis in groups.items():
        if len(basis) != 3:
            continue
        arena.work(256)
        with V._work((duration, offset, inner2, *theta, *omega,
                      *(q for row in basis for q in row)), arena.resource, convert_values=False):
            first = O._cross(basis[1], basis[2])  # the determinant's cross product is also the first generator
            determinant = O._dot(basis[0], first)
            orientation = 1 if determinant > 0 else -1
            generators = tuple(tuple(orientation*q for q in (O._cross(basis[(j+1) % 3],
                basis[(j+2) % 3]) if j else first)) for j in range(3))
            first = None
        proved = True
        for generator in generators:
            posed = tuple((q, q) for q in generator)
            if any(theta):
                posed = G._rotation_boxes(posed, theta, Q(1), Q(1), POSE_LEVEL, arena)
            posed = G._rotation_boxes(posed, omega, Q(0), duration, POSE_LEVEL, arena)
            with V._work((offset, inner2, *(q for pair in posed for q in pair)), arena.resource, convert_values=False):
                denominator = G._dot_bounds(tuple((q, q) for q in face[3]), posed)
                if not (denominator[0] > 0 if offset > 0 else denominator[1] < 0):
                    proved = False
                    break
                scale = tuple(sorted((offset/denominator[0], offset/denominator[1])))
                vertices = tuple(G._product(coordinate, scale) for coordinate in posed)
                if sum(max(a*a, b*b) for a, b in vertices) >= inner2:
                    proved = False
                    break
        if proved:
            return True
    return _variable_cone_inside_inner_ball(record, component, face, layer, duration, arena, order=order,
                                            sorted_literals=sorted_literals)


def integrate(record, component, layer, face, omega, polynomials, widths, duration,
              *, fallback, max_leaves, arena, moments_only=False, passive=()):
    """Return certified bounds/count/met, or None for unsupported radial moments.

    The original geometric leaf remains an independent enclosure. Taylor
    results are intersected with it; a disagreement refuses. Unresolved
    branch intervals spend the SAME caller-provided leaf allowance.
    With moments_only=True the returned quantities are only the requested
    scalar moments, and omega must be None: no unrelated rigid stream is
    evaluated or represented. The complete radial-face premise still applies.
    ``passive`` indexes returned quantities that ride on the leaves the
    others select: they neither keep an otherwise exact leaf from its
    geometric enclosure nor rank a leaf for bisection. They are enclosed on
    every leaf and summed into the totals, and their widths are tested like
    the others.
    """
    from . import differential_geometry as G
    from . import wall_measures as W
    signs = dict(component['constraints'])
    velocity_normal = None if moments_only else O._cross(face[3], omega)
    velocity = None if moments_only else W._line(face, velocity_normal)
    proof_record = {'constraints': {name: record['constraints'][name] for name in signs}}
    for sign in (() if moments_only else (-1, 1)):
        name = 'velocity-sign:'+str(sign)
        signs[name] = sign
        proof_record['constraints'][name] = dict(kind='fixed-plane',
            normal=list(map(V._encoded, velocity_normal)), offset=V._encoded(Q(0)))
    order = _edge_order(proof_record['constraints'], [*component['constraints'],       # A-16, k7: before the cone proof
        *((name, signs[name]) for name in ('velocity-sign:-1', 'velocity-sign:1') if name in signs)])
    sorted_literals = tuple(sorted(component['constraints'], key=lambda literal: cast(tuple, order(literal[0]))))
    if _cone_inside_inner_ball(record, component, face, layer, duration, arena, order=order,
                               sorted_literals=sorted_literals):
        return ((Q(0), Q(0)),)*len(widths), 1, True
    radial_cut = not _face_in_layer(face, layer)
    if radial_cut and (polynomials or moments_only):
        return None
    face_offset = O._dot(face[0], face[3])
    shift = tuple(O._dot(face[0], tangent) for tangent in face[1:3])
    distance_squared = face_offset**2
    disk_radii_squared = (layer.top_radius_m**2-distance_squared,
                          layer.bottom_radius_m**2-distance_squared)
    factory = None if (moments_only or polynomials or passive) else _compiled_leaf_factory
    face_leaf_built = False
    face_leaf_pair = None
    J = _Jets()
    incidence = None
    shared_rays = None
    start_predicate = None
    shared_rotation = None
    fixed_corner = None
    origin_proof = _homogeneous_origin_proof(proof_record, face, arena)
    rectangle_lines = {
        ('rectangle', axis, end): tuple(J.constant(q) for q in
            (int(axis == 0), int(axis == 1), -face[4][axis][end]))
        for axis in range(2) for end in range(2)
    }
    velocity_lines = () if moments_only else tuple(
        (sign, 'velocity-sign:'+str(sign), tuple(J.constant(sign*q) for q in velocity))
        for sign in (-1, 1)
    )
    initial_polygon = tuple((J.constant(u), J.constant(v), frozenset(
        ('rectangle', axis, end) for axis, coordinate in enumerate((u, v))
        for end in range(2) if coordinate == face[4][axis][end])) for u, v in W._rectangle(face[4]))
    if origin_proof is not None:
        initial_polygon = tuple((*point[:2], point[2] | {_PHYSICAL_ORIGIN})
            if (u, v) == origin_proof[0] else point
            for point, (u, v) in zip(initial_polygon, W._rectangle(face[4])))
    ordered_edges = tuple(sorted(
        (*dict.fromkeys(name for name, _ in sorted_literals),
         *(name for _, name, _ in velocity_lines),
         *rectangle_lines,
         _PHYSICAL_ORIGIN),
        key=lambda name: cast(tuple, order(name)),
    ))
    def evaluate(bounds, reference, radius=None, event_hint=None):
        lines, open_signs = dict(rectangle_lines), {}
        def line_for(name):
            if name not in lines:
                constraint = proof_record['constraints'][name]
                normal, offset = _normal(constraint, bounds, J, arena, path=rigid_path(constraint))
                lines[name] = _line(normal, offset, face, 1, J)
            return lines[name]
        def intersection(line, active, identity):
            from atlas_tectonics.integration.geometry.rigid_intersection import intersect
            return _active_intersection(line, active, line_for, J,
                (lambda: intersect(proof_record['constraints'][identity], active, face, bounds, J, arena,
                                   rigid_path=rigid_path))
                if identity in proof_record['constraints'] else None, order=order, ordered_all=ordered_edges)
        ray_contains = _ray_incidence_proof(shared_rays, line_for, J, bounds, order=order, ordered_edges=ordered_edges)
        origin_crossing = _origin_crossing(origin_proof, line_for, J, arena, bounds)
        def contains(name, active):
            if origin_proof is not None and _PHYSICAL_ORIGIN in active and name in origin_proof[1]:
                return True
            if name in ('velocity-sign:-1', 'velocity-sign:1'):
                if not any(velocity):
                    return True
                # A fixed velocity zero line can be one retained rectangle
                # edge; no second moving edge or rounded cancellation needed.
                for axis in range(2):
                    if velocity[1-axis] == 0:
                        for end in range(2):
                            if (('rectangle', axis, end) in active and
                                    velocity[axis]*face[4][axis][end]+velocity[2] == 0):
                                return True
            return incidence(name, active, line_for, J) or ray_contains(name, active)
        offset_face = bool(face_offset)
        def guard(identity, index, count, value, active):
            key = identity, index, count
            if value[0][0] < 0 <= value[0][1] and identity in signs:
                correlated = fixed_corner(identity, active, J)
                if correlated is None and (not offset_face or radius is None):
                    correlated = shared_rotation(identity, active, bounds, J)
                if correlated is not None:
                    correlated = J.scale(correlated, signs[identity])
                    pairs = tuple((max(a[0], b[0]), min(a[1], b[1]))
                                  for a, b in zip(value, correlated))
                    value = pairs
            if radius is None:
                reference[key] = value[0]
                return value
            # Earlier clipping predicates have certified the same analytic
            # vertex construction. Mean-value form retains cancellations that
            # separate coordinate intervals cannot: f(t) in f(m)+(t-m)f'(I).
            at_start = start_predicate(identity, active) if bounds[0] == 0 and identity in signs else None
            derivatives = []
            pair = None
            # Offset faces take the correlated shared-pose value only when the cheaper forms leave a straddle.
            for attempt in range(2):
                centred = J.I.add(reference[key], J.I.mul(
                    J.I.outer(-radius, radius), value[1]))
                pair = (max(value[0][0], centred[0]), min(value[0][1], centred[1])) if pair is None else (
                    max(pair[0], value[0][0], centred[0]), min(pair[1], value[0][1], centred[1]))
                if at_start is not None:
                    one_sided = J.I.add(J.I.point(signs[identity]*at_start),
                        J.I.mul(J.I.outer(0, bounds[1]), value[1]))
                    pair = max(pair[0], one_sided[0]), min(pair[1], one_sided[1])
                    if at_start == 0 and pair[0] < 0 <= pair[1]:
                        if value[1][1] < 0:
                            open_signs[key] = False
                        else:
                            if not derivatives:
                                derivatives.append(start_predicate(identity, active, derivatives=True))
                            coefficients = derivatives[0]
                            if coefficients is not None:
                                signed = tuple(signs[identity]*q for q in coefficients)
                                departure, open_sign = _endpoint_departure(signed, value, bounds[1], J)
                                if departure is not None:
                                    pair = max(pair[0], departure[0]), min(pair[1], departure[1])
                                if open_sign is not None:
                                    open_signs[key] = open_sign
                strict_sign = _strict_interior_sign((pair, *value[1:]), bounds)
                if strict_sign is not None:
                    open_signs[key] = strict_sign
                if (attempt or not offset_face or not pair[0] < 0 <= pair[1] or key in open_signs
                        or identity not in signs):
                    break
                correlated = shared_rotation(identity, active, bounds, J)
                if correlated is None:
                    break
                correlated = J.scale(correlated, signs[identity])
                value = tuple((max(a[0], b[0]), min(a[1], b[1])) for a, b in zip(value, correlated))
            if (event_hint is not None and pair[0] < 0 <= pair[1]
                    and key not in open_signs):
                event_hint[0] = _time_event_split(bounds, reference[key], value[1], arena)
            return (pair, *value[1:])
        polygon = initial_polygon
        for name, sign in sorted_literals:   # A-19
            line = tuple(J.scale(q, sign) for q in line_for(name))
            polygon = _clip(polygon, line, name, J, contains, guard,
                            lambda identity, index, count: open_signs.get((identity, index, count)),
                            lambda cut, active, name=name: intersection(cut, active, name),
                            origin_crossing=origin_crossing)
            if not polygon:
                return (J.z,)*((0 if moments_only else 2)+len(polynomials))
        result = []
        for sign, velocity_name, line in velocity_lines:
            clipped = _clip(polygon, line, velocity_name, J, contains, guard,
                lambda identity, index, count: open_signs.get((identity, index, count)),
                lambda cut, active, velocity_name=velocity_name: intersection(cut, active, velocity_name),
                origin_crossing=origin_crossing)
            if radial_cut:
                from . import circular_moments as C
                centred = tuple((J.add(point[0], J.constant(shift[0])),
                                  J.add(point[1], J.constant(shift[1])), point[2]) for point in clipped)
                with V._work((*shift,*(q for pair in face[4] for q in pair)),arena.resource,pairs=4, convert_values=False):
                    fixed_axes=tuple(tuple(q+shift[axis] for q in pair) for axis,pair in enumerate(face[4]))
                    outer, inner = C.annular_first_moments(centred, disk_radii_squared[0],
                        disk_radii_squared[1], J, arena, fixed_axis_coordinates=fixed_axes)
                result.append(J.add(*(J.scale(J.sub(outer[j], inner[j]), sign*velocity[j])
                                      for j in range(2))))
            else:
                poly = {(1, 0): sign*velocity[0], (0, 1): sign*velocity[1], (0, 0): sign*velocity[2]}
                result.append(_moment(clipped, {k: q for k, q in poly.items() if q}, J))
        return (*result, *_moments(polygon, polynomials, J))
    def leaf(a, b, level):
        nonlocal face_leaf_built, face_leaf_pair
        original = fallback(face[4], a, b, level)
        # An independent exact enclosure cannot be narrowed. In particular,
        # empty and fully covered stationary faces need no Taylor evaluation.
        # A passive quantity keeps its geometric enclosure on such a leaf.
        if all(lo == hi for index, (lo, hi) in enumerate(original) if index not in passive):
            return original, None
        arena.work(32*(ORDER+1)**2*(planes+4))
        if factory is not None and not face_leaf_built:
            face_leaf_built = True
            face_leaf_pair = factory(
                J=J, face=face, proof_record=proof_record, signs=signs,
                sorted_literals=sorted_literals, ordered_edges=ordered_edges, order=order,
                velocity=velocity, velocity_lines=velocity_lines, radial_cut=radial_cut,
                face_offset=face_offset, shift=shift, disk_radii_squared=disk_radii_squared,
                rectangle_lines=rectangle_lines, initial_polygon=initial_polygon,
                origin_proof=origin_proof, rigid_path=rigid_path,
                incidence=incidence, shared_rays=shared_rays, start_predicate=start_predicate,
                shared_rotation=shared_rotation, fixed_corner=fixed_corner, arena=arena,
            )
        event_hint = [None]
        try:
            middle, radius = (a+b)/2, (b-a)/2
            reference = {}
            if face_leaf_pair is not None:
                eval_leaf, enclose_leaf = face_leaf_pair
                coefficients = eval_leaf((middle, middle), reference)
                derivatives = eval_leaf((a, b), reference, radius, event_hint)
                return enclose_leaf(original, coefficients, derivatives, radius), None
            coefficients = evaluate((middle, middle), reference)
            derivatives = evaluate((a, b), reference, radius, event_hint)
            out = []
            for old, derivative, coefficient in zip(original, derivatives, coefficients):
                value = J.zero
                for k in range(0, ORDER, 2):
                    value = J.I.add(value, J.I.mul(coefficient[k], J.I.point(2*radius**(k+1)/Q(k+1))))
                value = J.I.add(value, J.I.mul(derivative[ORDER], J.I.point(2*radius**(ORDER+1)/Q(ORDER+1))))
                pair = max(old[0], Q(value[0])), min(old[1], Q(value[1]))
                out.append(pair)
            return tuple(out), None
        except _Branch:
            return original, event_hint[0]
    # At most(nplanes+4) polygon vertices, two jet-evaluation passes and
    # polynomial powers through degree8. Decimal interval objects are bounded
    # by80-digit contexts; coefficient arithmetic and original geometry share
    # the caller's arena. No persistent per-query cache is retained.
    planes = len(proof_record['constraints'])
    keys = set().union(*(p.keys() for p in polynomials)) if polynomials else set()
    coefficient_count = sum((i+j+1)*(i+j+2)//2 for i, j in keys)
    if keys:
        coefficient_count += sum((n+1)*(n+2)//2 for n in range(max(i for i, _ in keys)+1))
        coefficient_count += sum((n+1)*(n+2)//2 for n in range(max(j for _, j in keys)+1))
    scratch = 131072+(4096*(planes+8)+256*coefficient_count)*(ORDER+1)+128*(planes+4)**3
    with arena.resource.reserve(scratch, category='moving-face-Taylor-scratch'):
        rigid_paths = {}
        def rigid_path(constraint):
            # Incidence already retains the decoded fractions in this scope.
            key = id(constraint)
            if key not in rigid_paths:
                rigid_paths[key] = G._rigid_plane_path(constraint)
            return rigid_paths[key]

        arena.work(128+64*(planes+4)**2)
        incidence = _incidence_proof(proof_record, face, arena, order=order, rigid_path=rigid_path,
                                     ordered_edges=ordered_edges)
        shared_rays = _shared_ray_paths(proof_record, face, arena, rigid_path=rigid_path)
        start_predicate = _exact_start_predicates(proof_record, face, arena, order=order, rigid_path=rigid_path,
                                                  ordered_edges=ordered_edges)
        shared_rotation = _shared_rotation_predicate(proof_record, face, arena, order=order, rigid_path=rigid_path,
                                                     ordered_edges=ordered_edges)
        fixed_corner = _fixed_corner_predicate(proof_record, face, arena, rigid_path=rigid_path)
        first, first_split = leaf(Q(0), duration, 0)
        if (max_leaves <= 1 or not any(hi-lo for index, (lo, hi) in enumerate(first) if index not in passive)
                or not any(hi-lo > width for (lo, hi), width in zip(first, widths, strict=False))):
            return tuple(tuple(pair) for pair in first), 1, all(hi-lo <= w for (lo, hi), w in zip(first, widths, strict=False))
        live = V._LeafSum(first, widths, len(widths), arena.resource, 'moving-face-carry-scratch')
        queue, serial, leaves = [], 0, 1
        def push(a, b, level, values, split):
            nonlocal serial
            live.add(values)
            error = max((hi-lo for index, (lo, hi) in enumerate(values) if index not in passive), default=Q(0))
            if error:
                serial += 1
                heapq.heappush(queue, (-error, serial, a, b, level, values, split))
            else:
                live.complete(values)
        try:
            push(Q(0), duration, 0, first, first_split)
            while queue and leaves < max_leaves and live.needs_more(queue, 5):  # no exact fold once refinement is barred
                _, _, a, b, level, old, split = heapq.heappop(queue)
                live.add(old, -1)
                middle = (a+b)/2 if split is None else split
                for ca, cb in ((a, middle), (middle, b)):
                    values, next_split = leaf(ca, cb, level+1)
                    push(ca, cb, level+1, values, next_split)
                leaves += 1
            totals = live.totals(queue, 5)
        finally:
            live.close()
        return tuple(tuple(pair) for pair in totals), leaves, all(hi-lo <= w for (lo, hi), w in zip(totals, widths, strict=False))
