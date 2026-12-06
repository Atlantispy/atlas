//! Exact 80-digit Taylor-jet (ORDER=12, N1=13) arithmetic kernels.
//!
//! Matches `compiled_leaf_limbs.py` bit-for-bit with stack-only storage and zero `unsafe`.

use crate::abi::{ATLAS_BRANCH, ATLAS_MI_N1, ATLAS_OK, AtlasDec80Rec, AtlasDecIv80, AtlasJet80};
use crate::limbs::{
    add_zero_to_rec, classify_ends, div_ends, iv_add, iv_intersect, iv_neg, iv_sqrt, iv_sub,
    product_ends, rec_add, rec_cmp, rec_is_zero, rec_sub,
};

const N1: usize = ATLAS_MI_N1;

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
