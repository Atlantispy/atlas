//! Leaf Taylor-remainder enclosure (`enclose_leaf`) matching `compiled_leaf_jets.py`.

use crate::abi::*;
use crate::limbs;

/// Enclose both flux streams over `[-time_radius, +time_radius]`.
///
/// `coeffs` points to 2 contiguous `AtlasJet80`s (Pass-1 midpoint jets),
/// `derivs` points to 2 contiguous `AtlasJet80`s (Pass-2 interval jets),
/// `coeff_weights` points to 6 contiguous `AtlasDecIv80`s (`k = 0, 2, 4, 6, 8, 10`),
/// `last_weight` points to the `k = 12` weight, and `out_pairs` points to 2 output
/// `AtlasDecIv80` bounds.
pub fn enclose_leaf(
    coeffs: *const AtlasJet80,
    derivs: *const AtlasJet80,
    coeff_weights: *const AtlasDecIv80,
    last_weight: *const AtlasDecIv80,
    out_pairs: *mut AtlasDecIv80,
) -> i32 {
    if coeffs.is_null()
        || derivs.is_null()
        || coeff_weights.is_null()
        || last_weight.is_null()
        || out_pairs.is_null()
    {
        return ATLAS_ERR_INVALID;
    }

    let coeffs_s = unsafe { core::slice::from_raw_parts(coeffs, 2) };
    let derivs_s = unsafe { core::slice::from_raw_parts(derivs, 2) };
    let weights_s = unsafe { core::slice::from_raw_parts(coeff_weights, 6) };
    let last_w = unsafe { &*last_weight };
    let out_s = unsafe { core::slice::from_raw_parts_mut(out_pairs, 2) };

    let mut term_iv = AtlasDecIv80::ZERO;
    let mut next_iv = AtlasDecIv80::ZERO;

    for stream in 0..2 {
        let mut val_iv = AtlasDecIv80::ZERO;
        for idx in 0..6 {
            let k = idx * 2;
            let st = limbs::iv_mul(&coeffs_s[stream].c[k], &weights_s[idx], &mut term_iv);
            if st != ATLAS_OK {
                return st;
            }
            let st2 = limbs::iv_add(&val_iv, &term_iv, &mut next_iv);
            if st2 != ATLAS_OK {
                return st2;
            }
            val_iv = next_iv;
        }
        let st = limbs::iv_mul(&derivs_s[stream].c[ATLAS_MI_ORDER], last_w, &mut term_iv);
        if st != ATLAS_OK {
            return st;
        }
        let st2 = limbs::iv_add(&val_iv, &term_iv, &mut next_iv);
        if st2 != ATLAS_OK {
            return st2;
        }
        out_s[stream] = next_iv;
    }

    ATLAS_OK
}
