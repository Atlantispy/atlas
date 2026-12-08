//! Resumable annular first-moments coroutine (`fast_limb_annular_first_moments`,
//! `_fast_rectangle_coordinate_jets`, `_fast_disk_first_moments`, `_limb_roots`,
//! `_limb_clamp_root`, `_limb_endpoint_root_positions`) matching `compiled_leaf_jets.py`.

use crate::abi::*;
use crate::arena::*;
use crate::jets;
use crate::limbs;

const PHASE_ENTRY: u8 = 0;
const PHASE_WAIT_ENTER: u8 = 1;
const PHASE_DISK_START: u8 = 2;
const PHASE_WAIT_TIGHTEN_WORK: u8 = 3;
const PHASE_DISK_BEGIN: u8 = 4;
const PHASE_EDGE_START: u8 = 5;
const PHASE_WAIT_EDGE_WORK: u8 = 6;
const PHASE_CHECK_DOT_I: u8 = 7;
const PHASE_CHECK_DOT_J: u8 = 8;
const PHASE_EMIT_BOX_OUTSIDE: u8 = 9;
const PHASE_WAIT_BOX_OUTSIDE: u8 = 10;
const PHASE_ROOTS: u8 = 11;
const PHASE_CLAMP_ROOTS: u8 = 12;
const PHASE_WAIT_BRANCH_WORK: u8 = 13;
const PHASE_ENDPOINT_POS: u8 = 14;
const PHASE_AFTER_CLAMP: u8 = 15;
const PHASE_COMPUTE_SEG_ENDPOINTS: u8 = 16;
const PHASE_LINE_INT_EDGE: u8 = 17;
const PHASE_LINE_INT_SEG: u8 = 18;
const PHASE_ARC: u8 = 19;
const PHASE_WAIT_EXIT: u8 = 20;
const PHASE_COMPUTE_DOT: u8 = 21;
const PHASE_COMPUTE_NORM: u8 = 22;

const DOT_CALLER_I: u8 = 0;
const DOT_CALLER_J: u8 = 1;
const DOT_CALLER_ROOTS: u8 = 2;
const DOT_CALLER_NORM: u8 = 3;

const NORM_CALLER_ARC_A: u8 = 0;
const NORM_CALLER_ARC_B: u8 = 1;

const ARC_CALLER_WHOLE_EDGE: u8 = 0;
const ARC_CALLER_PRE_ARC: u8 = 1;
const ARC_CALLER_POST_ARC: u8 = 2;

const WORK_DISK_EDGE: u32 = 128 * 13 * 13;
const WORK_DISK_BRANCH: u32 = 32 * 13 * 13;

const CLAMP_ZERO: u8 = 0;
const CLAMP_ONE: u8 = 1;
const CLAMP_INTERIOR: u8 = 2;

pub fn init_annular(hdr: &mut AtlasArenaHeader, poly_buf: u8, n_poly: u32) {
    let a = &mut hdr.ann;
    a.phase = PHASE_ENTRY;
    a.poly_buf = poly_buf;
    a.n_poly = n_poly;
    a.sub_step = 0;
    a.ran = 0;
    a.disk_idx = 0;
    a.rect_tag_count = 0;
}

#[inline]
fn load_vertex_into(
    mem: ArenaMem,
    poly_buf: u8,
    idx: u32,
    out_x: &mut AtlasJet80,
    out_y: &mut AtlasJet80,
) -> i32 {
    let Some(verts) = mem.poly_buf(poly_buf) else {
        return ATLAS_ERR_INVALID;
    };
    let v = verts[idx as usize];
    let (Some(x), Some(y)) = (mem.jet(v.x_slot), mem.jet(v.y_slot)) else {
        return ATLAS_ERR_INVALID;
    };
    *out_x = *x;
    *out_y = *y;
    ATLAS_OK
}

fn clamp_root_into(
    root: &AtlasJet80,
    out: &mut AtlasJet80,
    out_circle: &mut u8,
    out_cls: &mut u8,
) -> i32 {
    if jets::jet_is_zero(root) || limbs::iv_is_neg(&root.c[0]) {
        jets::jet_zero(out);
        *out_circle = 0;
        *out_cls = CLAMP_ZERO;
        return ATLAS_OK;
    }
    if jets::jet_equal(root, &AtlasJet80::ONE)
        || limbs::rec_cmp(&root.c[0].lo, &AtlasDec80Rec::ONE) > 0
    {
        *out = AtlasJet80::ONE;
        *out_circle = 0;
        *out_cls = CLAMP_ONE;
        return ATLAS_OK;
    }
    if limbs::iv_is_pos(&root.c[0]) && limbs::rec_cmp(&root.c[0].hi, &AtlasDec80Rec::ONE) < 0 {
        *out = *root;
        *out_circle = 1;
        *out_cls = CLAMP_INTERIOR;
        return ATLAS_OK;
    }
    ATLAS_BRANCH
}

#[inline]
fn classify_clamped_jet(j: &AtlasJet80) -> u8 {
    if jets::jet_is_zero(j) {
        CLAMP_ZERO
    } else if jets::jet_equal(j, &AtlasJet80::ONE) {
        CLAMP_ONE
    } else {
        CLAMP_INTERIOR
    }
}

fn start_arc_whole_edge(a: &mut AnnularFrame) {
    a.arc_ax = a.ax;
    a.arc_ay = a.ay;
    a.arc_bx = a.bx;
    a.arc_by = a.by;
    a.arc_ia = a.edge_idx;
    a.arc_ib = a.j_idx;
    a.arc_a_circle = 0;
    a.arc_b_circle = 0;
    a.arc_caller = ARC_CALLER_WHOLE_EDGE;
    a.sub_step = 0;
    a.phase = PHASE_ARC;
}

fn start_arc_pre(a: &mut AnnularFrame) {
    a.arc_ax = a.ax;
    a.arc_ay = a.ay;
    a.arc_bx = a.start_x;
    a.arc_by = a.start_y;
    a.arc_ia = a.edge_idx;
    a.arc_ib = a.i_start;
    a.arc_a_circle = 0;
    a.arc_b_circle = a.lo_c;
    a.arc_caller = ARC_CALLER_PRE_ARC;
    a.sub_step = 0;
    a.phase = PHASE_ARC;
}

fn start_arc_post(a: &mut AnnularFrame) {
    a.arc_ax = a.end_x;
    a.arc_ay = a.end_y;
    a.arc_bx = a.bx;
    a.arc_by = a.by;
    a.arc_ia = a.i_end;
    a.arc_ib = a.j_idx;
    a.arc_a_circle = a.hi_c;
    a.arc_b_circle = 0;
    a.arc_caller = ARC_CALLER_POST_ARC;
    a.sub_step = 0;
    a.phase = PHASE_ARC;
}

fn step_sq_norm_coord(
    fb: &mut FallbackState,
    coord_iv: &AtlasDecIv80,
    step: &mut u8,
    total: &mut AtlasDecIv80,
    left: &mut AtlasDecIv80,
    right: &mut AtlasDecIv80,
    tmp: &mut AtlasDecIv80,
    reply: &mut Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if *step == 0 {
        let lo_pair = AtlasDecIv80 {
            lo: coord_iv.lo,
            hi: coord_iv.lo,
        };
        let st = step_iv_mul(fb, &lo_pair, &lo_pair, left, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        *step = 1;
    }
    if *step == 1 {
        let hi_pair = AtlasDecIv80 {
            lo: coord_iv.hi,
            hi: coord_iv.hi,
        };
        let st = step_iv_mul(fb, &hi_pair, &hi_pair, right, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        *step = 2;
    }
    if *step == 2 {
        let (s0, s1) = limbs::iv_sgn_pair(coord_iv);
        if s0 <= 0 && s1 >= 0 {
            tmp.lo = AtlasDec80Rec::ZERO;
        } else {
            limbs::rec_min(&left.lo, &right.lo, &mut tmp.lo);
        }
        limbs::rec_max(&left.hi, &right.hi, &mut tmp.hi);
        let st = step_iv_add(fb, total, tmp, left, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        *total = *left;
        *step = 3;
    }
    ATLAS_OK
}

pub fn step_annular(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    loop {
        match hdr.ann.phase {
            PHASE_ENTRY => {
                let top_pos = (hdr.cfg.flags & ATLAS_CFG_TOP_R2_POS) != 0;
                let bot_pos = (hdr.cfg.flags & ATLAS_CFG_BOT_R2_POS) != 0;
                if hdr.ann.n_poly < 3 || (!top_pos && !bot_pos) {
                    jets::jet_zero(&mut hdr.ann.outer0);
                    jets::jet_zero(&mut hdr.ann.outer1);
                    jets::jet_zero(&mut hdr.ann.inner0);
                    jets::jet_zero(&mut hdr.ann.inner1);
                    return ATLAS_OK;
                }
                let n = hdr.ann.n_poly as usize;
                let Some(verts) = mem.poly_buf(hdr.ann.poly_buf) else {
                    return ATLAS_ERR_INVALID;
                };
                let mut tag_cnt: u32 = 0;
                if (hdr.cfg.flags & ATLAS_CFG_HAS_FIXED_RECT_COORDS) != 0 {
                    for i in 0..n {
                        let act = verts[i].active;
                        for word in 0..4 {
                            let mut w = act.w[word];
                            while w != 0 {
                                let k = (word as u32) * 64 + w.trailing_zeros();
                                w &= w - 1;
                                if k < hdr.cfg.num_edges {
                                    let f = hdr.cfg.edge_flags[k as usize];
                                    if (f & ATLAS_EDGE_IS_RECT) != 0 {
                                        let axis = (f & ATLAS_EDGE_RECT_AXIS_MASK)
                                            >> ATLAS_EDGE_RECT_AXIS_SHIFT;
                                        let end = (f & ATLAS_EDGE_RECT_END_MASK)
                                            >> ATLAS_EDGE_RECT_END_SHIFT;
                                        if axis < 2 && end < 2 {
                                            tag_cnt += 1;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                let flags = mem.ann_flags_mut();
                for i in 0..n {
                    flags[i] = 0;
                }
                hdr.ann.rect_tag_count = tag_cnt;
                clear_yield_req(out_req);
                out_req.yield_code = ATLAS_YIELD_CIRCULAR_ENTER;
                out_req.poly_count = hdr.ann.n_poly;
                out_req.aux_u32 = tag_cnt;
                hdr.ann.phase = PHASE_WAIT_ENTER;
                return ATLAS_YIELD_CIRCULAR_ENTER;
            }

            PHASE_WAIT_ENTER => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                if (hdr.cfg.flags & ATLAS_CFG_HAS_FIXED_RECT_COORDS) != 0
                    && hdr.ann.rect_tag_count > 0
                {
                    let n = hdr.ann.n_poly as usize;
                    for i in 0..n {
                        let Some(verts_r) = mem.poly_buf(hdr.ann.poly_buf) else {
                            return ATLAS_ERR_INVALID;
                        };
                        let act = verts_r[i].active;
                        for word in 0..4 {
                            let mut w = act.w[word];
                            while w != 0 {
                                let k = (word as u32) * 64 + w.trailing_zeros();
                                w &= w - 1;
                                if k < hdr.cfg.num_edges {
                                    let f = hdr.cfg.edge_flags[k as usize];
                                    if (f & ATLAS_EDGE_IS_RECT) != 0 {
                                        let axis = ((f & ATLAS_EDGE_RECT_AXIS_MASK)
                                            >> ATLAS_EDGE_RECT_AXIS_SHIFT)
                                            as usize;
                                        let end = ((f & ATLAS_EDGE_RECT_END_MASK)
                                            >> ATLAS_EDGE_RECT_END_SHIFT)
                                            as usize;
                                        if axis < 2 && end < 2 {
                                            let old_slot = {
                                                let Some(verts_r) = mem.poly_buf(hdr.ann.poly_buf)
                                                else {
                                                    return ATLAS_ERR_INVALID;
                                                };
                                                if axis == 0 {
                                                    verts_r[i].x_slot
                                                } else {
                                                    verts_r[i].y_slot
                                                }
                                            };
                                            let Some(cur_j) = mem.jet(old_slot) else {
                                                return ATLAS_ERR_INVALID;
                                            };
                                            jets::jet_intersect(
                                                cur_j,
                                                &hdr.cfg.rect_authority[axis][end],
                                                &mut hdr.ann.t0,
                                            );
                                            // Copy-on-write: never mutate shared saved_poly_buf slots in place.
                                            let dst_slot = if old_slot < hdr.clip.keep_pool_base {
                                                let s = match mem.alloc_jet(&mut hdr.counts) {
                                                    Ok(s) => s,
                                                    Err(e) => return e,
                                                };
                                                let Some(verts_w) =
                                                    mem.poly_buf_mut(hdr.ann.poly_buf)
                                                else {
                                                    return ATLAS_ERR_INVALID;
                                                };
                                                if axis == 0 {
                                                    verts_w[i].x_slot = s;
                                                } else {
                                                    verts_w[i].y_slot = s;
                                                }
                                                s
                                            } else {
                                                old_slot
                                            };
                                            let Some(dst_j) = mem.jet_mut(dst_slot) else {
                                                return ATLAS_ERR_INVALID;
                                            };
                                            *dst_j = hdr.ann.t0;
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
                hdr.ann.disk_idx = 0;
                hdr.ann.ran = 0;
                hdr.ann.phase = PHASE_DISK_START;
            }

            PHASE_DISK_START => {
                if hdr.ann.disk_idx >= 2 {
                    clear_yield_req(out_req);
                    out_req.yield_code = ATLAS_YIELD_CIRCULAR_EXIT;
                    hdr.ann.phase = PHASE_WAIT_EXIT;
                    return ATLAS_YIELD_CIRCULAR_EXIT;
                }
                let r2_pos = if hdr.ann.disk_idx == 0 {
                    (hdr.cfg.flags & ATLAS_CFG_TOP_R2_POS) != 0
                } else {
                    (hdr.cfg.flags & ATLAS_CFG_BOT_R2_POS) != 0
                };
                if !r2_pos {
                    if hdr.ann.disk_idx == 0 {
                        jets::jet_zero(&mut hdr.ann.outer0);
                        jets::jet_zero(&mut hdr.ann.outer1);
                    } else {
                        jets::jet_zero(&mut hdr.ann.inner0);
                        jets::jet_zero(&mut hdr.ann.inner1);
                    }
                    hdr.ann.disk_idx += 1;
                    continue;
                }
                if hdr.ann.ran != 0 && hdr.ann.rect_tag_count > 0 {
                    clear_yield_req(out_req);
                    out_req.yield_code = ATLAS_YIELD_DISK_TIGHTEN_WORK;
                    out_req.aux_u32 = hdr.ann.rect_tag_count * (2 * ATLAS_MI_N1 as u32);
                    out_req.aux_u32_b = hdr.ann.rect_tag_count;
                    hdr.ann.phase = PHASE_WAIT_TIGHTEN_WORK;
                    return ATLAS_YIELD_DISK_TIGHTEN_WORK;
                }
                hdr.ann.phase = PHASE_DISK_BEGIN;
            }

            PHASE_WAIT_TIGHTEN_WORK => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                hdr.ann.phase = PHASE_DISK_BEGIN;
            }

            PHASE_DISK_BEGIN => {
                let a = &mut hdr.ann;
                if a.ran != 0 {
                    let n = a.n_poly as usize;
                    let flags = mem.ann_flags_mut();
                    for i in 0..n {
                        flags[i] &= !ANN_PER_DISK_MASK;
                    }
                }
                a.ran = 1;
                if a.disk_idx == 0 {
                    a.r2_iv = hdr.cfg.top_r2_iv;
                    a.r2_third_iv = hdr.cfg.top_r2_third_iv;
                    a.radius_jet = hdr.cfg.top_radius_jet;
                } else {
                    a.r2_iv = hdr.cfg.bot_r2_iv;
                    a.r2_third_iv = hdr.cfg.bot_r2_third_iv;
                    a.radius_jet = hdr.cfg.bot_radius_jet;
                }
                make_constant_iv_jet(&a.r2_iv, &mut a.r2_jet);
                a.r2_third_is_one = u8::from(limbs::iv_equal(&a.r2_third_iv, &AtlasDecIv80::ONE));
                jets::jet_zero(&mut a.total0);
                jets::jet_zero(&mut a.total1);
                a.edge_idx = 0;
                a.phase = PHASE_EDGE_START;
            }

            PHASE_EDGE_START => {
                let a = &mut hdr.ann;
                if a.edge_idx >= a.n_poly {
                    if a.disk_idx == 0 {
                        a.outer0 = a.total0;
                        a.outer1 = a.total1;
                    } else {
                        a.inner0 = a.total0;
                        a.inner1 = a.total1;
                    }
                    a.disk_idx += 1;
                    a.phase = PHASE_DISK_START;
                    continue;
                }
                a.j_idx = (a.edge_idx + 1) % a.n_poly;
                clear_yield_req(out_req);
                out_req.yield_code = ATLAS_YIELD_DISK_EDGE_WORK;
                out_req.aux_u32 = WORK_DISK_EDGE;
                out_req.poly_index = a.edge_idx;
                out_req.poly_count = a.n_poly;
                a.phase = PHASE_WAIT_EDGE_WORK;
                return ATLAS_YIELD_DISK_EDGE_WORK;
            }

            PHASE_WAIT_EDGE_WORK => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                let a = &mut hdr.ann;
                let st_a = load_vertex_into(mem, a.poly_buf, a.edge_idx, &mut a.ax, &mut a.ay);
                if st_a != ATLAS_OK {
                    return st_a;
                }
                let st_b = load_vertex_into(mem, a.poly_buf, a.j_idx, &mut a.bx, &mut a.by);
                if st_b != ATLAS_OK {
                    return st_b;
                }
                if jets::jet_equal(&a.ax, &a.bx) && jets::jet_equal(&a.ay, &a.by) {
                    a.edge_idx += 1;
                    a.phase = PHASE_EDGE_START;
                    continue;
                }
                if (mem.ann_flags()[a.edge_idx as usize] & ANN_FLAG_DOT_READY) != 0 {
                    a.sub_step = 0;
                    a.phase = PHASE_CHECK_DOT_I;
                } else {
                    a.dot_target = a.edge_idx;
                    a.dot_caller = DOT_CALLER_I;
                    a.sub_step = 0;
                    a.phase = PHASE_COMPUTE_DOT;
                }
            }

            PHASE_CHECK_DOT_I => {
                let a = &mut hdr.ann;
                let dot_i_hi = mem.ann_jet_slice(mem.layout.ann_dots_off)[a.edge_idx as usize].c[0].hi;
                let mut le = false;
                let st = step_rec_le_r2(
                    &mut hdr.fb,
                    &dot_i_hi,
                    &a.r2_iv,
                    a.disk_idx as u32,
                    &mut le,
                    reply.take(),
                    out_req,
                );
                if st != ATLAS_OK {
                    return st;
                }
                if !le {
                    a.phase = PHASE_EMIT_BOX_OUTSIDE;
                } else if (mem.ann_flags()[a.j_idx as usize] & ANN_FLAG_DOT_READY) != 0 {
                    a.sub_step = 0;
                    a.phase = PHASE_CHECK_DOT_J;
                } else {
                    a.dot_target = a.j_idx;
                    a.dot_caller = DOT_CALLER_J;
                    a.sub_step = 0;
                    a.phase = PHASE_COMPUTE_DOT;
                }
            }

            PHASE_CHECK_DOT_J => {
                let a = &mut hdr.ann;
                let dot_j_hi = mem.ann_jet_slice(mem.layout.ann_dots_off)[a.j_idx as usize].c[0].hi;
                let mut le = false;
                let st = step_rec_le_r2(
                    &mut hdr.fb,
                    &dot_j_hi,
                    &a.r2_iv,
                    a.disk_idx as u32,
                    &mut le,
                    reply.take(),
                    out_req,
                );
                if st != ATLAS_OK {
                    return st;
                }
                if le {
                    a.start_x = a.ax;
                    a.start_y = a.ay;
                    a.end_x = a.bx;
                    a.end_y = a.by;
                    a.sub_step = 0;
                    a.phase = PHASE_LINE_INT_EDGE;
                } else {
                    a.phase = PHASE_EMIT_BOX_OUTSIDE;
                }
            }

            PHASE_EMIT_BOX_OUTSIDE => {
                let a = &mut hdr.ann;
                clear_yield_req(out_req);
                out_req.yield_code = ATLAS_YIELD_BOX_OUTSIDE;
                out_req.aux_u32 = a.disk_idx as u32;
                out_req.poly_index = a.edge_idx;
                out_req.poly_count = a.n_poly;
                out_req.jet_a = a.ax;
                out_req.jet_b = a.ay;
                out_req.jet_c = a.bx;
                out_req.jet_d = a.by;
                out_req.iv_a = a.r2_iv;
                a.phase = PHASE_WAIT_BOX_OUTSIDE;
                return ATLAS_YIELD_BOX_OUTSIDE;
            }

            PHASE_WAIT_BOX_OUTSIDE => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                let a = &mut hdr.ann;
                if rep.status == ATLAS_REPLY_BOOL_TRUE {
                    start_arc_whole_edge(a);
                } else if rep.status == ATLAS_REPLY_OK {
                    a.sub_step = 0;
                    a.phase = PHASE_ROOTS;
                } else {
                    return ATLAS_ERR_INVALID;
                }
            }

            PHASE_ROOTS => {
                let st = step_roots(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
            }

            PHASE_CLAMP_ROOTS => {
                let a = &mut hdr.ann;
                let st0 = clamp_root_into(&a.root0, &mut a.lo, &mut a.lo_c, &mut a.lo_cls);
                let st1 = if st0 == ATLAS_OK {
                    clamp_root_into(&a.root1, &mut a.hi, &mut a.hi_c, &mut a.hi_cls)
                } else {
                    st0
                };
                if st1 == ATLAS_OK {
                    a.phase = PHASE_AFTER_CLAMP;
                } else {
                    clear_yield_req(out_req);
                    out_req.yield_code = ATLAS_YIELD_DISK_EDGE_WORK;
                    out_req.aux_u32 = WORK_DISK_BRANCH;
                    out_req.poly_index = a.edge_idx;
                    out_req.poly_count = a.n_poly;
                    a.phase = PHASE_WAIT_BRANCH_WORK;
                    return ATLAS_YIELD_DISK_EDGE_WORK;
                }
            }

            PHASE_WAIT_BRANCH_WORK => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                hdr.ann.iv_t0 = AtlasDecIv80::ZERO;
                hdr.ann.sub_step = 2;
                hdr.ann.phase = PHASE_ENDPOINT_POS;
            }

            PHASE_ENDPOINT_POS => {
                let st = step_endpoint_positions(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
            }

            PHASE_AFTER_CLAMP => {
                let a = &mut hdr.ann;
                let equal = a.lo_cls == a.hi_cls
                    && (a.lo_cls != CLAMP_INTERIOR || jets::jet_equal(&a.lo, &a.hi));
                if equal {
                    start_arc_whole_edge(a);
                } else {
                    a.sub_step = 0;
                    a.phase = PHASE_COMPUTE_SEG_ENDPOINTS;
                }
            }

            PHASE_COMPUTE_SEG_ENDPOINTS => {
                let a = &mut hdr.ann;
                let idx = a.edge_idx as usize;
                let dx = &mem.ann_jet_slice(mem.layout.ann_edge_dx_off)[idx];
                let dy = &mem.ann_jet_slice(mem.layout.ann_edge_dy_off)[idx];
                if a.sub_step == 0 {
                    if a.lo_cls == CLAMP_ZERO {
                        a.start_x = a.ax;
                        a.start_y = a.ay;
                        a.i_start = a.edge_idx;
                        a.sub_step = 4;
                    } else if a.lo_cls == CLAMP_ONE {
                        a.start_x = a.bx;
                        a.start_y = a.by;
                        a.i_start = a.j_idx;
                        a.sub_step = 4;
                    } else {
                        a.i_start = u32::MAX;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &a.lo,
                            dx,
                            &mut a.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        a.sub_step = 1;
                    }
                }
                if a.sub_step == 1 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &a.ax,
                        &a.t0,
                        &mut a.start_x,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    a.sub_step = 2;
                }
                if a.sub_step == 2 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &a.lo,
                        dy,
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
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &a.ay,
                        &a.t0,
                        &mut a.start_y,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    a.sub_step = 4;
                }
                if a.sub_step == 4 {
                    if a.hi_cls == CLAMP_ZERO {
                        a.end_x = a.ax;
                        a.end_y = a.ay;
                        a.i_end = a.edge_idx;
                        a.sub_step = 8;
                    } else if a.hi_cls == CLAMP_ONE {
                        a.end_x = a.bx;
                        a.end_y = a.by;
                        a.i_end = a.j_idx;
                        a.sub_step = 8;
                    } else {
                        a.i_end = u32::MAX;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &a.hi,
                            dx,
                            &mut a.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        a.sub_step = 5;
                    }
                }
                if a.sub_step == 5 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &a.ax,
                        &a.t0,
                        &mut a.end_x,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    a.sub_step = 6;
                }
                if a.sub_step == 6 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &a.hi,
                        dy,
                        &mut a.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    a.sub_step = 7;
                }
                if a.sub_step == 7 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &a.ay,
                        &a.t0,
                        &mut a.end_y,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    a.sub_step = 8;
                }
                if a.sub_step == 8 {
                    if a.lo_cls != CLAMP_ZERO {
                        start_arc_pre(a);
                    } else {
                        a.sub_step = 0;
                        a.phase = PHASE_LINE_INT_SEG;
                    }
                }
            }

            PHASE_LINE_INT_EDGE | PHASE_LINE_INT_SEG => {
                let is_edge = hdr.ann.phase == PHASE_LINE_INT_EDGE;
                let st = step_line_int(hdr, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
                let a = &mut hdr.ann;
                if is_edge || a.hi_cls == CLAMP_ONE {
                    a.edge_idx += 1;
                    a.phase = PHASE_EDGE_START;
                } else {
                    start_arc_post(a);
                }
            }

            PHASE_ARC => {
                let st = step_arc(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
                let a = &mut hdr.ann;
                if a.phase == PHASE_ARC {
                    match a.arc_caller {
                        ARC_CALLER_PRE_ARC => {
                            a.sub_step = 0;
                            a.phase = PHASE_LINE_INT_SEG;
                        }
                        _ => {
                            a.edge_idx += 1;
                            a.phase = PHASE_EDGE_START;
                        }
                    }
                }
            }

            PHASE_COMPUTE_DOT => {
                let st = step_compute_dot(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
            }

            PHASE_COMPUTE_NORM => {
                let st = step_compute_norm(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
            }

            PHASE_WAIT_EXIT => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                return ATLAS_OK;
            }

            _ => return ATLAS_ERR_INVALID,
        }
    }
}

fn step_compute_dot(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    let target = a.dot_target;
    let Some(verts) = mem.poly_buf(a.poly_buf) else {
        return ATLAS_ERR_INVALID;
    };
    let v = verts[target as usize];
    let (Some(vx), Some(vy)) = (mem.jet(v.x_slot), mem.jet(v.y_slot)) else {
        return ATLAS_ERR_INVALID;
    };
    if a.sub_step == 0 {
        let st = step_jet_mul(&mut hdr.fb, vx, vx, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 1;
    }
    if a.sub_step == 1 {
        let st = step_jet_mul(&mut hdr.fb, vy, vy, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 2;
    }
    if a.sub_step == 2 {
        let st = step_jet_add(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_dots_off)[target as usize] = a.t2;
        mem.ann_flags_mut()[target as usize] |= ANN_FLAG_DOT_READY;
        a.sub_step = 0;
        match a.dot_caller {
            DOT_CALLER_I => a.phase = PHASE_CHECK_DOT_I,
            DOT_CALLER_J => a.phase = PHASE_CHECK_DOT_J,
            DOT_CALLER_ROOTS => {
                a.sub_step = 20;
                a.phase = PHASE_ROOTS;
            }
            DOT_CALLER_NORM => {
                a.sub_step = 1;
                a.phase = PHASE_COMPUTE_NORM;
            }
            _ => return ATLAS_ERR_INVALID,
        }
    }
    ATLAS_OK
}

fn step_compute_norm(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    let target = a.norm_target;
    if a.sub_step == 0 {
        if (mem.ann_flags()[target as usize] & ANN_FLAG_DOT_READY) == 0 {
            a.dot_target = target;
            a.dot_caller = DOT_CALLER_NORM;
            a.sub_step = 0;
            a.phase = PHASE_COMPUTE_DOT;
            return ATLAS_OK;
        }
        a.sub_step = 1;
    }
    if a.sub_step == 1 {
        let dot_val = &mem.ann_jet_slice(mem.layout.ann_dots_off)[target as usize];
        let st = step_jet_sqrt(&mut hdr.fb, dot_val, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_norms_off)[target as usize] = a.t0;
        mem.ann_flags_mut()[target as usize] |= ANN_FLAG_NORM_READY;
        a.phase = PHASE_ARC;
        a.sub_step = if a.norm_caller == NORM_CALLER_ARC_A { 2 } else { 6 };
    }
    ATLAS_OK
}

fn step_roots(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    let idx = a.edge_idx as usize;
    let flags_val = mem.ann_flags()[idx];
    let stage = (flags_val & ANN_FLAG_EDGE_STAGE_MASK) >> ANN_FLAG_EDGE_STAGE_SHIFT;

    if a.sub_step < 5 && stage >= 1 {
        a.sub_step = 5;
    }
    if a.sub_step == 0 {
        let st = step_jet_sub(&mut hdr.fb, &a.bx, &a.ax, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_edge_dx_off)[idx] = a.t0;
        a.sub_step = 1;
    }
    if a.sub_step == 1 {
        let st = step_jet_sub(&mut hdr.fb, &a.by, &a.ay, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_edge_dy_off)[idx] = a.t0;
        a.sub_step = 2;
    }
    if a.sub_step == 2 {
        let dx = &mem.ann_jet_slice(mem.layout.ann_edge_dx_off)[idx];
        let st = step_jet_mul(&mut hdr.fb, dx, dx, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 3;
    }
    if a.sub_step == 3 {
        let dy = &mem.ann_jet_slice(mem.layout.ann_edge_dy_off)[idx];
        let st = step_jet_mul(&mut hdr.fb, dy, dy, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 4;
    }
    if a.sub_step == 4 {
        let st = step_jet_add(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_edge_a_off)[idx] = a.t2;
        let f = &mut mem.ann_flags_mut()[idx];
        *f = (*f & !ANN_FLAG_EDGE_STAGE_MASK) | (1 << ANN_FLAG_EDGE_STAGE_SHIFT);
        a.sub_step = 5;
    }

    if a.sub_step == 5 {
        let edge_a = &mem.ann_jet_slice(mem.layout.ann_edge_a_off)[idx];
        if jets::jet_is_zero(edge_a) {
            start_arc_whole_edge(a);
            return ATLAS_OK;
        }
        if !limbs::iv_is_pos(&edge_a.c[0]) {
            return ATLAS_BRANCH;
        }
        let st_now = (mem.ann_flags()[idx] & ANN_FLAG_EDGE_STAGE_MASK) >> ANN_FLAG_EDGE_STAGE_SHIFT;
        if st_now == 1 {
            a.sub_step = 6;
        } else {
            a.sub_step = 10;
        }
    }

    if a.sub_step == 6 {
        let dx = &mem.ann_jet_slice(mem.layout.ann_edge_dx_off)[idx];
        let st = step_jet_mul(&mut hdr.fb, &a.ax, dx, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 7;
    }
    if a.sub_step == 7 {
        let dy = &mem.ann_jet_slice(mem.layout.ann_edge_dy_off)[idx];
        let st = step_jet_mul(&mut hdr.fb, &a.ay, dy, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 8;
    }
    if a.sub_step == 8 {
        let st = step_jet_add(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 9;
    }
    if a.sub_step == 9 {
        let st = step_jet_scale_iv(
            &mut hdr.fb,
            &a.t2,
            &AtlasDecIv80::TWO,
            &mut a.t3,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_edge_b_off)[idx] = a.t3;
        let f = &mut mem.ann_flags_mut()[idx];
        *f = (*f & !ANN_FLAG_EDGE_STAGE_MASK) | (2 << ANN_FLAG_EDGE_STAGE_SHIFT);
        a.sub_step = 10;
    }

    if a.sub_step == 10 {
        if (mem.ann_flags()[idx] & ANN_FLAG_DOT_MINUS_R2_READY) == 0 {
            let dot_i = &mem.ann_jet_slice(mem.layout.ann_dots_off)[idx];
            let st = step_jet_sub(
                &mut hdr.fb,
                dot_i,
                &a.r2_jet,
                &mut a.t4,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
            mem.ann_jet_slice_mut(mem.layout.ann_dot_minus_r2_off)[idx] = a.t4;
            let mut bits = ANN_FLAG_DOT_MINUS_R2_READY;
            if jets::jet_is_zero(&a.t4) {
                bits |= ANN_FLAG_DOT_EQ_R2;
            }
            mem.ann_flags_mut()[idx] |= bits;
        }
        a.sub_step = 11;
    }
    if a.sub_step == 11 {
        if (mem.ann_flags()[idx] & ANN_FLAG_BB_READY) == 0 {
            let edge_b = &mem.ann_jet_slice(mem.layout.ann_edge_b_off)[idx];
            let st = step_jet_mul(
                &mut hdr.fb,
                edge_b,
                edge_b,
                &mut a.t3,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
            mem.ann_jet_slice_mut(mem.layout.ann_edge_bb_off)[idx] = a.t3;
            mem.ann_flags_mut()[idx] |= ANN_FLAG_BB_READY;
        }
        a.sub_step = 12;
    }
    if a.sub_step == 12 {
        let edge_a = &mem.ann_jet_slice(mem.layout.ann_edge_a_off)[idx];
        let c_val = &mem.ann_jet_slice(mem.layout.ann_dot_minus_r2_off)[idx];
        let st = step_jet_mul(&mut hdr.fb, edge_a, c_val, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 13;
    }
    if a.sub_step == 13 {
        let st = step_jet_scale_iv(
            &mut hdr.fb,
            &a.t0,
            &AtlasDecIv80::FOUR,
            &mut a.t1,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 14;
    }
    if a.sub_step == 14 {
        let bb = &mem.ann_jet_slice(mem.layout.ann_edge_bb_off)[idx];
        let st = step_jet_sub(&mut hdr.fb, bb, &a.t1, &mut a.t5, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        // `a.t5` holds `D_val`.
        a.sub_step = 15;
    }
    if a.sub_step == 15 {
        if jets::jet_is_zero(&a.t5) || limbs::iv_is_neg(&a.t5.c[0]) {
            start_arc_whole_edge(a);
            return ATLAS_OK;
        }
        if !limbs::iv_is_pos(&a.t5.c[0]) {
            return ATLAS_BRANCH;
        }
        if (mem.ann_flags()[idx] & ANN_FLAG_DOT_EQ_R2) != 0 {
            a.sub_step = 16;
        } else {
            a.sub_step = 19;
        }
    }

    // `C_val == 0` branch
    if a.sub_step == 16 {
        if (mem.ann_flags()[idx] & ANN_FLAG_NEG_B_READY) == 0 {
            let edge_b = &mem.ann_jet_slice(mem.layout.ann_edge_b_off)[idx];
            let neg_b_dst = &mut mem.ann_jet_slice_mut(mem.layout.ann_edge_neg_b_off)[idx];
            let st = jets::jet_neg(edge_b, neg_b_dst);
            if st != ATLAS_OK {
                return st;
            }
            mem.ann_flags_mut()[idx] |= ANN_FLAG_NEG_B_READY;
        }
        a.sub_step = 17;
    }
    if a.sub_step == 17 {
        let neg_b = &mem.ann_jet_slice(mem.layout.ann_edge_neg_b_off)[idx];
        let edge_a = &mem.ann_jet_slice(mem.layout.ann_edge_a_off)[idx];
        let st = step_jet_div(&mut hdr.fb, neg_b, edge_a, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 18;
    }
    if a.sub_step == 18 {
        if jets::jet_is_zero(&a.t1) || limbs::iv_is_pos(&a.t1.c[0]) {
            jets::jet_zero(&mut a.root0);
            a.root1 = a.t1;
        } else if limbs::iv_is_neg(&a.t1.c[0]) {
            a.root0 = a.t1;
            jets::jet_zero(&mut a.root1);
        } else {
            return ATLAS_BRANCH;
        }
        a.phase = PHASE_CLAMP_ROOTS;
        return ATLAS_OK;
    }

    // Check `dot(j) - r2 == 0`
    if a.sub_step == 19 {
        let j = a.j_idx as usize;
        let jf = mem.ann_flags()[j];
        if (jf & ANN_FLAG_DOT_MINUS_R2_READY) != 0 {
            a.sub_step = if (jf & ANN_FLAG_DOT_EQ_R2) != 0 { 21 } else { 24 };
        } else if (jf & ANN_FLAG_DOT_READY) == 0 {
            a.dot_target = a.j_idx;
            a.dot_caller = DOT_CALLER_ROOTS;
            a.sub_step = 0;
            a.phase = PHASE_COMPUTE_DOT;
            return ATLAS_OK;
        } else {
            a.sub_step = 20;
        }
    }
    if a.sub_step == 20 {
        let j = a.j_idx as usize;
        let dot_j = &mem.ann_jet_slice(mem.layout.ann_dots_off)[j];
        let st = step_jet_sub(
            &mut hdr.fb,
            dot_j,
            &a.r2_jet,
            &mut a.t1,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        mem.ann_jet_slice_mut(mem.layout.ann_dot_minus_r2_off)[j] = a.t1;
        let is_eq = jets::jet_is_zero(&a.t1);
        let mut bits = ANN_FLAG_DOT_MINUS_R2_READY;
        if is_eq {
            bits |= ANN_FLAG_DOT_EQ_R2;
        }
        mem.ann_flags_mut()[j] |= bits;
        a.sub_step = if is_eq { 21 } else { 24 };
    }
    if a.sub_step == 21 {
        let c_val = &mem.ann_jet_slice(mem.layout.ann_dot_minus_r2_off)[idx];
        let edge_a = &mem.ann_jet_slice(mem.layout.ann_edge_a_off)[idx];
        let st = step_jet_div(&mut hdr.fb, c_val, edge_a, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 22;
    }
    if a.sub_step == 22 {
        let st = step_jet_sub(
            &mut hdr.fb,
            &a.t1,
            &AtlasJet80::ONE,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        if jets::jet_is_zero(&a.t0) || limbs::iv_is_pos(&a.t0.c[0]) {
            a.root0 = AtlasJet80::ONE;
            a.root1 = a.t1;
        } else if limbs::iv_is_neg(&a.t0.c[0]) {
            a.root0 = a.t1;
            a.root1 = AtlasJet80::ONE;
        } else {
            return ATLAS_BRANCH;
        }
        a.phase = PHASE_CLAMP_ROOTS;
        return ATLAS_OK;
    }

    // General quadratic roots: `(-B - sqrt(D)) / (2A)` and `(-B + sqrt(D)) / (2A)`
    if a.sub_step == 24 {
        let st = step_jet_sqrt(&mut hdr.fb, &a.t5, &mut a.t3, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 25;
    }
    if a.sub_step == 25 {
        if (mem.ann_flags()[idx] & ANN_FLAG_TWO_A_READY) == 0 {
            let edge_a = &mem.ann_jet_slice(mem.layout.ann_edge_a_off)[idx];
            let st = step_jet_scale_iv(
                &mut hdr.fb,
                edge_a,
                &AtlasDecIv80::TWO,
                &mut a.t4,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
            mem.ann_jet_slice_mut(mem.layout.ann_edge_two_a_off)[idx] = a.t4;
            mem.ann_flags_mut()[idx] |= ANN_FLAG_TWO_A_READY;
        }
        a.sub_step = 26;
    }
    if a.sub_step == 26 {
        if (mem.ann_flags()[idx] & ANN_FLAG_NEG_B_READY) == 0 {
            let edge_b = &mem.ann_jet_slice(mem.layout.ann_edge_b_off)[idx];
            let neg_b_dst = &mut mem.ann_jet_slice_mut(mem.layout.ann_edge_neg_b_off)[idx];
            let st = jets::jet_neg(edge_b, neg_b_dst);
            if st != ATLAS_OK {
                return st;
            }
            mem.ann_flags_mut()[idx] |= ANN_FLAG_NEG_B_READY;
        }
        a.sub_step = 27;
    }
    if a.sub_step == 27 {
        let neg_b = &mem.ann_jet_slice(mem.layout.ann_edge_neg_b_off)[idx];
        let st = step_jet_sub(&mut hdr.fb, neg_b, &a.t3, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 28;
    }
    if a.sub_step == 28 {
        let two_a = &mem.ann_jet_slice(mem.layout.ann_edge_two_a_off)[idx];
        let st = step_jet_div(&mut hdr.fb, &a.t0, two_a, &mut a.root0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 29;
    }
    if a.sub_step == 29 {
        let neg_b = &mem.ann_jet_slice(mem.layout.ann_edge_neg_b_off)[idx];
        let st = step_jet_add(&mut hdr.fb, neg_b, &a.t3, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 30;
    }
    if a.sub_step == 30 {
        let two_a = &mem.ann_jet_slice(mem.layout.ann_edge_two_a_off)[idx];
        let st = step_jet_div(&mut hdr.fb, &a.t0, two_a, &mut a.root1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.phase = PHASE_CLAMP_ROOTS;
    }
    ATLAS_OK
}

fn step_endpoint_positions(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    let idx = a.edge_idx as usize;
    if (2..=4).contains(&a.sub_step) {
        let mut s = a.sub_step - 2;
        let coord = mem.ann_jet_slice(mem.layout.ann_edge_dx_off)[idx].c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 2;
        if st != ATLAS_OK {
            return st;
        }
    }
    if (5..=7).contains(&a.sub_step) {
        let mut s = a.sub_step - 5;
        let coord = mem.ann_jet_slice(mem.layout.ann_edge_dy_off)[idx].c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 5;
        if st != ATLAS_OK {
            return st;
        }
    }
    if a.sub_step == 8 {
        if !limbs::iv_is_pos(&a.iv_t0) {
            return ATLAS_BRANCH;
        }
        a.iv_t0 = AtlasDecIv80::ZERO;
        a.sub_step = 9;
    }
    if (9..=11).contains(&a.sub_step) {
        let mut s = a.sub_step - 9;
        let coord = a.ax.c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 9;
        if st != ATLAS_OK {
            return st;
        }
    }
    if (12..=14).contains(&a.sub_step) {
        let mut s = a.sub_step - 12;
        let coord = a.ay.c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 12;
        if st != ATLAS_OK {
            return st;
        }
    }
    if a.sub_step == 15 {
        let st = step_iv_sub(
            &mut hdr.fb,
            &a.iv_t0,
            &a.r2_iv,
            &mut a.iv_t4,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        // `a.iv_t4` holds `start`; reset `a.iv_t0` for norm(b).
        a.iv_t0 = AtlasDecIv80::ZERO;
        a.sub_step = 16;
    }
    if (16..=18).contains(&a.sub_step) {
        let mut s = a.sub_step - 16;
        let coord = a.bx.c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 16;
        if st != ATLAS_OK {
            return st;
        }
    }
    if (19..=21).contains(&a.sub_step) {
        let mut s = a.sub_step - 19;
        let coord = a.by.c[0];
        let st = step_sq_norm_coord(
            &mut hdr.fb,
            &coord,
            &mut s,
            &mut a.iv_t0,
            &mut a.iv_t1,
            &mut a.iv_t2,
            &mut a.iv_t3,
            &mut reply,
            out_req,
        );
        a.sub_step = s + 19;
        if st != ATLAS_OK {
            return st;
        }
    }
    if a.sub_step == 22 {
        let st = step_iv_sub(
            &mut hdr.fb,
            &a.iv_t0,
            &a.r2_iv,
            &mut a.iv_t3,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        // `a.iv_t4` = `start`, `a.iv_t3` = `end`.
        let interior = if limbs::iv_is_neg(&a.iv_t4) && limbs::rec_sgn(&a.iv_t3.lo) >= 0 {
            1u8
        } else if limbs::rec_sgn(&a.iv_t4.lo) >= 0 && limbs::iv_is_neg(&a.iv_t3) {
            0u8
        } else {
            return ATLAS_BRANCH;
        };
        if interior == 1 {
            jets::jet_zero(&mut a.lo);
            a.lo_c = 0;
            a.lo_cls = CLAMP_ZERO;
            a.hi = a.root1;
            let mut max_lo = AtlasDec80Rec::ZERO;
            let mut min_hi = AtlasDec80Rec::ZERO;
            limbs::rec_max(&a.hi.c[0].lo, &AtlasDec80Rec::ZERO, &mut max_lo);
            limbs::rec_min(&a.hi.c[0].hi, &AtlasDec80Rec::ONE, &mut min_hi);
            a.hi.c[0].lo = max_lo;
            a.hi.c[0].hi = min_hi;
            a.hi_c = 1;
            a.hi_cls = classify_clamped_jet(&a.hi);
        } else {
            a.lo = a.root0;
            let mut max_lo = AtlasDec80Rec::ZERO;
            let mut min_hi = AtlasDec80Rec::ZERO;
            limbs::rec_max(&a.lo.c[0].lo, &AtlasDec80Rec::ZERO, &mut max_lo);
            limbs::rec_min(&a.lo.c[0].hi, &AtlasDec80Rec::ONE, &mut min_hi);
            a.lo.c[0].lo = max_lo;
            a.lo.c[0].hi = min_hi;
            a.lo_c = 1;
            a.lo_cls = classify_clamped_jet(&a.lo);
            a.hi = AtlasJet80::ONE;
            a.hi_c = 0;
            a.hi_cls = CLAMP_ONE;
        }
        a.phase = PHASE_AFTER_CLAMP;
    }
    ATLAS_OK
}

fn step_line_int(
    hdr: &mut AtlasArenaHeader,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    if a.sub_step == 0 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.start_x,
            &a.end_y,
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
            &a.start_y,
            &a.end_x,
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
        let st = step_jet_sub(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        // `a.t2` holds `cross`.
        a.sub_step = 3;
    }
    if a.sub_step == 3 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.start_x,
            &a.end_x,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 4;
    }
    if a.sub_step == 4 {
        let st = step_jet_mul(&mut hdr.fb, &a.t2, &a.t0, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 5;
    }
    if a.sub_step == 5 {
        let st = step_jet_scale_iv(
            &mut hdr.fb,
            &a.t1,
            &hdr.cfg.one_sixth_iv,
            &mut a.t3,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 6;
    }
    if a.sub_step == 6 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.total0,
            &a.t3,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.total0 = a.t0;
        a.sub_step = 7;
    }
    if a.sub_step == 7 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.start_y,
            &a.end_y,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 8;
    }
    if a.sub_step == 8 {
        let st = step_jet_mul(&mut hdr.fb, &a.t2, &a.t0, &mut a.t1, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 9;
    }
    if a.sub_step == 9 {
        let st = step_jet_scale_iv(
            &mut hdr.fb,
            &a.t1,
            &hdr.cfg.one_sixth_iv,
            &mut a.t3,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 10;
    }
    if a.sub_step == 10 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.total1,
            &a.t3,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.total1 = a.t0;
        a.sub_step = 0;
    }
    ATLAS_OK
}

fn step_arc(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    let a = &mut hdr.ann;
    // Project `a`
    if a.sub_step == 0 {
        if a.arc_a_circle != 0 {
            a.sub_step = 4;
        } else if a.arc_ia != u32::MAX {
            let ia = a.arc_ia as usize;
            let flags = mem.ann_flags()[ia];
            if (flags & ANN_FLAG_PROJ_READY) != 0 {
                a.arc_ax = mem.ann_jet_slice(mem.layout.ann_proj_x_off)[ia];
                a.arc_ay = mem.ann_jet_slice(mem.layout.ann_proj_y_off)[ia];
                a.sub_step = 4;
            } else if (flags & ANN_FLAG_NORM_READY) != 0 {
                a.sub_step = 2;
            } else {
                a.norm_target = a.arc_ia;
                a.norm_caller = NORM_CALLER_ARC_A;
                a.sub_step = 0;
                a.phase = PHASE_COMPUTE_NORM;
                return ATLAS_OK;
            }
        } else {
            let st = step_jet_mul(
                &mut hdr.fb,
                &a.arc_ax,
                &a.arc_ax,
                &mut a.t0,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
            a.sub_step = 1;
        }
    }
    if a.sub_step == 1 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.arc_ay,
            &a.arc_ay,
            &mut a.t1,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 100;
    }
    if a.sub_step == 100 {
        let st = step_jet_add(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 101;
    }
    if a.sub_step == 101 {
        let st = step_jet_sqrt(&mut hdr.fb, &a.t2, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 2;
    }
    if a.sub_step == 2 {
        let norm_a = if a.arc_ia != u32::MAX {
            &mem.ann_jet_slice(mem.layout.ann_norms_off)[a.arc_ia as usize]
        } else {
            &a.t0
        };
        let st = step_jet_div(
            &mut hdr.fb,
            &a.radius_jet,
            norm_a,
            &mut a.t2,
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
            &a.arc_ax,
            &a.t2,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.arc_ax = a.t0;
        a.sub_step = 102;
    }
    if a.sub_step == 102 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.arc_ay,
            &a.t2,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.arc_ay = a.t0;
        if a.arc_ia != u32::MAX {
            let ia = a.arc_ia as usize;
            mem.ann_jet_slice_mut(mem.layout.ann_proj_x_off)[ia] = a.arc_ax;
            mem.ann_jet_slice_mut(mem.layout.ann_proj_y_off)[ia] = a.arc_ay;
            mem.ann_flags_mut()[ia] |= ANN_FLAG_PROJ_READY;
        }
        a.sub_step = 4;
    }

    // Project `b`
    if a.sub_step == 4 {
        if a.arc_b_circle != 0 {
            a.sub_step = 8;
        } else if a.arc_ib != u32::MAX {
            let ib = a.arc_ib as usize;
            let flags = mem.ann_flags()[ib];
            if (flags & ANN_FLAG_PROJ_READY) != 0 {
                a.arc_bx = mem.ann_jet_slice(mem.layout.ann_proj_x_off)[ib];
                a.arc_by = mem.ann_jet_slice(mem.layout.ann_proj_y_off)[ib];
                a.sub_step = 8;
            } else if (flags & ANN_FLAG_NORM_READY) != 0 {
                a.sub_step = 6;
            } else {
                a.norm_target = a.arc_ib;
                a.norm_caller = NORM_CALLER_ARC_B;
                a.sub_step = 0;
                a.phase = PHASE_COMPUTE_NORM;
                return ATLAS_OK;
            }
        } else {
            let st = step_jet_mul(
                &mut hdr.fb,
                &a.arc_bx,
                &a.arc_bx,
                &mut a.t0,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
            a.sub_step = 5;
        }
    }
    if a.sub_step == 5 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.arc_by,
            &a.arc_by,
            &mut a.t1,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 103;
    }
    if a.sub_step == 103 {
        let st = step_jet_add(&mut hdr.fb, &a.t0, &a.t1, &mut a.t2, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 104;
    }
    if a.sub_step == 104 {
        let st = step_jet_sqrt(&mut hdr.fb, &a.t2, &mut a.t0, reply.take(), out_req);
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 6;
    }
    if a.sub_step == 6 {
        let norm_b = if a.arc_ib != u32::MAX {
            &mem.ann_jet_slice(mem.layout.ann_norms_off)[a.arc_ib as usize]
        } else {
            &a.t0
        };
        let st = step_jet_div(
            &mut hdr.fb,
            &a.radius_jet,
            norm_b,
            &mut a.t2,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 7;
    }
    if a.sub_step == 7 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.arc_bx,
            &a.t2,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.arc_bx = a.t0;
        a.sub_step = 105;
    }
    if a.sub_step == 105 {
        let st = step_jet_mul(
            &mut hdr.fb,
            &a.arc_by,
            &a.t2,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.arc_by = a.t0;
        if a.arc_ib != u32::MAX {
            let ib = a.arc_ib as usize;
            mem.ann_jet_slice_mut(mem.layout.ann_proj_x_off)[ib] = a.arc_bx;
            mem.ann_jet_slice_mut(mem.layout.ann_proj_y_off)[ib] = a.arc_by;
            mem.ann_flags_mut()[ib] |= ANN_FLAG_PROJ_READY;
        }
        a.sub_step = 8;
    }

    // Accumulate `(by - ay) * r2_third` and `(ax - bx) * r2_third`
    if a.sub_step == 8 {
        let st = step_jet_sub(
            &mut hdr.fb,
            &a.arc_by,
            &a.arc_ay,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 9;
    }
    if a.sub_step == 9 {
        if a.r2_third_is_one != 0 {
            a.t1 = a.t0;
        } else {
            let st = step_jet_scale_iv(
                &mut hdr.fb,
                &a.t0,
                &a.r2_third_iv,
                &mut a.t1,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
        }
        a.sub_step = 10;
    }
    if a.sub_step == 10 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.total0,
            &a.t1,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.total0 = a.t0;
        a.sub_step = 11;
    }
    if a.sub_step == 11 {
        let st = step_jet_sub(
            &mut hdr.fb,
            &a.arc_ax,
            &a.arc_bx,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.sub_step = 12;
    }
    if a.sub_step == 12 {
        if a.r2_third_is_one != 0 {
            a.t1 = a.t0;
        } else {
            let st = step_jet_scale_iv(
                &mut hdr.fb,
                &a.t0,
                &a.r2_third_iv,
                &mut a.t1,
                reply.take(),
                out_req,
            );
            if st != ATLAS_OK {
                return st;
            }
        }
        a.sub_step = 13;
    }
    if a.sub_step == 13 {
        let st = step_jet_add(
            &mut hdr.fb,
            &a.total1,
            &a.t1,
            &mut a.t0,
            reply.take(),
            out_req,
        );
        if st != ATLAS_OK {
            return st;
        }
        a.total1 = a.t0;
        a.sub_step = 0;
    }
    ATLAS_OK
}
