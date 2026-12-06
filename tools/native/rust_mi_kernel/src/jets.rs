//! Exact 80-digit Taylor-jet (ORDER=12, N1=13) arithmetic and rotation kernels.
//!
//! Matches `compiled_leaf_limbs.py` bit-for-bit with stack-only storage and zero `unsafe`.

use crate::abi::{
    ATLAS_BRANCH, ATLAS_MI_EMAX, ATLAS_MI_EMIN, ATLAS_MI_ETINY, ATLAS_MI_LIMB_BASE, ATLAS_MI_N1,
    ATLAS_MI_NLIMBS, ATLAS_MI_PREC, ATLAS_OK, AtlasDec80Rec, AtlasDecIv80, AtlasJet80,
};
use crate::limbs::{
    add_zero_to_rec, classify_ends, div_ends, iv_add, iv_intersect, iv_neg, iv_sqrt, iv_sub,
    product_ends, rec_add, rec_cmp, rec_is_zero, rec_sub,
};

const N1: usize = ATLAS_MI_N1;
const B: i64 = ATLAS_MI_LIMB_BASE;
const NL: usize = ATLAS_MI_NLIMBS;
const PREC: usize = ATLAS_MI_PREC as usize;
const POW10_CONST: [i64; 10] = [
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

const fn const_shr10(c: &mut [i64; 10], mut n: usize, d: usize) -> bool {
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
        let div = POW10_CONST[r];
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

const fn const_inv_rec(k: i64, floor: bool) -> AtlasDec80Rec {
    if k == 1 {
        return AtlasDec80Rec::ONE;
    }
    let nb = if k < 10 { 1 } else { 2 };
    let shift = PREC + 1 + nb - 1; // na = 1 => nb - 1 + 81
    let mut exp = -(shift as i64);
    let mut u = [0i64; 10];
    u[9] = if nb == 1 { 1 } else { 10 }; // 10^81 or 10^82
    let mut c = [0i64; 10];
    let mut rem = 0i64;
    let mut i = 10usize;
    while i > 0 {
        i -= 1;
        let t = rem * B + u[i];
        c[i] = t / k;
        rem = t % k;
    }
    let mut nc = 10usize;
    while nc > 0 && c[nc - 1] == 0 {
        nc -= 1;
    }
    let rem_nonzero = rem != 0;
    if !rem_nonzero {
        let max_qz = ((-exp) / 9) as usize;
        let mut qz = 0usize;
        while qz < max_qz && qz < nc && c[qz] == 0 {
            qz += 1;
        }
        if qz > 0 {
            let mut m = 0;
            while m < nc - qz {
                c[m] = c[m + qz];
                m += 1;
            }
            while m < nc {
                c[m] = 0;
                m += 1;
            }
            nc -= qz;
            exp += 9 * (qz as i64);
        }
        if exp < 0 && nc > 0 {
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
            let rem_exp = (-exp) as usize;
            let d_strip = if tz < rem_exp { tz } else { rem_exp };
            if d_strip > 0 {
                const_shr10(&mut c, nc, d_strip);
                exp += d_strip as i64;
            }
        }
    }
    let mut nl = nc;
    while nl > 0 && c[nl - 1] == 0 {
        nl -= 1;
    }
    let mut top = c[nl - 1];
    let mut d_top = 0usize;
    while top > 0 {
        top /= 10;
        d_top += 1;
    }
    let nd = (nl - 1) * 9 + d_top;
    if nd > PREC {
        let d = nd - PREC;
        let sticky = const_shr10(&mut c, nl, d) || rem_nonzero;
        exp += d as i64;
        if sticky && !floor {
            let mut carry = 1i64;
            let mut m = 0usize;
            while carry != 0 && m < NL {
                let t = c[m] + 1;
                c[m] = t % B;
                carry = t / B;
                m += 1;
            }
            if c[NL - 1] >= 100_000_000 {
                const_shr10(&mut c, NL, 1);
                exp += 1;
            }
        }
    }
    let _ = (ATLAS_MI_ETINY, ATLAS_MI_EMIN, ATLAS_MI_EMAX);
    let mut v = [0i64; 11];
    v[1] = exp;
    let lim = if nl < NL { nl } else { NL };
    let mut m = 0;
    while m < lim {
        v[2 + m] = c[m];
        m += 1;
    }
    AtlasDec80Rec { v }
}

const fn build_inverse_limbs() -> [AtlasDecIv80; N1] {
    let mut arr = [AtlasDecIv80::ZERO; N1];
    let mut k = 1usize;
    while k < N1 {
        let ki = k as i64;
        arr[k] = AtlasDecIv80::from_pair(const_inv_rec(ki, true), const_inv_rec(ki, false));
        k += 1;
    }
    arr
}

/// Precomputed 80-digit directed-rounding intervals for `1/k`, `k = 1..12` (`INVERSE_LIMBS`).
pub const INVERSE_LIMBS: [AtlasDecIv80; N1] = build_inverse_limbs();

#[inline]
pub fn jet_zero(out: &mut AtlasJet80) {
    *out = AtlasJet80::ZERO;
}

#[inline]
pub fn jet_is_zero(a: &AtlasJet80) -> bool {
    let mut k = 0;
    while k < N1 {
        if !rec_is_zero(&a.c[k].lo) || !rec_is_zero(&a.c[k].hi) {
            return false;
        }
        k += 1;
    }
    true
}

#[inline]
pub fn jet_equal(a: &AtlasJet80, b: &AtlasJet80) -> bool {
    let mut k = 0;
    while k < N1 {
        if rec_cmp(&a.c[k].lo, &b.c[k].lo) != 0 || rec_cmp(&a.c[k].hi, &b.c[k].hi) != 0 {
            return false;
        }
        k += 1;
    }
    true
}

#[inline]
pub fn jet_intersect(a: &AtlasJet80, b: &AtlasJet80, out: &mut AtlasJet80) {
    let mut k = 0;
    while k < N1 {
        iv_intersect(&a.c[k], &b.c[k], &mut out.c[k]);
        k += 1;
    }
}

#[inline]
pub fn jet_neg(a: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    let mut k = 0;
    while k < N1 {
        iv_neg(&a.c[k], &mut out.c[k]);
        k += 1;
    }
    ATLAS_OK
}

pub fn jet_add(a: &AtlasJet80, b: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    if jet_is_zero(a) {
        *out = *b;
        return ATLAS_OK;
    }
    if jet_is_zero(b) {
        *out = *a;
        return ATLAS_OK;
    }
    let mut k = 0;
    while k < N1 {
        let mut iv = AtlasDecIv80::ZERO;
        let s = iv_add(&a.c[k], &b.c[k], &mut iv);
        if s != ATLAS_OK {
            return s;
        }
        out.c[k] = iv;
        k += 1;
    }
    ATLAS_OK
}

pub fn jet_sub(a: &AtlasJet80, b: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    if jet_is_zero(a) {
        return jet_neg(b, out);
    }
    if jet_is_zero(b) {
        *out = *a;
        return ATLAS_OK;
    }
    let mut k = 0;
    while k < N1 {
        let mut iv = AtlasDecIv80::ZERO;
        let s = iv_sub(&a.c[k], &b.c[k], &mut iv);
        if s != ATLAS_OK {
            return s;
        }
        out.c[k] = iv;
        k += 1;
    }
    ATLAS_OK
}

pub fn jet_scale_iv(a: &AtlasJet80, scale: &AtlasDecIv80, out: &mut AtlasJet80) -> i32 {
    let (_, pf, cf) = classify_ends(&scale.lo, &scale.hi);
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let mut k = 0;
    while k < N1 {
        let (_, pa, ca) = classify_ends(&a.c[k].lo, &a.c[k].hi);
        let s = product_ends(
            &a.c[k].lo, &a.c[k].hi, pa, ca, &scale.lo, &scale.hi, pf, cf, &mut p0, &mut p1,
        );
        if s != ATLAS_OK {
            return s;
        }
        out.c[k].lo = p0;
        out.c[k].hi = p1;
        k += 1;
    }
    ATLAS_OK
}

#[inline]
fn product_iv(
    x: &AtlasDecIv80,
    kx_pt: bool,
    cx: u8,
    y: &AtlasDecIv80,
    ky_pt: bool,
    cy: u8,
    p0: &mut AtlasDec80Rec,
    p1: &mut AtlasDec80Rec,
) -> i32 {
    product_ends(&x.lo, &x.hi, kx_pt, cx, &y.lo, &y.hi, ky_pt, cy, p0, p1)
}

#[inline]
fn zero_range(out: &mut AtlasJet80, start: usize, end: usize) {
    let mut k = start;
    while k < end {
        out.c[k] = AtlasDecIv80::ZERO;
        k += 1;
    }
}

pub fn jet_mul(a: &AtlasJet80, b: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    let mut la = [false; N1];
    let mut pa = [false; N1];
    let mut ca = [0u8; N1];
    let mut lb = [false; N1];
    let mut pb = [false; N1];
    let mut cb = [0u8; N1];
    let mut la_idx = [0usize; N1];
    let mut lb_idx = [0usize; N1];
    let mut nla = 0usize;
    let mut nlb = 0usize;

    let mut k = 0;
    while k < N1 {
        let (l_a, p_a, c_a) = classify_ends(&a.c[k].lo, &a.c[k].hi);
        la[k] = l_a;
        pa[k] = p_a;
        ca[k] = c_a;
        if l_a {
            la_idx[nla] = k;
            nla += 1;
        }
        let (l_b, p_b, c_b) = classify_ends(&b.c[k].lo, &b.c[k].hi);
        lb[k] = l_b;
        pb[k] = p_b;
        cb[k] = c_b;
        if l_b {
            lb_idx[nlb] = k;
            nlb += 1;
        }
        k += 1;
    }

    if nla == 0 || nlb == 0 {
        *out = AtlasJet80::ZERO;
        return ATLAS_OK;
    }

    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;

    if nla == 1 {
        let fa = la_idx[0];
        zero_range(out, 0, fa);
        k = fa;
        while k < N1 {
            let j = k - fa;
            if lb[j] {
                let mut s = product_iv(&a.c[fa], pa[fa], ca[fa], &b.c[j], pb[j], cb[j], &mut p0, &mut p1);
                if s != ATLAS_OK {
                    return s;
                }
                s = add_zero_to_rec(&p0, true, &mut out.c[k].lo);
                if s != ATLAS_OK {
                    return s;
                }
                s = add_zero_to_rec(&p1, false, &mut out.c[k].hi);
                if s != ATLAS_OK {
                    return s;
                }
            } else {
                out.c[k] = AtlasDecIv80::ZERO;
            }
            k += 1;
        }
        return ATLAS_OK;
    }

    if nlb == 1 {
        let fb = lb_idx[0];
        zero_range(out, 0, fb);
        k = fb;
        while k < N1 {
            let i = k - fb;
            if la[i] {
                let mut s = product_iv(&a.c[i], pa[i], ca[i], &b.c[fb], pb[fb], cb[fb], &mut p0, &mut p1);
                if s != ATLAS_OK {
                    return s;
                }
                s = add_zero_to_rec(&p0, true, &mut out.c[k].lo);
                if s != ATLAS_OK {
                    return s;
                }
                s = add_zero_to_rec(&p1, false, &mut out.c[k].hi);
                if s != ATLAS_OK {
                    return s;
                }
            } else {
                out.c[k] = AtlasDecIv80::ZERO;
            }
            k += 1;
        }
        return ATLAS_OK;
    }

    let mut acc0 = AtlasDec80Rec::ZERO;
    let mut acc1 = AtlasDec80Rec::ZERO;
    let mut next0 = AtlasDec80Rec::ZERO;
    let mut next1 = AtlasDec80Rec::ZERO;

    if nla == N1 && nlb == N1 {
        k = 0;
        while k < N1 {
            let mut s = product_iv(&a.c[0], pa[0], ca[0], &b.c[k], pb[k], cb[k], &mut p0, &mut p1);
            if s != ATLAS_OK {
                return s;
            }
            s = add_zero_to_rec(&p0, true, &mut acc0);
            if s != ATLAS_OK {
                return s;
            }
            s = add_zero_to_rec(&p1, false, &mut acc1);
            if s != ATLAS_OK {
                return s;
            }
            let mut i = 1;
            while i <= k {
                let j = k - i;
                s = product_iv(&a.c[i], pa[i], ca[i], &b.c[j], pb[j], cb[j], &mut p0, &mut p1);
                if s != ATLAS_OK {
                    return s;
                }
                s = rec_add(&acc0, &p0, true, &mut next0);
                if s != ATLAS_OK {
                    return s;
                }
                s = rec_add(&acc1, &p1, false, &mut next1);
                if s != ATLAS_OK {
                    return s;
                }
                acc0 = next0;
                acc1 = next1;
                i += 1;
            }
            out.c[k].lo = acc0;
            out.c[k].hi = acc1;
            k += 1;
        }
        return ATLAS_OK;
    }

    let use_a = nla <= nlb;
    k = 0;
    while k < N1 {
        let mut live = false;
        if use_a {
            let mut idx = 0;
            while idx < nla {
                let i = la_idx[idx];
                if i > k {
                    break;
                }
                let j = k - i;
                if lb[j] {
                    let mut s = product_iv(&a.c[i], pa[i], ca[i], &b.c[j], pb[j], cb[j], &mut p0, &mut p1);
                    if s != ATLAS_OK {
                        return s;
                    }
                    if !live {
                        s = add_zero_to_rec(&p0, true, &mut acc0);
                        if s != ATLAS_OK {
                            return s;
                        }
                        s = add_zero_to_rec(&p1, false, &mut acc1);
                        if s != ATLAS_OK {
                            return s;
                        }
                        live = true;
                    } else {
                        s = rec_add(&acc0, &p0, true, &mut next0);
                        if s != ATLAS_OK {
                            return s;
                        }
                        s = rec_add(&acc1, &p1, false, &mut next1);
                        if s != ATLAS_OK {
                            return s;
                        }
                        acc0 = next0;
                        acc1 = next1;
                    }
                }
                idx += 1;
            }
        } else {
            let mut idx = nlb;
            while idx > 0 {
                idx -= 1;
                let j = lb_idx[idx];
                if j <= k {
                    let i = k - j;
                    if la[i] {
                        let mut s = product_iv(&a.c[i], pa[i], ca[i], &b.c[j], pb[j], cb[j], &mut p0, &mut p1);
                        if s != ATLAS_OK {
                            return s;
                        }
                        if !live {
                            s = add_zero_to_rec(&p0, true, &mut acc0);
                            if s != ATLAS_OK {
                                return s;
                            }
                            s = add_zero_to_rec(&p1, false, &mut acc1);
                            if s != ATLAS_OK {
                                return s;
                            }
                            live = true;
                        } else {
                            s = rec_add(&acc0, &p0, true, &mut next0);
                            if s != ATLAS_OK {
                                return s;
                            }
                            s = rec_add(&acc1, &p1, false, &mut next1);
                            if s != ATLAS_OK {
                                return s;
                            }
                            acc0 = next0;
                            acc1 = next1;
                        }
                    }
                }
            }
        }
        if live {
            out.c[k].lo = acc0;
            out.c[k].hi = acc1;
        } else {
            out.c[k] = AtlasDecIv80::ZERO;
        }
        k += 1;
    }
    ATLAS_OK
}

pub fn jet_div(a: &AtlasJet80, b: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    let b0 = &b.c[0];
    if (rec_is_zero(&b0.lo) || b0.lo.v[0] == 1) && (rec_is_zero(&b0.hi) || b0.hi.v[0] == 0) {
        return ATLAS_BRANCH;
    }
    let mut pb = [false; N1];
    let mut cb = [0u8; N1];
    let mut pr = [false; N1];
    let mut cr = [0u8; N1];

    let mut k = 0;
    while k < N1 {
        let (_, p, c) = classify_ends(&b.c[k].lo, &b.c[k].hi);
        pb[k] = p;
        cb[k] = c;
        k += 1;
    }

    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let mut num0 = AtlasDec80Rec::ZERO;
    let mut num1 = AtlasDec80Rec::ZERO;
    let mut next0 = AtlasDec80Rec::ZERO;
    let mut next1 = AtlasDec80Rec::ZERO;

    k = 0;
    while k < N1 {
        let mut t0 = AtlasDec80Rec::ZERO;
        let mut t1 = AtlasDec80Rec::ZERO;
        let mut i = 1;
        while i <= k {
            let mut s = product_iv(
                &b.c[i],
                pb[i],
                cb[i],
                &out.c[k - i],
                pr[k - i],
                cr[k - i],
                &mut p0,
                &mut p1,
            );
            if s != ATLAS_OK {
                return s;
            }
            s = rec_add(&t0, &p0, true, &mut next0);
            if s != ATLAS_OK {
                return s;
            }
            s = rec_add(&t1, &p1, false, &mut next1);
            if s != ATLAS_OK {
                return s;
            }
            t0 = next0;
            t1 = next1;
            i += 1;
        }
        let mut s = rec_sub(&a.c[k].lo, &t1, true, &mut num0);
        if s != ATLAS_OK {
            return s;
        }
        s = rec_sub(&a.c[k].hi, &t0, false, &mut num1);
        if s != ATLAS_OK {
            return s;
        }
        s = div_ends(&num0, &num1, &b0.lo, &b0.hi, &mut p0, &mut p1);
        if s != ATLAS_OK {
            return s;
        }
        out.c[k].lo = p0;
        out.c[k].hi = p1;
        let (_, pk, ck) = classify_ends(&out.c[k].lo, &out.c[k].hi);
        pr[k] = pk;
        cr[k] = ck;
        k += 1;
    }
    ATLAS_OK
}

pub fn jet_sqrt(a: &AtlasJet80, out: &mut AtlasJet80) -> i32 {
    if jet_is_zero(a) {
        *out = AtlasJet80::ZERO;
        return ATLAS_OK;
    }
    if rec_is_zero(&a.c[0].lo) || a.c[0].lo.v[0] == 1 {
        return ATLAS_BRANCH;
    }
    let mut k0 = AtlasDecIv80::ZERO;
    let s = iv_sqrt(&a.c[0], &mut k0);
    if s != ATLAS_OK {
        return s;
    }
    out.c[0] = k0;

    let mut pr = [false; N1];
    let mut cr = [0u8; N1];
    let (_, pt0, cls0) = classify_ends(&out.c[0].lo, &out.c[0].hi);
    pr[0] = pt0;
    cr[0] = cls0;

    let mut denom0 = AtlasDec80Rec::ZERO;
    let mut denom1 = AtlasDec80Rec::ZERO;
    let s2 = product_ends(
        &AtlasDec80Rec::TWO,
        &AtlasDec80Rec::TWO,
        true,
        1,
        &out.c[0].lo,
        &out.c[0].hi,
        pt0,
        cls0,
        &mut denom0,
        &mut denom1,
    );
    if s2 != ATLAS_OK {
        return s2;
    }
    if (rec_is_zero(&denom0) || denom0.v[0] == 1) && (rec_is_zero(&denom1) || denom1.v[0] == 0) {
        return ATLAS_BRANCH;
    }

    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let mut num0 = AtlasDec80Rec::ZERO;
    let mut num1 = AtlasDec80Rec::ZERO;
    let mut next0 = AtlasDec80Rec::ZERO;
    let mut next1 = AtlasDec80Rec::ZERO;

    let mut k = 1usize;
    while k < N1 {
        let mut t0 = AtlasDec80Rec::ZERO;
        let mut t1 = AtlasDec80Rec::ZERO;
        let mut i = 1usize;
        while i < k {
            let mut st = product_iv(
                &out.c[i],
                pr[i],
                cr[i],
                &out.c[k - i],
                pr[k - i],
                cr[k - i],
                &mut p0,
                &mut p1,
            );
            if st != ATLAS_OK {
                return st;
            }
            st = rec_add(&t0, &p0, true, &mut next0);
            if st != ATLAS_OK {
                return st;
            }
            st = rec_add(&t1, &p1, false, &mut next1);
            if st != ATLAS_OK {
                return st;
            }
            t0 = next0;
            t1 = next1;
            i += 1;
        }
        let mut st = rec_sub(&a.c[k].lo, &t1, true, &mut num0);
        if st != ATLAS_OK {
            return st;
        }
        st = rec_sub(&a.c[k].hi, &t0, false, &mut num1);
        if st != ATLAS_OK {
            return st;
        }
        st = div_ends(&num0, &num1, &denom0, &denom1, &mut p0, &mut p1);
        if st != ATLAS_OK {
            return st;
        }
        out.c[k].lo = p0;
        out.c[k].hi = p1;
        let (_, pk, ck) = classify_ends(&out.c[k].lo, &out.c[k].hi);
        pr[k] = pk;
        cr[k] = ck;
        k += 1;
    }
    ATLAS_OK
}

#[inline]
fn rot_step(
    r_a: &AtlasDecIv80,
    pt_r_a: bool,
    cls_r_a: u8,
    p_b: &AtlasDecIv80,
    pt_p_b: bool,
    cls_p_b: u8,
    r_b: &AtlasDecIv80,
    pt_r_b: bool,
    cls_r_b: u8,
    p_a: &AtlasDecIv80,
    pt_p_a: bool,
    cls_p_a: u8,
    inv: &AtlasDecIv80,
    pt_inv: bool,
    cls_inv: u8,
    dst: &mut AtlasDecIv80,
) -> i32 {
    let mut pa0 = AtlasDec80Rec::ZERO;
    let mut pa1 = AtlasDec80Rec::ZERO;
    let mut p0 = AtlasDec80Rec::ZERO;
    let mut p1 = AtlasDec80Rec::ZERO;
    let mut d0 = AtlasDec80Rec::ZERO;
    let mut d1 = AtlasDec80Rec::ZERO;

    let mut s = product_iv(r_a, pt_r_a, cls_r_a, p_b, pt_p_b, cls_p_b, &mut pa0, &mut pa1);
    if s != ATLAS_OK {
        return s;
    }
    s = product_iv(r_b, pt_r_b, cls_r_b, p_a, pt_p_a, cls_p_a, &mut p0, &mut p1);
    if s != ATLAS_OK {
        return s;
    }
    s = rec_sub(&pa0, &p1, true, &mut d0);
    if s != ATLAS_OK {
        return s;
    }
    s = rec_sub(&pa1, &p0, false, &mut d1);
    if s != ATLAS_OK {
        return s;
    }
    let (_, pt_d, cls_d) = classify_ends(&d0, &d1);
    s = product_ends(&d0, &d1, pt_d, cls_d, &inv.lo, &inv.hi, pt_inv, cls_inv, &mut p0, &mut p1);
    if s != ATLAS_OK {
        return s;
    }
    dst.lo = p0;
    dst.hi = p1;
    ATLAS_OK
}

/// Fused `T._rotated` loop filling `out_cols[0..3]`, matching `rotated_limb_jets_kernel`.
pub fn rotated_jets(
    posed: &[AtlasDecIv80; 3],
    rates: &[AtlasDecIv80; 3],
    out_cols: &mut [AtlasJet80; 3],
) -> i32 {
    out_cols[0].c[0] = posed[0];
    out_cols[1].c[0] = posed[1];
    out_cols[2].c[0] = posed[2];

    let (_, pt_r0, cls_r0) = classify_ends(&rates[0].lo, &rates[0].hi);
    let (_, pt_r1, cls_r1) = classify_ends(&rates[1].lo, &rates[1].hi);
    let (_, pt_r2, cls_r2) = classify_ends(&rates[2].lo, &rates[2].hi);

    let mut k = 1usize;
    while k < N1 {
        let km1 = k - 1;
        let prev0 = out_cols[0].c[km1];
        let prev1 = out_cols[1].c[km1];
        let prev2 = out_cols[2].c[km1];

        let (_, pt_p0, cls_p0) = classify_ends(&prev0.lo, &prev0.hi);
        let (_, pt_p1, cls_p1) = classify_ends(&prev1.lo, &prev1.hi);
        let (_, pt_p2, cls_p2) = classify_ends(&prev2.lo, &prev2.hi);
        let inv = &INVERSE_LIMBS[k];
        let (_, pt_inv, cls_inv) = classify_ends(&inv.lo, &inv.hi);

        let mut s = rot_step(
            &rates[1],
            pt_r1,
            cls_r1,
            &prev2,
            pt_p2,
            cls_p2,
            &rates[2],
            pt_r2,
            cls_r2,
            &prev1,
            pt_p1,
            cls_p1,
            inv,
            pt_inv,
            cls_inv,
            &mut out_cols[0].c[k],
        );
        if s != ATLAS_OK {
            return s;
        }
        s = rot_step(
            &rates[2],
            pt_r2,
            cls_r2,
            &prev0,
            pt_p0,
            cls_p0,
            &rates[0],
            pt_r0,
            cls_r0,
            &prev2,
            pt_p2,
            cls_p2,
            inv,
            pt_inv,
            cls_inv,
            &mut out_cols[1].c[k],
        );
        if s != ATLAS_OK {
            return s;
        }
        s = rot_step(
            &rates[0],
            pt_r0,
            cls_r0,
            &prev1,
            pt_p1,
            cls_p1,
            &rates[1],
            pt_r1,
            cls_r1,
            &prev0,
            pt_p0,
            cls_p0,
            inv,
            pt_inv,
            cls_inv,
            &mut out_cols[2].c[k],
        );
        if s != ATLAS_OK {
            return s;
        }
        k += 1;
    }
    ATLAS_OK
}

/// Alias matching `compiled_leaf_limbs.rotated_limb_jets`.
#[inline]
pub fn rotated_limb_jets(
    posed: &[AtlasDecIv80; 3],
    rates: &[AtlasDecIv80; 3],
    out_cols: &mut [AtlasJet80; 3],
) -> i32 {
    rotated_jets(posed, rates, out_cols)
}
