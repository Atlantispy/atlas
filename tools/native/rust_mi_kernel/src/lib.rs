//! Pure-Rust `#![no_std]` leaf-arena exact-arithmetic kernel (`atlas_mi_kernel`).

#![no_std]

pub mod abi;
pub mod annular;
pub mod arena;
pub mod clip;
pub mod enclose;
pub mod jets;
pub mod limbs;

use core::ffi::c_void;
use core::panic::PanicInfo;
use core::ptr;

use crate::abi::*;
use crate::arena::*;

#[panic_handler]
fn panic_handler(_: &PanicInfo) -> ! {
    // Fail fast on impossible panic so a worker exits visibly instead of spinning.
    unsafe {
        core::arch::asm!("ud2", options(noreturn, nomem, nostack));
    }
}

#[no_mangle]
pub static _fltused: i32 = 0;

/// Hardware-accelerated `memcpy` for `/NODEFAULTLIB` (avoids LLVM self-recursion).
#[no_mangle]
pub unsafe extern "C" fn memcpy(dst: *mut c_void, src: *const c_void, n: usize) -> *mut c_void {
    if n != 0 {
        core::arch::asm!(
            "rep movsb",
            inout("rdi") dst => _,
            inout("rsi") src => _,
            inout("rcx") n => _,
            options(nostack, preserves_flags),
        );
    }
    dst
}

/// Hardware-accelerated `memset` for `/NODEFAULTLIB` (avoids LLVM self-recursion).
#[no_mangle]
pub unsafe extern "C" fn memset(dst: *mut c_void, val: i32, n: usize) -> *mut c_void {
    if n != 0 {
        core::arch::asm!(
            "rep stosb",
            inout("rdi") dst => _,
            in("al") val as u8,
            inout("rcx") n => _,
            options(nostack, preserves_flags),
        );
    }
    dst
}

/// Overlap-safe `memmove` for `/NODEFAULTLIB` (forwards or backwards `rep movsb`).
#[no_mangle]
pub unsafe extern "C" fn memmove(dst: *mut c_void, src: *const c_void, n: usize) -> *mut c_void {
    if n == 0 || dst as *const c_void == src {
        return dst;
    }
    let d = dst as usize;
    let s = src as usize;
    if d < s || d >= s.wrapping_add(n) {
        memcpy(dst, src, n)
    } else {
        let db = (dst as *mut u8).add(n - 1);
        let sb = (src as *const u8).add(n - 1);
        core::arch::asm!(
            "std",
            "rep movsb",
            "cld",
            inout("rdi") db => _,
            inout("rsi") sb => _,
            inout("rcx") n => _,
            options(nostack),
        );
        dst
    }
}

/// Volatile byte `memcmp` for `/NODEFAULTLIB` (if LLVM emits any comparison call).
#[no_mangle]
pub unsafe extern "C" fn memcmp(a: *const c_void, b: *const c_void, n: usize) -> i32 {
    let ab = a as *const u8;
    let bb = b as *const u8;
    let mut i = 0usize;
    while i < n {
        let va = ptr::read_volatile(ab.add(i));
        let vb = ptr::read_volatile(bb.add(i));
        if va != vb {
            return (va as i32) - (vb as i32);
        }
        i += 1;
    }
    0
}

#[no_mangle]
pub extern "C" fn atlas_mi_abi_version() -> u32 {
    ATLAS_MI_ABI_VERSION
}

#[no_mangle]
pub extern "C" fn atlas_mi_contract_digest(out_sha256: *mut u8) -> i32 {
    if out_sha256.is_null() {
        return ATLAS_ERR_INVALID;
    }
    unsafe {
        ptr::copy_nonoverlapping(ATLAS_MI_CONTRACT_DIGEST.as_ptr(), out_sha256, 32);
    }
    ATLAS_OK
}

#[inline]
fn ranges_overlap(a: usize, a_len: usize, b: usize, b_len: usize) -> bool {
    a < b.saturating_add(b_len) && b < a.saturating_add(a_len)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_required_bytes(
    num_edges: u32,
    max_poly_verts: u32,
    ref_cap: u32,
    jet_pool_cap: u32,
    fixed_pull_cap: u32,
    moving_cut_cap: u32,
) -> usize {
    arena::required_bytes(
        num_edges,
        max_poly_verts,
        ref_cap,
        jet_pool_cap,
        fixed_pull_cap,
        moving_cut_cap,
    )
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_set_fixed_pull(
    arena_ptr: *mut u8,
    slot: u32,
    spec: *const AtlasFixedPullSpec,
) -> i32 {
    arena::arena_set_fixed_pull(arena_ptr, slot, spec)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_set_moving_cut(
    arena_ptr: *mut u8,
    slot: u32,
    spec: *const AtlasMovingCutSpec,
) -> i32 {
    arena::arena_set_moving_cut(arena_ptr, slot, spec)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_get_world_normal(
    arena_ptr: *const u8,
    edge_id: u32,
    out_norm3: *mut AtlasJet80,
) -> i32 {
    arena::arena_get_world_normal(arena_ptr, edge_id, out_norm3)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_get_line(
    arena_ptr: *const u8,
    edge_id: u32,
    out_line3: *mut AtlasJet80,
) -> i32 {
    arena::arena_get_line(arena_ptr, edge_id, out_line3)
}

#[no_mangle]
pub extern "C" fn atlas_mi_rotated_jets(
    posed: *const AtlasDecIv80,
    rates: *const AtlasDecIv80,
    out_c0: *mut AtlasJet80,
    out_c1: *mut AtlasJet80,
    out_c2: *mut AtlasJet80,
) -> i32 {
    if posed.is_null()
        || rates.is_null()
        || out_c0.is_null()
        || out_c1.is_null()
        || out_c2.is_null()
    {
        return ATLAS_ERR_INVALID;
    }
    let jsz = core::mem::size_of::<AtlasJet80>();
    let iv3 = 3 * core::mem::size_of::<AtlasDecIv80>();
    let outs = [out_c0 as usize, out_c1 as usize, out_c2 as usize];
    if ranges_overlap(outs[0], jsz, outs[1], jsz)
        || ranges_overlap(outs[0], jsz, outs[2], jsz)
        || ranges_overlap(outs[1], jsz, outs[2], jsz)
    {
        return ATLAS_ERR_INVALID;
    }
    let pa = posed as usize;
    let ra = rates as usize;
    for &o in &outs {
        if ranges_overlap(o, jsz, pa, iv3) || ranges_overlap(o, jsz, ra, iv3) {
            return ATLAS_ERR_INVALID;
        }
    }
    unsafe {
        let p_arr = &*(posed as *const [AtlasDecIv80; 3]);
        let r_arr = &*(rates as *const [AtlasDecIv80; 3]);
        jets::rotated_jets_cols(p_arr, r_arr, &mut *out_c0, &mut *out_c1, &mut *out_c2)
    }
}

#[allow(clippy::too_many_arguments)]
#[no_mangle]
pub extern "C" fn atlas_mi_cross3(
    a0: *const AtlasJet80,
    a1: *const AtlasJet80,
    a2: *const AtlasJet80,
    b0: *const AtlasJet80,
    b1: *const AtlasJet80,
    b2: *const AtlasJet80,
    out0: *mut AtlasJet80,
    out1: *mut AtlasJet80,
    out2: *mut AtlasJet80,
) -> i32 {
    if a0.is_null()
        || a1.is_null()
        || a2.is_null()
        || b0.is_null()
        || b1.is_null()
        || b2.is_null()
        || out0.is_null()
        || out1.is_null()
        || out2.is_null()
    {
        return ATLAS_ERR_INVALID;
    }
    let jsz = core::mem::size_of::<AtlasJet80>();
    let outs = [out0 as usize, out1 as usize, out2 as usize];
    if ranges_overlap(outs[0], jsz, outs[1], jsz)
        || ranges_overlap(outs[0], jsz, outs[2], jsz)
        || ranges_overlap(outs[1], jsz, outs[2], jsz)
    {
        return ATLAS_ERR_INVALID;
    }
    let ins = [
        a0 as usize,
        a1 as usize,
        a2 as usize,
        b0 as usize,
        b1 as usize,
        b2 as usize,
    ];
    for &o in &outs {
        for &inp in &ins {
            if ranges_overlap(o, jsz, inp, jsz) {
                return ATLAS_ERR_INVALID;
            }
        }
    }
    unsafe {
        jets::cross3_cols(
            &*a0,
            &*a1,
            &*a2,
            &*b0,
            &*b1,
            &*b2,
            &mut *out0,
            &mut *out1,
            &mut *out2,
        )
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_limb_chart_pre(
    chart_in: *const AtlasChartIn,
    chart_out: *mut AtlasChartOut,
) -> i32 {
    if chart_in.is_null() || chart_out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    if ranges_overlap(
        chart_in as usize,
        core::mem::size_of::<AtlasChartIn>(),
        chart_out as usize,
        core::mem::size_of::<AtlasChartOut>(),
    ) {
        return ATLAS_ERR_INVALID;
    }
    unsafe { jets::limb_chart_pre(&*chart_in, &mut *chart_out) }
}

#[no_mangle]
pub extern "C" fn atlas_mi_limb_chart_post(
    chart_in: *const AtlasChartIn,
    chart_out: *mut AtlasChartOut,
) -> i32 {
    if chart_in.is_null() || chart_out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    if ranges_overlap(
        chart_in as usize,
        core::mem::size_of::<AtlasChartIn>(),
        chart_out as usize,
        core::mem::size_of::<AtlasChartOut>(),
    ) {
        return ATLAS_ERR_INVALID;
    }
    unsafe { jets::limb_chart_post(&*chart_in, &mut *chart_out) }
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_init(
    raw_buf: *mut u8,
    raw_bytes: usize,
    cfg: *const AtlasLeafConfig,
) -> i32 {
    arena::arena_init(raw_buf, raw_bytes, cfg)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_set_line(
    arena_ptr: *mut u8,
    edge_id: u32,
    line: *const AtlasJet80,
) -> i32 {
    arena::arena_set_line(arena_ptr, edge_id, line)
}

#[no_mangle]
pub extern "C" fn atlas_mi_arena_set_sign(
    arena_ptr: *mut u8,
    edge_id: u32,
    poly_index: u32,
    poly_count: u32,
    sign_true: u32,
) -> i32 {
    arena::arena_set_sign(arena_ptr, edge_id, poly_index, poly_count, sign_true)
}

#[no_mangle]
pub extern "C" fn atlas_mi_iv_mul(
    a: *const AtlasDecIv80,
    b: *const AtlasDecIv80,
    out: *mut AtlasDecIv80,
) -> i32 {
    if a.is_null() || b.is_null() || out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let out_c: *const AtlasDecIv80 = out;
    if ptr::eq(a, out_c) || ptr::eq(b, out_c) {
        let av = unsafe { *a };
        let bv = unsafe { *b };
        unsafe { limbs::iv_mul(&av, &bv, &mut *out) }
    } else {
        unsafe { limbs::iv_mul(&*a, &*b, &mut *out) }
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_jet_mul(
    a: *const AtlasJet80,
    b: *const AtlasJet80,
    out: *mut AtlasJet80,
) -> i32 {
    if a.is_null() || b.is_null() || out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let out_c: *const AtlasJet80 = out;
    let a_eq = ptr::eq(a, out_c);
    let b_eq = ptr::eq(b, out_c);
    if !a_eq && !b_eq {
        return unsafe { jets::jet_mul(&*a, &*b, &mut *out) };
    }
    let mut scratch = core::mem::MaybeUninit::<AtlasJet80>::uninit();
    unsafe {
        let src = if a_eq { a } else { b };
        ptr::copy_nonoverlapping(src, scratch.as_mut_ptr(), 1);
        let saved = &*scratch.as_ptr();
        let ar = if a_eq { saved } else { &*a };
        let br = if b_eq { saved } else { &*b };
        jets::jet_mul(ar, br, &mut *out)
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_jet_div(
    a: *const AtlasJet80,
    b: *const AtlasJet80,
    out: *mut AtlasJet80,
) -> i32 {
    if a.is_null() || b.is_null() || out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let out_c: *const AtlasJet80 = out;
    let a_eq = ptr::eq(a, out_c);
    let b_eq = ptr::eq(b, out_c);
    if !a_eq && !b_eq {
        return unsafe { jets::jet_div(&*a, &*b, &mut *out) };
    }
    let mut scratch = core::mem::MaybeUninit::<AtlasJet80>::uninit();
    unsafe {
        let src = if a_eq { a } else { b };
        ptr::copy_nonoverlapping(src, scratch.as_mut_ptr(), 1);
        let saved = &*scratch.as_ptr();
        let ar = if a_eq { saved } else { &*a };
        let br = if b_eq { saved } else { &*b };
        jets::jet_div(ar, br, &mut *out)
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_jet_sqrt(a: *const AtlasJet80, out: *mut AtlasJet80) -> i32 {
    if a.is_null() || out.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let out_c: *const AtlasJet80 = out;
    if !ptr::eq(a, out_c) {
        return unsafe { jets::jet_sqrt(&*a, &mut *out) };
    }
    let mut scratch = core::mem::MaybeUninit::<AtlasJet80>::uninit();
    unsafe {
        ptr::copy_nonoverlapping(a, scratch.as_mut_ptr(), 1);
        let saved = &*scratch.as_ptr();
        jets::jet_sqrt(saved, &mut *out)
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_leaf_begin(
    arena_ptr: *mut u8,
    pass_in: *const AtlasLeafPassInput,
) -> i32 {
    arena::leaf_begin(arena_ptr, pass_in)
}

#[no_mangle]
pub extern "C" fn atlas_mi_leaf_begin_from_chart(
    arena_ptr: *mut u8,
    pass_in: *const AtlasLeafPassInput,
    chart_out: *const AtlasChartOut,
) -> i32 {
    arena::leaf_begin_from_chart(arena_ptr, pass_in, chart_out)
}

#[inline]
fn finish_step(hdr: &mut AtlasArenaHeader, st: i32) -> i32 {
    if st == ATLAS_OK {
        hdr.state = STATE_FINISHED_OK;
    } else if st >= 10 {
        hdr.state = STATE_PAUSED_YIELD;
    } else {
        hdr.state = STATE_FINISHED_ERR;
    }
    st
}

fn step_flow_combine(
    hdr: &mut AtlasArenaHeader,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    if a.sub_step == 0 {
        let st = step_jet_sub(
            &mut hdr.fb,
            &a.outer0,
            &a.inner0,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 1;
    }
    if a.sub_step == 1 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &hdr.pass_in.velocity[0],
            &a.t0,
            &mut a.t1,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 2;
    }
    if a.sub_step == 2 {
        let st = step_jet_sub(
            &mut hdr.fb,
            &a.outer1,
            &a.inner1,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 3;
    }
    if a.sub_step == 3 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &hdr.pass_in.velocity[1],
            &a.t0,
            &mut a.t2,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 4;
    }
    if a.sub_step == 4 {
        let st = step_jet_add(&mut hdr.fb, &a.t1, &a.t2, &mut a.t3, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 5;
    }
    if a.sub_step == 5 {
        if hdr.flow_idx == 0 {
            let st = step_jet_scale_iv(
                &mut hdr.fb,
                &a.t3,
                &AtlasDecIv80::NEG_ONE,
                &mut hdr.flux0,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
        } else {
            hdr.flux1 = a.t3;
        }
    }
    ATLAS_OK
}

#[no_mangle]
pub extern "C" fn atlas_mi_leaf_step(
    arena_ptr: *mut u8,
    reply: *const AtlasYieldReply,
    out_req: *mut AtlasYieldReq,
) -> i32 {
    if out_req.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let (hdr, mem) = match validate_arena_mut(arena_ptr) {
        Ok(v) => v,
        Err(e) => return e,
    };
    let mut rep_opt = if hdr.state == STATE_PAUSED_YIELD {
        if reply.is_null() {
            return ATLAS_ERR_INVALID;
        }
        hdr.state = STATE_RUNNING;
        Some(unsafe { &*reply })
    } else if hdr.state == STATE_RUNNING {
        None
    } else {
        return ATLAS_ERR_INVALID;
    };

    let out_req_ref = unsafe { &mut *out_req };

    loop {
        match hdr.stage {
            STAGE_CHECK_ZERO_VEL => {
                if jets::jet_is_zero(&hdr.pass_in.velocity[0])
                    && jets::jet_is_zero(&hdr.pass_in.velocity[1])
                {
                    jets::jet_zero(&mut hdr.flux0);
                    jets::jet_zero(&mut hdr.flux1);
                    hdr.stage = STAGE_DONE;
                    return finish_step(hdr, ATLAS_OK);
                }
                if hdr.saved_poly_len == 0 {
                    jets::jet_zero(&mut hdr.flux0);
                    jets::jet_zero(&mut hdr.flux1);
                    hdr.stage = STAGE_DONE;
                    return finish_step(hdr, ATLAS_OK);
                }
                if hdr.cfg.num_clip_edges == 0 {
                    hdr.flow_idx = 0;
                    hdr.stage = STAGE_FLOW_CLIP;
                    let eid = hdr.cfg.flow_neg_edge;
                    let in_buf = hdr.saved_poly_buf;
                    let in_len = hdr.saved_poly_len;
                    let keep_base = hdr.counts.jet_pool_used;
                    clip::init_clip(hdr, eid, in_buf, 2, in_len, keep_base);
                } else {
                    hdr.clip_idx = 0;
                    hdr.stage = STAGE_CLIP_EDGES;
                    let eid = hdr.cfg.clip_edge_ids[0];
                    let in_len = hdr.saved_poly_len;
                    clip::init_clip(hdr, eid, 0, 1, in_len, 0);
                }
            }

            STAGE_CLIP_EDGES => {
                let st = clip::step_clip(hdr, mem, rep_opt.take(), out_req_ref);
                if st != ATLAS_OK {
                    return finish_step(hdr, st);
                }
                if hdr.clip.out_len == 0 {
                    jets::jet_zero(&mut hdr.flux0);
                    jets::jet_zero(&mut hdr.flux1);
                    hdr.stage = STAGE_DONE;
                    return finish_step(hdr, ATLAS_OK);
                }
                hdr.clip_idx += 1;
                if hdr.clip_idx < hdr.cfg.num_clip_edges {
                    let in_buf = hdr.clip.out_buf;
                    let out_buf = 1 - in_buf;
                    let in_len = hdr.clip.out_len;
                    let eid = hdr.cfg.clip_edge_ids[hdr.clip_idx as usize];
                    clip::init_clip(hdr, eid, in_buf, out_buf, in_len, 0);
                } else {
                    hdr.saved_poly_buf = hdr.clip.out_buf;
                    hdr.saved_poly_len = hdr.clip.out_len;
                    hdr.flow_idx = 0;
                    hdr.stage = STAGE_FLOW_CLIP;
                    let eid = hdr.cfg.flow_neg_edge;
                    let in_buf = hdr.saved_poly_buf;
                    let in_len = hdr.saved_poly_len;
                    let keep_base = hdr.counts.jet_pool_used;
                    clip::init_clip(hdr, eid, in_buf, 2, in_len, keep_base);
                }
            }

            STAGE_FLOW_CLIP => {
                let st = clip::step_clip(hdr, mem, rep_opt.take(), out_req_ref);
                if st != ATLAS_OK {
                    return finish_step(hdr, st);
                }
                hdr.stage = STAGE_FLOW_ANNULAR;
                let n_clipped = hdr.clip.out_len;
                annular::init_annular(hdr, 2, n_clipped);
            }

            STAGE_FLOW_ANNULAR => {
                let st = annular::step_annular(hdr, mem, rep_opt.take(), out_req_ref);
                if st != ATLAS_OK {
                    return finish_step(hdr, st);
                }
                hdr.stage = STAGE_FLOW_COMBINE;
                hdr.ann.sub_step = 0;
            }

            STAGE_FLOW_COMBINE => {
                let st = step_flow_combine(hdr, rep_opt.take(), out_req_ref);
                if st != ATLAS_OK {
                    return finish_step(hdr, st);
                }
                if hdr.flow_idx == 0 {
                    hdr.flow_idx = 1;
                    hdr.stage = STAGE_FLOW_CLIP;
                    hdr.counts.jet_pool_used = hdr.clip.keep_pool_base;
                    let eid = hdr.cfg.flow_pos_edge;
                    let in_buf = hdr.saved_poly_buf;
                    let in_len = hdr.saved_poly_len;
                    let keep_base = hdr.counts.jet_pool_used;
                    clip::init_clip(hdr, eid, in_buf, 2, in_len, keep_base);
                } else {
                    hdr.stage = STAGE_DONE;
                    return finish_step(hdr, ATLAS_OK);
                }
            }

            _ => return finish_step(hdr, ATLAS_ERR_INVALID),
        }
    }
}

#[no_mangle]
pub extern "C" fn atlas_mi_leaf_outputs(
    arena_ptr: *const u8,
    out_flux0: *mut AtlasJet80,
    out_flux1: *mut AtlasJet80,
    out_ref_count: *mut u32,
) -> i32 {
    arena::leaf_outputs(arena_ptr, out_flux0, out_flux1, out_ref_count)
}

#[no_mangle]
pub extern "C" fn atlas_mi_enclose_leaf(
    coeffs: *const AtlasJet80,
    derivs: *const AtlasJet80,
    coeff_weights: *const AtlasDecIv80,
    last_weight: *const AtlasDecIv80,
    out_pairs: *mut AtlasDecIv80,
) -> i32 {
    enclose::enclose_leaf(coeffs, derivs, coeff_weights, last_weight, out_pairs)
}
