//! Exact 80-digit base-10^9 directed-rounding scalar and interval limb arithmetic.
//!
//! Matches `compiled_leaf_limbs.py` bit-for-bit (0 ULP, identical `-0` sign rules,
//! `ATLAS_OK=0`, `ATLAS_OVERFLOW=1`, `ATLAS_FALLBACK=2`, `ATLAS_BRANCH=3`).

use crate::abi::{
    ATLAS_BRANCH, ATLAS_FALLBACK, ATLAS_MI_EMAX, ATLAS_MI_EMIN, ATLAS_MI_ETINY,
    ATLAS_MI_LIMB_BASE, ATLAS_MI_LIMB_WORK, ATLAS_MI_NLIMBS, ATLAS_MI_PREC,
    ATLAS_MI_REC_LEN, ATLAS_OK, ATLAS_OVERFLOW, AtlasDec80Rec, AtlasDecIv80,
};

const B: i64 = ATLAS_MI_LIMB_BASE;
const NL: usize = ATLAS_MI_NLIMBS;
const W: usize = ATLAS_MI_LIMB_WORK;
const PREC: usize = ATLAS_MI_PREC as usize;

const POW10: [i64; 10] = [
    1,
    10,
    100,
    1_000,
    10_000,
    100_000,
    1_000_000,
    10_000_000,
    100_000_000,
    1_000_000_000,
];

#[inline]
pub fn limbs_count(r: &AtlasDec80Rec) -> usize {
    let mut i = NL;
    while i > 0 {
        i -= 1;
        if r.v[2 + i] != 0 {
            return i + 1;
        }
    }
    0
}

#[inline]
fn nd_from_top(nlimbs: usize, top_in: i64) -> usize {
    if nlimbs == 0 {
        return 0;
    }
    let mut top = top_in;
    let mut d = 0usize;
    while top > 0 {
        top /= 10;
        d += 1;
    }
    (nlimbs - 1) * 9 + d
}

#[inline]
pub fn nd_from_limbs(r: &AtlasDec80Rec, nlimbs: usize) -> usize {
    if nlimbs == 0 {
        0
    } else {
        nd_from_top(nlimbs, r.v[2 + nlimbs - 1])
    }
}

/// Divide `c[0..n]` in place by `10^d`; returns `true` if any nonzero digit was dropped.
fn shr10(c: &mut [i64], mut n: usize, d: usize) -> bool {
    let q = d / 9;
    let r = d % 9;
    let mut sticky = false;
    if q > 0 {
        let lim = if q < n { q } else { n };
        let mut i = 0;
        while i < lim {
            if c[i] != 0 {
                sticky = true;
            }
            i += 1;
        }
        let rem_n = if n > q { n - q } else { 0 };
        i = 0;
        while i < rem_n {
            c[i] = c[i + q];
            i += 1;
        }
        i = rem_n;
        while i < n {
            c[i] = 0;
            i += 1;
        }
        n = rem_n;
    }
    if r > 0 && n > 0 {
        let div = POW10[r];
        let mut rem = 0i64;
        let mut i = n;
        while i > 0 {
            i -= 1;
            let t = rem * B + c[i];
            c[i] = t / div;
            rem = t % div;
        }
        if rem != 0 {
            sticky = true;
        }
    }
    sticky
}

/// Multiply `c[0..n]` in place by `10^d`, truncating any carry past `c[n - 1]`.
fn shl10(c: &mut [i64], n: usize, d: usize) {
    let q = d / 9;
    let r = d % 9;
    if q > 0 {
        let mut i = n;
        while i > 0 {
            i -= 1;
            c[i] = if i >= q { c[i - q] } else { 0 };
        }
    }
    if r > 0 {
        let m = POW10[r];
        let mut carry = 0i64;
        let mut i = 0;
        while i < n {
            let t = c[i] * m + carry;
            c[i] = t % B;
            carry = t / B;
            i += 1;
        }
    }
}

#[inline]
fn cmp_mag(a: &[i64], b: &[i64], n: usize) -> i32 {
    let mut i = n;
    while i > 0 {
        i -= 1;
        if a[i] != b[i] {
            return if a[i] > b[i] { 1 } else { -1 };
        }
    }
    0
}

#[inline]
fn add_mag(a: &mut [i64], b: &[i64], n: usize) {
    let mut carry = 0i64;
    let mut i = 0;
    while i < n {
        let t = a[i] + b[i] + carry;
        a[i] = t % B;
        carry = t / B;
        i += 1;
    }
}

/// `a[0..n] -= b[0..n]`, assuming `a >= b`.
#[inline]
fn sub_mag(a: &mut [i64], b: &[i64], n: usize) {
    let mut borrow = 0i64;
    let mut i = 0;
    while i < n {
        let mut t = a[i] - b[i] - borrow;
        if t < 0 {
            t += B;
            borrow = 1;
        } else {
            borrow = 0;
        }
        a[i] = t;
        i += 1;
    }
}

#[inline]
pub fn rec_is_zero(x: &AtlasDec80Rec) -> bool {
    let mut i = 0;
    while i < NL {
        if x.v[2 + i] != 0 {
            return false;
        }
        i += 1;
    }
    true
}

/// Exact structural equality (distinguishes `-0` vs `+0` and different zero exponents).
#[inline]
pub fn rec_eq_raw(a: &AtlasDec80Rec, b: &AtlasDec80Rec) -> bool {
    let mut i = 0;
    while i < ATLAS_MI_REC_LEN {
        if a.v[i] != b.v[i] {
            return false;
        }
        i += 1;
    }
    true
}

#[inline]
pub fn rec_sgn(x: &AtlasDec80Rec) -> i32 {
    if rec_is_zero(x) {
        0
    } else if x.v[0] != 0 {
        -1
    } else {
        1
    }
}

#[inline]
pub fn rec_neg(a: &AtlasDec80Rec) -> AtlasDec80Rec {
    let mut out = *a;
    out.v[0] = if a.v[0] == 0 { 1 } else { 0 };
    out
}

/// Round and pack `c[0..nc]` with `sign`, `exp`, directed `floor`, and `sticky_in`.
fn finish_sticky_n(
    c: &mut [i64],
    nc: usize,
    sign: i64,
    mut exp: i64,
    floor: bool,
    sticky_in: bool,
    out: &mut AtlasDec80Rec,
) -> i32 {
    let mut i = nc;
    while i > 0 && c[i - 1] == 0 {
        i -= 1;
    }
    let mut nl = i;
    if nl == 0 {
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return ATLAS_FALLBACK;
        }
        out.v[0] = sign;
        out.v[1] = exp;
        let mut k = 0;
        while k < NL {
            out.v[2 + k] = 0;
            k += 1;
        }
        return ATLAS_OK;
    }
    let nd = nd_from_top(nl, c[nl - 1]);
    if exp + (nd as i64) - 1 > ATLAS_MI_EMAX {
        return ATLAS_OVERFLOW;
    }
    if exp + (nd as i64) - 1 < ATLAS_MI_EMIN {
        return ATLAS_FALLBACK;
    }
    if nd > PREC {
        let d = nd - PREC;
        let sticky = shr10(c, nl, d) || sticky_in;
        exp += d as i64;
        if sticky && ((sign == 1) == floor) {
            let mut carry = 1i64;
            let mut k = 0usize;
            while carry != 0 && k < NL {
                let t = c[k] + 1;
                c[k] = t % B;
                carry = t / B;
                k += 1;
            }
            if c[NL - 1] >= 100_000_000 {
                shr10(c, NL, 1);
                exp += 1;
            }
        }
        if exp + (PREC as i64) - 1 > ATLAS_MI_EMAX {
            return ATLAS_OVERFLOW;
        }
        nl = NL;
    }
    out.v[0] = sign;
    out.v[1] = exp;
    let lim = if nl < NL { nl } else { NL };
    let mut k = 0;
    while k < lim {
        out.v[2 + k] = c[k];
        k += 1;
    }
    while k < NL {
        out.v[2 + k] = 0;
        k += 1;
    }
    ATLAS_OK
}

#[inline]
fn pack_rec(c: &[i64], nl: usize, sign: i64, exp: i64, out: &mut AtlasDec80Rec) {
    out.v[0] = sign;
    out.v[1] = exp;
    let lim = if nl < NL { nl } else { NL };
    let mut k = 0;
    while k < lim {
        out.v[2 + k] = c[k];
        k += 1;
    }
    while k < NL {
        out.v[2 + k] = 0;
        k += 1;
    }
}

/// Round and pack `c[0..nc]` in both directed modes (`floor=true` -> `out_lo`,
/// `floor=false` -> `out_hi`) after computing the unrounded limbs once.
fn finish_sticky_both(
    c: &mut [i64],
    nc: usize,
    sign: i64,
    exp: i64,
    sticky_in: bool,
    out_lo: &mut AtlasDec80Rec,
    out_hi: &mut AtlasDec80Rec,
) -> (i32, i32) {
    let mut i = nc;
    while i > 0 && c[i - 1] == 0 {
        i -= 1;
    }
    let nl = i;
    if nl == 0 {
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return (ATLAS_FALLBACK, ATLAS_FALLBACK);
        }
        pack_rec(c, 0, sign, exp, out_lo);
        *out_hi = *out_lo;
        return (ATLAS_OK, ATLAS_OK);
    }
    let nd = nd_from_top(nl, c[nl - 1]);
    if exp + (nd as i64) - 1 > ATLAS_MI_EMAX {
        return (ATLAS_OVERFLOW, ATLAS_OVERFLOW);
    }
    if exp + (nd as i64) - 1 < ATLAS_MI_EMIN {
        return (ATLAS_FALLBACK, ATLAS_FALLBACK);
    }
    if nd <= PREC {
        pack_rec(c, nl, sign, exp, out_lo);
        *out_hi = *out_lo;
        return (ATLAS_OK, ATLAS_OK);
    }
    let d = nd - PREC;
    let sticky = shr10(c, nl, d) || sticky_in;
    let exp_s = exp + (d as i64);
    if !sticky {
        pack_rec(c, NL, sign, exp_s, out_lo);
        *out_hi = *out_lo;
        return (ATLAS_OK, ATLAS_OK);
    }

    let mut c_inc = [0i64; NL];
    let mut k = 0;
    while k < NL {
        c_inc[k] = c[k];
        k += 1;
    }
    let mut carry = 1i64;
    k = 0;
    while carry != 0 && k < NL {
        let t = c_inc[k] + 1;
        c_inc[k] = t % B;
        carry = t / B;
        k += 1;
    }
    let mut exp_inc = exp_s;
    if c_inc[NL - 1] >= 100_000_000 {
        shr10(&mut c_inc, NL, 1);
        exp_inc += 1;
    }
    let s_inc = if exp_inc + (PREC as i64) - 1 > ATLAS_MI_EMAX {
        ATLAS_OVERFLOW
    } else {
        ATLAS_OK
    };

    if sign == 1 {
        if s_inc == ATLAS_OK {
            pack_rec(&c_inc, NL, sign, exp_inc, out_lo);
        }
        pack_rec(c, NL, sign, exp_s, out_hi);
        (s_inc, ATLAS_OK)
    } else {
        pack_rec(c, NL, sign, exp_s, out_lo);
        if s_inc == ATLAS_OK {
            pack_rec(&c_inc, NL, sign, exp_inc, out_hi);
        }
        (ATLAS_OK, s_inc)
    }
}

#[inline]
fn mul_limbs_raw(
    a: &AtlasDec80Rec,
    la: usize,
    b: &AtlasDec80Rec,
    lb: usize,
    c: &mut [i64; W],
) -> usize {
    if la == 1 && lb == 1 {
        let p = a.v[2] * b.v[2];
        c[0] = p % B;
        c[1] = p / B;
        return if c[1] > 0 { 2 } else { 1 };
    }
    let mut i = 0;
    while i < la {
        let ai = a.v[2 + i];
        if ai != 0 {
            let mut carry = 0i64;
            let mut j = 0;
            while j < lb {
                let t = c[i + j] + ai * b.v[2 + j] + carry;
                c[i + j] = t % B;
                carry = t / B;
                j += 1;
            }
            let mut k = i + lb;
            while carry != 0 {
                let t = c[k] + carry;
                c[k] = t % B;
                carry = t / B;
                k += 1;
            }
        }
        i += 1;
    }
    la + lb
}

pub fn rec_mul_both(
    a: &AtlasDec80Rec,
    b: &AtlasDec80Rec,
    out_lo: &mut AtlasDec80Rec,
    out_hi: &mut AtlasDec80Rec,
) -> (i32, i32) {
    let la = limbs_count(a);
    let lb = limbs_count(b);
    if la == 0 || lb == 0 {
        let exp = a.v[1] + b.v[1];
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return (ATLAS_FALLBACK, ATLAS_FALLBACK);
        }
        pack_rec(&[], 0, a.v[0] ^ b.v[0], exp, out_lo);
        *out_hi = *out_lo;
        return (ATLAS_OK, ATLAS_OK);
    }
    let mut c = [0i64; W];
    let nc = mul_limbs_raw(a, la, b, lb, &mut c);
    finish_sticky_both(
        &mut c,
        nc,
        a.v[0] ^ b.v[0],
        a.v[1] + b.v[1],
        false,
        out_lo,
        out_hi,
    )
}

pub fn rec_mul(a: &AtlasDec80Rec, b: &AtlasDec80Rec, floor: bool, out: &mut AtlasDec80Rec) -> i32 {
    let la = limbs_count(a);
    let lb = limbs_count(b);
    if la == 0 || lb == 0 {
        let exp = a.v[1] + b.v[1];
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return ATLAS_FALLBACK;
        }
        pack_rec(&[], 0, a.v[0] ^ b.v[0], exp, out);
        return ATLAS_OK;
    }
    let mut c = [0i64; W];
    let nc = mul_limbs_raw(a, la, b, lb, &mut c);
    finish_sticky_n(&mut c, nc, a.v[0] ^ b.v[0], a.v[1] + b.v[1], floor, false, out)
}

pub fn rec_add(a: &AtlasDec80Rec, b: &AtlasDec80Rec, floor: bool, out: &mut AtlasDec80Rec) -> i32 {
    let la = limbs_count(a);
    let lb = limbs_count(b);
    if la == 0 && lb == 0 {
        let s = if a.v[0] == b.v[0] {
            a.v[0]
        } else if floor {
            1
        } else {
            0
        };
        let exp = if a.v[1] <= b.v[1] { a.v[1] } else { b.v[1] };
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return ATLAS_FALLBACK;
        }
        out.v[0] = s;
        out.v[1] = exp;
        let mut i = 0;
        while i < NL {
            out.v[2 + i] = 0;
            i += 1;
        }
        return ATLAS_OK;
    }
    let (l_rec, s_rec, l_len, s_len) = if a.v[1] >= b.v[1] {
        (a, b, la, lb)
    } else {
        (b, a, lb, la)
    };
    let s_l = l_rec.v[0];
    let e_l = l_rec.v[1];
    let s_s = s_rec.v[0];
    let e_s = s_rec.v[1];

    let mut c = [0i64; W];
    if s_len == 0 {
        let n_l = nd_from_limbs(l_rec, l_len);
        let mut sh = e_l - e_s;
        let max_sh = (PREC as i64) - (n_l as i64);
        if sh > max_sh {
            sh = max_sh;
        }
        if sh < 0 {
            sh = 0;
        }
        let sh_u = sh as usize;
        let mut nc = (n_l + sh_u + 8) / 9;
        if nc < l_len {
            nc = l_len;
        }
        let mut i = 0;
        while i < l_len {
            c[i] = l_rec.v[2 + i];
            i += 1;
        }
        shl10(&mut c, nc, sh_u);
        return finish_sticky_n(&mut c, nc, s_l, e_l - sh, floor, false, out);
    }
    if l_len == 0 {
        let mut i = 0;
        while i < s_len {
            c[i] = s_rec.v[2 + i];
            i += 1;
        }
        return finish_sticky_n(&mut c, s_len, s_s, e_s, floor, false, out);
    }

    let n_l = nd_from_limbs(l_rec, l_len);
    let n_s = nd_from_limbs(s_rec, s_len);
    let mut t = [0i64; W];
    let e2: i64;
    let mut nc: usize;
    if e_s + (n_s as i64) <= e_l + (n_l as i64) - 82 {
        e2 = e_l + (n_l as i64) - 83;
        nc = 10;
        let mut i = 0;
        while i < l_len {
            c[i] = l_rec.v[2 + i];
            i += 1;
        }
        t[0] = 1;
    } else {
        e2 = e_s;
        let sh = (e_l - e2) as usize;
        nc = (n_l + sh + 8) / 9 + 1;
        if nc <= s_len {
            nc = s_len + 1;
        }
        if nc > W {
            nc = W;
        }
        let mut i = 0;
        while i < l_len {
            c[i] = l_rec.v[2 + i];
            i += 1;
        }
        i = 0;
        while i < s_len {
            t[i] = s_rec.v[2 + i];
            i += 1;
        }
    }
    if e_l > e2 {
        shl10(&mut c, nc, (e_l - e2) as usize);
    }
    let s = if s_l == s_s {
        add_mag(&mut c, &t, nc);
        s_l
    } else {
        let k = cmp_mag(&c, &t, nc);
        if k == 0 {
            if e2 < ATLAS_MI_ETINY || e2 > ATLAS_MI_EMAX {
                return ATLAS_FALLBACK;
            }
            out.v[0] = if floor { 1 } else { 0 };
            out.v[1] = e2;
            let mut i = 0;
            while i < NL {
                out.v[2 + i] = 0;
                i += 1;
            }
            return ATLAS_OK;
        } else if k > 0 {
            sub_mag(&mut c, &t, nc);
            s_l
        } else {
            sub_mag(&mut t, &c, nc);
            let mut i = 0;
            while i < nc {
                c[i] = t[i];
                i += 1;
            }
            s_s
        }
    };
    finish_sticky_n(&mut c, nc, s, e2, floor, false, out)
}

#[inline]
pub fn rec_sub(a: &AtlasDec80Rec, b: &AtlasDec80Rec, floor: bool, out: &mut AtlasDec80Rec) -> i32 {
    let nb = rec_neg(b);
    rec_add(a, &nb, floor, out)
}

/// Numeric comparison: `-1`, `0`, or `1` (signed zeros compare equal).
pub fn rec_cmp(a: &AtlasDec80Rec, b: &AtlasDec80Rec) -> i32 {
    if a.v[0] == b.v[0] && a.v[1] == b.v[1] {
        let mut m = 0i32;
        let mut i = NL;
        while i > 0 {
            i -= 1;
            if a.v[2 + i] != b.v[2 + i] {
                m = if a.v[2 + i] > b.v[2 + i] { 1 } else { -1 };
                break;
            }
        }
        return if a.v[0] == 1 { -m } else { m };
    }
    let la = limbs_count(a);
    let lb = limbs_count(b);
    if la == 0 && lb == 0 {
        return 0;
    }
    if la == 0 {
        return if b.v[0] == 0 { -1 } else { 1 };
    }
    if lb == 0 {
        return if a.v[0] == 0 { 1 } else { -1 };
    }
    if a.v[0] != b.v[0] {
        return if a.v[0] == 1 { -1 } else { 1 };
    }
    let na = nd_from_limbs(a, la);
    let nb = nd_from_limbs(b, lb);
    let adja = a.v[1] + (na as i64) - 1;
    let adjb = b.v[1] + (nb as i64) - 1;
    let m = if adja != adjb {
        if adja > adjb { 1 } else { -1 }
    } else {
        let mut wa = [0i64; NL];
        let mut wb = [0i64; NL];
        let mut i = 0;
        while i < la {
            wa[i] = a.v[2 + i];
            i += 1;
        }
        i = 0;
        while i < lb {
            wb[i] = b.v[2 + i];
            i += 1;
        }
        if na < nb {
            shl10(&mut wa, NL, nb - na);
        } else if nb < na {
            shl10(&mut wb, NL, na - nb);
        }
        cmp_mag(&wa, &wb, NL)
    };
    if a.v[0] == 1 { -m } else { m }
}

#[inline]
pub fn rec_min(a: &AtlasDec80Rec, b: &AtlasDec80Rec, out: &mut AtlasDec80Rec) {
    *out = if rec_cmp(b, a) < 0 { *b } else { *a };
}

#[inline]
pub fn rec_max(a: &AtlasDec80Rec, b: &AtlasDec80Rec, out: &mut AtlasDec80Rec) {
    *out = if rec_cmp(b, a) > 0 { *b } else { *a };
}

/// Knuth Algorithm D multi-limb division `u[0..nu] / b_limbs[0..n]` (`n >= 2`, `nu >= n`).
/// Writes quotient `q_out[0..nu - n + 1]` and returns `true` iff remainder is nonzero.
fn knuth_d_div(
    u: &mut [i64; W],
    nu: usize,
    b_limbs: &[i64],
    n: usize,
    q_out: &mut [i64; W],
) -> bool {
    let m = nu - n;
    let mut v = [0i64; W];
    let d = B / (b_limbs[n - 1] + 1);
    if d > 1 {
        let mut carry = 0i64;
        let mut i = 0;
        while i < n {
            let t = b_limbs[i] * d + carry;
            v[i] = t % B;
            carry = t / B;
            i += 1;
        }
        carry = 0;
        i = 0;
        while i < nu {
            let t = u[i] * d + carry;
            u[i] = t % B;
            carry = t / B;
            i += 1;
        }
        u[nu] = carry;
    } else {
        let mut i = 0;
        while i < n {
            v[i] = b_limbs[i];
            i += 1;
        }
        u[nu] = 0;
    }
    let vn1 = v[n - 1];
    let vn2 = v[n - 2];
    let mut j = m + 1;
    while j > 0 {
        j -= 1;
        let t2 = u[j + n] * B + u[j + n - 1];
        let mut qhat = t2 / vn1;
        let mut rhat = t2 - qhat * vn1;
        if qhat >= B {
            qhat = B - 1;
            rhat = t2 - qhat * vn1;
        }
        while rhat < B && qhat * vn2 > rhat * B + u[j + n - 2] {
            qhat -= 1;
            rhat += vn1;
        }
        let mut borrow = 0i64;
        let mut i = 0;
        while i < n {
            let p = qhat * v[i] + borrow;
            let p_lo = p % B;
            let p_hi = p / B;
            let diff = u[j + i] - p_lo;
            if diff < 0 {
                u[j + i] = diff + B;
                borrow = p_hi + 1;
            } else {
                u[j + i] = diff;
                borrow = p_hi;
            }
            i += 1;
        }
        let diff = u[j + n] - borrow;
        if diff < 0 {
            qhat -= 1;
            let mut carry = 0i64;
            i = 0;
            while i < n {
                let t = u[j + i] + v[i] + carry;
                if t >= B {
                    u[j + i] = t - B;
                    carry = 1;
                } else {
                    u[j + i] = t;
                    carry = 0;
                }
                i += 1;
            }
            u[j + n] = diff + carry;
        } else {
            u[j + n] = diff;
        }
        q_out[j] = qhat;
    }
    let mut i = 0;
    while i < n {
        if u[i] != 0 {
            return true;
        }
        i += 1;
    }
    false
}

/// Exact 80-digit directed-rounding scalar division `a / b` in both rounding modes.
pub fn rec_div_both(
    a: &AtlasDec80Rec,
    b: &AtlasDec80Rec,
    out_lo: &mut AtlasDec80Rec,
    out_hi: &mut AtlasDec80Rec,
) -> (i32, i32) {
    let la = limbs_count(a);
    let lb = limbs_count(b);
    if lb == 0 {
        return (ATLAS_BRANCH, ATLAS_BRANCH);
    }
    let sign = a.v[0] ^ b.v[0];
    let ideal_exp = a.v[1] - b.v[1];
    if la == 0 {
        if ideal_exp < ATLAS_MI_ETINY || ideal_exp > ATLAS_MI_EMAX {
            return (ATLAS_FALLBACK, ATLAS_FALLBACK);
        }
        pack_rec(&[], 0, sign, ideal_exp, out_lo);
        *out_hi = *out_lo;
        return (ATLAS_OK, ATLAS_OK);
    }
    let na = nd_from_limbs(a, la);
    let nb = nd_from_limbs(b, lb);
    let shift = nb + PREC + 1 - na;
    let mut exp = ideal_exp - (shift as i64);
    let nu_max = (na + shift + 8) / 9;
    let mut u = [0i64; W];
    let mut c = [0i64; W];
    let mut i = 0;
    while i < la {
        u[i] = a.v[2 + i];
        i += 1;
    }
    shl10(&mut u, nu_max, shift);
    let mut nu = nu_max;
    while nu > 0 && u[nu - 1] == 0 {
        nu -= 1;
    }
    let rem_nonzero: bool;
    let mut nc: usize;
    if lb == 1 {
        let v0 = b.v[2];
        let mut rem = 0i64;
        let mut idx = nu;
        while idx > 0 {
            idx -= 1;
            let t = rem * B + u[idx];
            c[idx] = t / v0;
            rem = t % v0;
        }
        rem_nonzero = rem != 0;
        nc = nu;
    } else {
        if nu < lb {
            return (ATLAS_FALLBACK, ATLAS_FALLBACK);
        }
        rem_nonzero = knuth_d_div(&mut u, nu, &b.v[2..2 + lb], lb, &mut c);
        nc = nu - lb + 1;
    }
    if !rem_nonzero {
        let mut qz = 0usize;
        let max_qz = ((ideal_exp - exp) / 9) as usize;
        while qz < max_qz && qz < nc && c[qz] == 0 {
            qz += 1;
        }
        if qz > 0 {
            let mut k = 0;
            while k < nc - qz {
                c[k] = c[k + qz];
                k += 1;
            }
            while k < nc {
                c[k] = 0;
                k += 1;
            }
            nc -= qz;
            exp += 9 * (qz as i64);
        }
        if exp < ideal_exp && nc > 0 {
            let mut c0 = c[0];
            let tz = if c0 == 0 {
                9usize
            } else {
                let mut z = 0usize;
                while c0 % 10 == 0 {
                    c0 /= 10;
                    z += 1;
                }
                z
            };
            let rem_exp = (ideal_exp - exp) as usize;
            let d_strip = if tz < rem_exp { tz } else { rem_exp };
            if d_strip > 0 {
                shr10(&mut c, nc, d_strip);
                exp += d_strip as i64;
            }
        }
    }
    finish_sticky_both(&mut c, nc, sign, exp, rem_nonzero, out_lo, out_hi)
}

/// Exact result of `Decimal(0) + p` for a valid OK record `p`.
pub fn add_zero_to_rec(p: &AtlasDec80Rec, floor: bool, out: &mut AtlasDec80Rec) -> i32 {
    let lp = limbs_count(p);
    if lp == 0 {
        let exp = if p.v[1] < 0 { p.v[1] } else { 0 };
        if exp < ATLAS_MI_ETINY || exp > ATLAS_MI_EMAX {
            return ATLAS_FALLBACK;
        }
        out.v[0] = if floor { p.v[0] } else { 0 };
        out.v[1] = exp;
        let mut i = 0;
        while i < NL {
            out.v[2 + i] = 0;
            i += 1;
        }
        return ATLAS_OK;
    }
    if p.v[1] <= 0 {
        *out = *p;
        return ATLAS_OK;
    }
    let n_l = nd_from_limbs(p, lp);
    let mut sh = p.v[1];
    let max_sh = (PREC as i64) - (n_l as i64);
    if sh > max_sh {
        sh = max_sh;
    }
    if sh < 0 {
        sh = 0;
    }
    let sh_u = sh as usize;
    let mut nc = (n_l + sh_u + 8) / 9;
    if nc < lp {
        nc = lp;
    }
    let mut c = [0i64; W];
    let mut i = 0;
    while i < lp {
        c[i] = p.v[2 + i];
        i += 1;
    }
    shl10(&mut c, nc, sh_u);
    finish_sticky_n(&mut c, nc, p.v[0], p.v[1] - sh, floor, false, out)
}

// ---- Integer isqrt (80-digit DecimalIntervals.sqrt parity) ----

#[inline]
fn isqrt_u128(n: u128) -> u64 {
    if n == 0 {
        return 0;
    }
    let mut x: u128 = 0;
    let shift = (127 - n.leading_zeros()) & !1;
    let mut bit: u128 = 1u128 << shift;
    let mut rem = n;
    while bit != 0 {
        let sum = x + bit;
        if rem >= sum {
            rem -= sum;
            x = (x >> 1) + bit;
        } else {
            x >>= 1;
        }
        bit >>= 2;
    }
    x as u64
}

#[inline]
fn sq_9(s: &[i64; NL]) -> [i64; 18] {
    let mut sq = [0i64; 18];
    let mut i = 0;
    while i < NL {
        let si = s[i];
        if si != 0 {
            let mut carry = 0i64;
            let mut j = 0;
            while j < NL {
                let t = sq[i + j] + si * s[j] + carry;
                sq[i + j] = t % B;
                carry = t / B;
                j += 1;
            }
            let mut k = i + NL;
            while carry != 0 && k < 18 {
                let t = sq[k] + carry;
                sq[k] = t % B;
                carry = t / B;
                k += 1;
            }
        }
        i += 1;
    }
    sq
}

#[inline]
fn inc_9(x: &mut [i64; NL]) {
    let mut i = 0;
    while i < NL {
        let t = x[i] + 1;
        if t < B {
            x[i] = t;
            break;
        }
        x[i] = 0;
        i += 1;
    }
}

#[inline]
fn dec_9(x: &mut [i64; NL]) {
    let mut i = 0;
    while i < NL {
        if x[i] > 0 {
            x[i] -= 1;
            break;
        }
        x[i] = B - 1;
        i += 1;
    }
}

/// Compute the 80-digit round-half-even integer root `(q_rne, exp_rne, is_pow10_79, is_all_9_80)`.
fn isqrt_rne(r: &AtlasDec80Rec) -> Result<([i64; NL], i64, bool, bool), i32> {
    if rec_is_zero(r) || r.v[0] != 0 {
        return Err(ATLAS_BRANCH);
    }
    let nl = limbs_count(r);
    let nd = nd_from_limbs(r, nl);
    let e = r.v[1];
    let adj_c = e + (nd as i64) - 1;
    if e < ATLAS_MI_ETINY || adj_c > ATLAS_MI_EMAX {
        return Err(ATLAS_FALLBACK);
    }
    let adj_r = adj_c.div_euclid(2);
    let exp_80 = adj_r - ((PREC as i64) - 1);
    let shift = (e - 2 * exp_80) as usize;

    let mut m = [0i64; 18];
    let mut i = 0;
    while i < nl {
        m[i] = r.v[2 + i];
        i += 1;
    }
    shl10(&mut m, 18, shift);

    let b128 = B as u128;
    let m_top = (((m[17] as u128) * b128 + (m[16] as u128)) * b128 + (m[15] as u128)) * b128
        + (m[14] as u128);
    let x0 = isqrt_u128(m_top) + 1;

    let mut s = [0i64; NL];
    s[7] = (x0 % (B as u64)) as i64;
    s[8] = (x0 / (B as u64)) as i64;

    let mut iter = 0;
    while iter < 16 {
        let mut u = [0i64; W];
        let mut q = [0i64; W];
        i = 0;
        while i < 18 {
            u[i] = m[i];
            i += 1;
        }
        knuth_d_div(&mut u, 18, &s, NL, &mut q);
        let mut s10 = [0i64; 10];
        i = 0;
        while i < NL {
            s10[i] = s[i];
            i += 1;
        }
        if cmp_mag(&q[..10], &s10, 10) >= 0 {
            break;
        }
        let mut sum = [0i64; 10];
        let mut carry = 0i64;
        i = 0;
        while i < 10 {
            let t = s10[i] + q[i] + carry;
            sum[i] = t % B;
            carry = t / B;
            i += 1;
        }
        let mut x_next = [0i64; 10];
        let mut rem_bit = 0i64;
        i = 10;
        while i > 0 {
            i -= 1;
            let t = rem_bit * B + sum[i];
            x_next[i] = t >> 1;
            rem_bit = t & 1;
        }
        if cmp_mag(&x_next, &s10, 10) >= 0 {
            break;
        }
        i = 0;
        while i < NL {
            s[i] = x_next[i];
            i += 1;
        }
        iter += 1;
    }

    let mut sq = sq_9(&s);
    while cmp_mag(&sq, &m, 18) > 0 {
        dec_9(&mut s);
        sq = sq_9(&s);
    }
    let mut rem = m;
    sub_mag(&mut rem, &sq, 18);

    loop {
        let mut two_s1 = [0i64; 10];
        let mut carry = 1i64;
        i = 0;
        while i < NL {
            let t = (s[i] << 1) + carry;
            two_s1[i] = t % B;
            carry = t / B;
            i += 1;
        }
        two_s1[9] = carry;

        let mut high_nonzero = false;
        i = 10;
        while i < 18 {
            if rem[i] != 0 {
                high_nonzero = true;
                break;
            }
            i += 1;
        }
        if !high_nonzero && cmp_mag(&rem[..10], &two_s1, 10) < 0 {
            break;
        }
        let mut borrow = 0i64;
        i = 0;
        while i < 18 {
            let rhs = if i < 10 { two_s1[i] } else { 0 };
            let mut t = rem[i] - rhs - borrow;
            if t < 0 {
                t += B;
                borrow = 1;
            } else {
                borrow = 0;
            }
            rem[i] = t;
            i += 1;
        }
        inc_9(&mut s);
    }

    // Halfway tie M == (S + 1/2)^2 is impossible for integer M; R > S selects round-up.
    let mut q_rne = s;
    let mut exp_rne = exp_80;
    if cmp_mag(&rem[..NL], &s, NL) > 0 {
        inc_9(&mut q_rne);
        if q_rne[NL - 1] >= 100_000_000 {
            shr10(&mut q_rne, NL, 1);
            exp_rne += 1;
        }
    }

    let mut is_pow10_79 = q_rne[NL - 1] == 10_000_000;
    let mut is_all_9_80 = q_rne[NL - 1] == 99_999_999;
    i = 0;
    while i < NL - 1 {
        if q_rne[i] != 0 {
            is_pow10_79 = false;
        }
        if q_rne[i] != B - 1 {
            is_all_9_80 = false;
        }
        i += 1;
    }

    Ok((q_rne, exp_rne, is_pow10_79, is_all_9_80))
}

fn finish_isqrt_dir(
    mut q_rne: [i64; NL],
    mut exp_rne: i64,
    is_pow10_79: bool,
    is_all_9_80: bool,
    floor: bool,
    out: &mut AtlasDec80Rec,
) -> i32 {
    if floor {
        if is_pow10_79 {
            let mut i = 0;
            while i < NL - 1 {
                q_rne[i] = B - 1;
                i += 1;
            }
            q_rne[NL - 1] = 99_999_999;
            exp_rne -= 1;
        } else {
            dec_9(&mut q_rne);
        }
    } else if is_all_9_80 {
        let mut i = 0;
        while i < NL - 1 {
            q_rne[i] = 0;
            i += 1;
        }
        q_rne[NL - 1] = 10_000_000;
        exp_rne += 1;
    } else {
        inc_9(&mut q_rne);
    }

    let out_adj = exp_rne + (PREC as i64) - 1;
    if out_adj > ATLAS_MI_EMAX {
        return ATLAS_OVERFLOW;
    }
    if exp_rne < ATLAS_MI_ETINY || out_adj < ATLAS_MI_EMIN {
        return ATLAS_FALLBACK;
    }
    pack_rec(&q_rne, NL, 0, exp_rne, out);
    ATLAS_OK
}

/// Exact 80-digit integer `isqrt` producing `next_minus(round_half_even(sqrt(r)))` when
/// `floor == true` and `next_plus(round_half_even(sqrt(r)))` when `floor == false`,
/// matching `DecimalIntervals.sqrt` and `compiled_leaf_limbs.jet_sqrt` bit-for-bit.
fn isqrt_rec(r: &AtlasDec80Rec, floor: bool, out: &mut AtlasDec80Rec) -> i32 {
    let (q_rne, exp_rne, is_pow10_79, is_all_9_80) = match isqrt_rne(r) {
        Ok(v) => v,
        Err(st) => return st,
    };
    finish_isqrt_dir(q_rne, exp_rne, is_pow10_79, is_all_9_80, floor, out)
}

// ---- Interval operations ----

#[inline]
pub fn classify_ends(x0: &AtlasDec80Rec, x1: &AtlasDec80Rec) -> (bool, bool, u8) {
    let z0 = rec_is_zero(x0);
    let z1 = rec_is_zero(x1);
    let live = !(z0 && z1);
    let pt = rec_cmp(x0, x1) == 0;
    let cls = if z0 || z1 {
        0
    } else if x0.v[0] == 0 {
        1
    } else if x1.v[0] == 1 {
        2
    } else {
        3
    };
    (live, pt, cls)
}

#[allow(clippy::too_many_arguments)]
pub fn product_ends(
    x0: &AtlasDec80Rec,
    x1: &AtlasDec80Rec,
    kx_pt: bool,
    cx: u8,
    y0: &AtlasDec80Rec,
    y1: &AtlasDec80Rec,
    ky_pt: bool,
    cy: u8,
    p0: &mut AtlasDec80Rec,
    p1: &mut AtlasDec80Rec,
) -> i32 {
    if kx_pt && ky_pt {
        let (s_lo, s_hi) = rec_mul_both(x0, y0, p0, p1);
        if s_lo != ATLAS_OK {
            return s_lo;
        }
        return s_hi;
    }
    let mut tmp = AtlasDec80Rec::ZERO;
    if cx == 0 || cy == 0 {
        let xs_arr = [x0, x1];
        let ys_arr = [y0, y1];
        let nx = if rec_eq_raw(x0, x1) { 1usize } else { 2usize };
        let ny = if rec_eq_raw(y0, y1) { 1usize } else { 2usize };
        let mut first_hi_err = ATLAS_OK;
        let mut first = true;
        let mut i = 0;
        while i < nx {
            let mut j = 0;
            while j < ny {
                let mut lo_c = AtlasDec80Rec::ZERO;
                let mut hi_c = AtlasDec80Rec::ZERO;
                let (s_lo, s_hi) = rec_mul_both(xs_arr[i], ys_arr[j], &mut lo_c, &mut hi_c);
                if s_lo != ATLAS_OK {
                    return s_lo;
                }
                if first || rec_cmp(&lo_c, p0) < 0 {
                    *p0 = lo_c;
                }
                if first_hi_err == ATLAS_OK {
                    if s_hi != ATLAS_OK {
                        first_hi_err = s_hi;
                    } else if first || rec_cmp(&hi_c, p1) > 0 {
                        *p1 = hi_c;
                    }
                }
                first = false;
                j += 1;
            }
            i += 1;
        }
        return first_hi_err;
    }
    if cx == 3 && cy == 3 {
        let mut s = rec_mul(x0, y1, true, p0);
        if s != ATLAS_OK {
            return s;
        }
        s = rec_mul(x1, y0, true, &mut tmp);
        if s != ATLAS_OK {
            return s;
        }
        if rec_cmp(&tmp, p0) < 0 {
            *p0 = tmp;
        }
        s = rec_mul(x0, y0, false, p1);
        if s != ATLAS_OK {
            return s;
        }
        s = rec_mul(x1, y1, false, &mut tmp);
        if s != ATLAS_OK {
            return s;
        }
        if rec_cmp(&tmp, p1) > 0 {
            *p1 = tmp;
        }
        return ATLAS_OK;
    }
    let (lx, ly, hx, hy) = match (cx, cy) {
        (1, 1) => (x0, y0, x1, y1),
        (1, 2) => (x1, y0, x0, y1),
        (1, _) => (x1, y0, x1, y1),
        (2, 1) => (x0, y1, x1, y0),
        (2, 2) => (x1, y1, x0, y0),
        (2, _) => (x0, y1, x0, y0),
        (_, 1) => (x0, y1, x1, y1),
        _ => (x1, y0, x0, y0),
    };
    let s = rec_mul(lx, ly, true, p0);
    if s != ATLAS_OK {
        return s;
    }
    rec_mul(hx, hy, false, p1)
}

pub fn div_ends(
    a0: &AtlasDec80Rec,
    a1: &AtlasDec80Rec,
    b0: &AtlasDec80Rec,
    b1: &AtlasDec80Rec,
    p0: &mut AtlasDec80Rec,
    p1: &mut AtlasDec80Rec,
) -> i32 {
    if (rec_is_zero(b0) || b0.v[0] == 1) && (rec_is_zero(b1) || b1.v[0] == 0) {
        return ATLAS_BRANCH;
    }
    let corners_a = [a0, a1];
    let corners_b = [b0, b1];
    let na = if rec_eq_raw(a0, a1) { 1usize } else { 2usize };
    let nb = if rec_eq_raw(b0, b1) { 1usize } else { 2usize };
    let mut fallback = false;
    let mut hi_overflow = false;
    let mut first = true;
    let mut i = 0;
    while i < na {
        let mut j = 0;
        while j < nb {
            let mut lo_c = AtlasDec80Rec::ZERO;
            let mut hi_c = AtlasDec80Rec::ZERO;
            let (s_lo, s_hi) = rec_div_both(corners_a[i], corners_b[j], &mut lo_c, &mut hi_c);
            if s_lo == ATLAS_OVERFLOW {
                return ATLAS_OVERFLOW;
            }
            if s_lo == ATLAS_FALLBACK {
                fallback = true;
            } else if !fallback && (first || rec_cmp(&lo_c, p0) < 0) {
                *p0 = lo_c;
            }
            if s_hi == ATLAS_OVERFLOW {
                hi_overflow = true;
            } else if s_hi == ATLAS_FALLBACK {
                fallback = true;
            } else if !fallback && !hi_overflow && (first || rec_cmp(&hi_c, p1) > 0) {
                *p1 = hi_c;
            }
            first = false;
            j += 1;
        }
        i += 1;
    }
    if hi_overflow {
        ATLAS_OVERFLOW
    } else if fallback {
        ATLAS_FALLBACK
    } else {
        ATLAS_OK
    }
}

#[inline]
pub fn iv_is_zero(a: &AtlasDecIv80) -> bool {
    rec_is_zero(&a.lo) && rec_is_zero(&a.hi)
}

#[inline]
pub fn iv_equal(a: &AtlasDecIv80, b: &AtlasDecIv80) -> bool {
    rec_cmp(&a.lo, &b.lo) == 0 && rec_cmp(&a.hi, &b.hi) == 0
}

#[inline]
pub fn iv_sgn_pair(a: &AtlasDecIv80) -> (i32, i32) {
    (rec_sgn(&a.lo), rec_sgn(&a.hi))
}

#[inline]
pub fn iv_is_pos(a: &AtlasDecIv80) -> bool {
    !rec_is_zero(&a.lo) && a.lo.v[0] == 0
}

#[inline]
pub fn iv_is_neg(a: &AtlasDecIv80) -> bool {
    !rec_is_zero(&a.hi) && a.hi.v[0] == 1
}

#[inline]
pub fn iv_straddles_zero(a: &AtlasDecIv80) -> bool {
    let (s0, s1) = iv_sgn_pair(a);
    s0 <= 0 && 0 <= s1
}

#[inline]
pub fn iv_neg(a: &AtlasDecIv80, out: &mut AtlasDecIv80) {
    let lo = rec_neg(&a.hi);
    let hi = rec_neg(&a.lo);
    out.lo = lo;
    out.hi = hi;
}

#[inline]
pub fn iv_intersect(a: &AtlasDecIv80, b: &AtlasDecIv80, out: &mut AtlasDecIv80) {
    let mut lo = AtlasDec80Rec::ZERO;
    let mut hi = AtlasDec80Rec::ZERO;
    rec_max(&a.lo, &b.lo, &mut lo);
    rec_min(&a.hi, &b.hi, &mut hi);
    out.lo = lo;
    out.hi = hi;
}

pub fn iv_add(a: &AtlasDecIv80, b: &AtlasDecIv80, out: &mut AtlasDecIv80) -> i32 {
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let s = rec_add(&a.lo, &b.lo, true, &mut p0);
    if s != ATLAS_OK {
        return s;
    }
    let s2 = rec_add(&a.hi, &b.hi, false, &mut p1);
    if s2 != ATLAS_OK {
        return s2;
    }
    out.lo = p0;
    out.hi = p1;
    ATLAS_OK
}

pub fn iv_sub(a: &AtlasDecIv80, b: &AtlasDecIv80, out: &mut AtlasDecIv80) -> i32 {
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let s = rec_sub(&a.lo, &b.hi, true, &mut p0);
    if s != ATLAS_OK {
        return s;
    }
    let s2 = rec_sub(&a.hi, &b.lo, false, &mut p1);
    if s2 != ATLAS_OK {
        return s2;
    }
    out.lo = p0;
    out.hi = p1;
    ATLAS_OK
}

pub fn iv_mul(a: &AtlasDecIv80, b: &AtlasDecIv80, out: &mut AtlasDecIv80) -> i32 {
    let (_, pa, ca) = classify_ends(&a.lo, &a.hi);
    let (_, pb, cb) = classify_ends(&b.lo, &b.hi);
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let s = product_ends(&a.lo, &a.hi, pa, ca, &b.lo, &b.hi, pb, cb, &mut p0, &mut p1);
    if s != ATLAS_OK {
        return s;
    }
    out.lo = p0;
    out.hi = p1;
    ATLAS_OK
}

pub fn iv_sqrt(a: &AtlasDecIv80, out: &mut AtlasDecIv80) -> i32 {
    if rec_is_zero(&a.lo) || a.lo.v[0] == 1 {
        return ATLAS_BRANCH;
    }
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let (s, s2) = if rec_eq_raw(&a.lo, &a.hi) {
        let (q_rne, exp_rne, is_pow10_79, is_all_9_80) = match isqrt_rne(&a.lo) {
            Ok(v) => v,
            Err(st) => return st,
        };
        let s_lo = finish_isqrt_dir(q_rne, exp_rne, is_pow10_79, is_all_9_80, true, &mut p0);
        if s_lo == ATLAS_OVERFLOW {
            return ATLAS_OVERFLOW;
        }
        let s_hi = finish_isqrt_dir(q_rne, exp_rne, is_pow10_79, is_all_9_80, false, &mut p1);
        (s_lo, s_hi)
    } else {
        let s_lo = isqrt_rec(&a.lo, true, &mut p0);
        if s_lo == ATLAS_OVERFLOW {
            return ATLAS_OVERFLOW;
        }
        let s_hi = isqrt_rec(&a.hi, false, &mut p1);
        (s_lo, s_hi)
    };
    if s2 == ATLAS_OVERFLOW {
        return ATLAS_OVERFLOW;
    }
    if s != ATLAS_OK {
        return s;
    }
    if s2 != ATLAS_OK {
        return s2;
    }
    out.lo = p0;
    out.hi = p1;
    ATLAS_OK
}
