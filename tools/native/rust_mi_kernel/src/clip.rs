//! Resumable polygon clipping coroutine (`_fast_clip`, `eval_line`, `guard`,
//! `contains`, `_fast_active_intersection`) matching `compiled_leaf_jets.py`.

use crate::abi::*;
use crate::arena::*;
use crate::jets;
use crate::limbs;

const PHASE_NEED_TARGET_LINE: u8 = 0;
const PHASE_WAIT_LINE_REPLY: u8 = 1;
const PHASE_RESOLVE_FLOW_NEG: u8 = 2;
const PHASE_INIT_LOOP: u8 = 3;
const PHASE_VALUE_START: u8 = 4;
const PHASE_VALUE_AFTER_CONTAINS: u8 = 5;
const PHASE_EVAL_LINE: u8 = 6;
const PHASE_REARRANGE_START: u8 = 7;
const PHASE_WAIT_REARRANGE: u8 = 8;
const PHASE_GUARD_START: u8 = 9;
const PHASE_WAIT_FACE_RAY_SIGN: u8 = 10;
const PHASE_GUARD_PASS2: u8 = 11;
const PHASE_WAIT_ZERO_START: u8 = 12;
const PHASE_WAIT_GUARD_DEC: u8 = 13;
const PHASE_INSIDE: u8 = 14;
const PHASE_TRANSITION: u8 = 15;
const PHASE_WAIT_WORLD_CROSSING: u8 = 16;
const PHASE_ACTIVE_IX: u8 = 17;
const PHASE_INTERP: u8 = 18;
const PHASE_PUSH_CROSSING: u8 = 19;
const PHASE_PUSH_CUR: u8 = 20;
const PHASE_POST_CONTAINS_PUSH: u8 = 21;
const PHASE_NEXT_VERT: u8 = 22;
const PHASE_CONTAINS_STEP: u8 = 23;
const PHASE_PULL_NORMAL: u8 = 24;

const LINE_CALLER_TARGET: u8 = 0;
const LINE_CALLER_CONTAINS_RAY: u8 = 1;
const LINE_CALLER_CONTAINS_HOMOG: u8 = 2;
const LINE_CALLER_ACTIVE_IX: u8 = 3;

const CONTAINS_CALLER_VALUE: u8 = 0;
const CONTAINS_CALLER_POST_INSIDE: u8 = 1;

#[inline]
fn is_cut_edge(cfg: &AtlasLeafConfig, id: u32) -> bool {
    if id >= cfg.num_edges || id == cfg.origin_bit {
        return false;
    }
    if (cfg.edge_flags[id as usize] & (ATLAS_EDGE_IS_VOXEL | ATLAS_EDGE_IS_RECT)) != 0 {
        return false;
    }
    if id == cfg.flow_neg_edge || id == cfg.flow_pos_edge {
        return false;
    }
    if cfg.num_clip_edges >= 2 && (id == cfg.clip_edge_ids[0] || id == cfg.clip_edge_ids[1]) {
        return false;
    }
    true
}

#[inline]
fn line_caller_return_phase(caller: u8) -> u8 {
    match caller {
        LINE_CALLER_TARGET => PHASE_INIT_LOOP,
        LINE_CALLER_CONTAINS_RAY | LINE_CALLER_CONTAINS_HOMOG => PHASE_CONTAINS_STEP,
        _ => PHASE_ACTIVE_IX,
    }
}

pub fn init_clip(
    hdr: &mut AtlasArenaHeader,
    edge_id: u32,
    in_buf: u8,
    out_buf: u8,
    in_len: u32,
    keep_pool_base: u32,
) {
    let c = &mut hdr.clip;
    c.phase = PHASE_NEED_TARGET_LINE;
    c.edge_id = edge_id;
    c.in_buf = in_buf;
    c.out_buf = out_buf;
    c.in_len = in_len;
    c.out_len = 0;
    c.keep_pool_base = keep_pool_base;
    c.eval_step = 0;
    c.guard_step = 0;
    c.contains_step = 0;
    c.ix_step = 0;
    c.interp_step = 0;
    c.pull_neg = 0;
    c.pull_has_off = 0;
    c.pull_step = 0;
    c.pull_save_wn = 0;
    c.guard_sign_val = 0;
    c.old_is_z = 2;
    c.cur_is_z = 2;
}

#[inline]
fn publish_world_normal(
    counts: &mut ArenaCounts,
    cfg: &AtlasLeafConfig,
    mem: ArenaMem,
    eid: u32,
    pull_n: &[AtlasJet80; 3],
    pull_save_wn: u8,
) -> i32 {
    if pull_save_wn != 0 && (cfg.edge_flags[eid as usize] & ATLAS_EDGE_HAS_MOVING_CUT) != 0 {
        let slot = cfg.moving_cut_slot[eid as usize];
        let Some(wn_dst) = mem.world_normal_slice_mut(slot) else {
            return ATLAS_ERR_INVALID;
        };
        *wn_dst = *pull_n;
        counts.world_normal_ready.set(eid);
    }
    ATLAS_OK
}

#[inline]
fn sp_invalid(spec: &AtlasMovingCutSpec) -> bool {
    spec.mode > 1 || spec.has_offset > 1
}

fn ensure_line(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    edge_id: u32,
    caller: u8,
    out_req: &mut AtlasYieldReq,
) -> Option<i32> {
    if hdr.counts.line_ready.get(edge_id) {
        return None;
    }
    if edge_id == hdr.cfg.flow_pos_edge {
        if let Some(dst) = mem.line_slice_mut(edge_id) {
            dst[0] = hdr.pass_in.velocity[0];
            dst[1] = hdr.pass_in.velocity[1];
            jets::jet_zero(&mut dst[2]);
            record_line_ready(&mut hdr.counts, edge_id, dst, true);
            return None;
        }
        return Some(ATLAS_ERR_INVALID);
    }
    if edge_id == hdr.cfg.flow_neg_edge {
        hdr.clip.need_line_edge = edge_id;
        hdr.clip.need_line_caller = caller;
        hdr.clip.eval_step = 0;
        hdr.clip.phase = PHASE_RESOLVE_FLOW_NEG;
        return None;
    }
    if (hdr.pass_in.pass_flags & ATLAS_PASS_HAS_E1_E2) != 0
        && (hdr.cfg.edge_flags[edge_id as usize] & ATLAS_EDGE_HAS_FIXED_PULL) != 0
        && !hdr.pass_in.pass_skip_pull_mask.get(edge_id)
        && !((hdr.pass_in.pass_flags & ATLAS_PASS_IS_START) != 0
            && (hdr.cfg.edge_flags[edge_id as usize] & ATLAS_EDGE_IS_FIXED_PLANE_CUT) != 0)
    {
        let slot = hdr.cfg.fixed_pull_slot[edge_id as usize];
        let Some(spec) = mem.fixed_pull_spec(slot) else {
            return Some(ATLAS_ERR_INVALID);
        };
        if spec.sign != 1 && spec.sign != -1 {
            return Some(ATLAS_ERR_INVALID);
        }
        let c = &mut hdr.clip;
        c.pull_n[0] = spec.normal[0];
        c.pull_n[1] = spec.normal[1];
        c.pull_n[2] = spec.normal[2];
        c.pull_off = spec.neg_offset;
        c.pull_has_off = if spec.has_offset != 0 { 1 } else { 0 };
        c.pull_neg = if spec.sign < 0 { 1 } else { 0 };
        c.pull_save_wn = 0;
        c.need_line_edge = edge_id;
        c.need_line_caller = caller;
        c.pull_step = 0;
        c.phase = PHASE_PULL_NORMAL;
        return None;
    }
    hdr.counts.world_normal_ready.clear(edge_id);
    hdr.clip.need_line_edge = edge_id;
    hdr.clip.need_line_caller = caller;
    hdr.clip.pull_save_wn = 0;
    hdr.clip.phase = PHASE_WAIT_LINE_REPLY;
    clear_yield_req(out_req);
    out_req.yield_code = ATLAS_YIELD_NEED_LINE;
    out_req.edge_id = edge_id;
    Some(ATLAS_YIELD_NEED_LINE)
}

pub fn step_clip(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    loop {
        match hdr.clip.phase {
            PHASE_NEED_TARGET_LINE => {
                if hdr.clip.in_len == 0 {
                    hdr.clip.out_len = 0;
                    return ATLAS_OK;
                }
                let target_edge = hdr.clip.edge_id;
                if let Some(st) = ensure_line(hdr, mem, target_edge, LINE_CALLER_TARGET, out_req) {
                    return st;
                }
                if hdr.clip.phase == PHASE_NEED_TARGET_LINE {
                    hdr.clip.phase = PHASE_INIT_LOOP;
                }
            }

            PHASE_WAIT_LINE_REPLY => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                let eid = hdr.clip.need_line_edge;
                let pose_flags = rep.flags & (ATLAS_REPLY_POSED_NORMAL | ATLAS_REPLY_POSED_RAYS);
                if pose_flags != 0 {
                    let invalid_flags = ATLAS_REPLY_HAS_LINE_OUT
                        | ATLAS_REPLY_WORLD_NORMAL_ONLY
                        | ATLAS_REPLY_HAS_JET_OUT
                        | ATLAS_REPLY_HAS_CROSSING_OUT
                        | ATLAS_REPLY_COINCIDENT_START;
                    if pose_flags == (ATLAS_REPLY_POSED_NORMAL | ATLAS_REPLY_POSED_RAYS)
                        || (rep.flags & invalid_flags) != 0
                        || (hdr.pass_in.pass_flags & ATLAS_PASS_HAS_E1_E2) == 0
                        || (hdr.cfg.edge_flags[eid as usize] & ATLAS_EDGE_HAS_MOVING_CUT) == 0
                    {
                        return ATLAS_ERR_INVALID;
                    }
                    let slot = hdr.cfg.moving_cut_slot[eid as usize];
                    let Some(spec) = mem.moving_cut_spec(slot) else {
                        return ATLAS_ERR_INVALID;
                    };
                    if (spec.sign != 1 && spec.sign != -1) || sp_invalid(spec) {
                        return ATLAS_ERR_INVALID;
                    }
                    let is_two_ray = (rep.flags & ATLAS_REPLY_POSED_RAYS) != 0;
                    if (spec.mode == 1) != is_two_ray {
                        return ATLAS_ERR_INVALID;
                    }
                    let c = &mut hdr.clip;
                    let st = if !is_two_ray {
                        let (n0, n12) = c.pull_n.split_at_mut(1);
                        let (n1, n2) = n12.split_at_mut(1);
                        jets::rotated_jets_cols(
                            &rep.posed_a,
                            &spec.rates_a,
                            &mut n0[0],
                            &mut n1[0],
                            &mut n2[0],
                        )
                    } else {
                        let (ra0, ra12) = c.pull_res.split_at_mut(1);
                        let (ra1, ra2) = ra12.split_at_mut(1);
                        let st_a = jets::rotated_jets_cols(
                            &rep.posed_a,
                            &spec.rates_a,
                            &mut ra0[0],
                            &mut ra1[0],
                            &mut ra2[0],
                        );
                        if st_a != ATLAS_OK {
                            st_a
                        } else {
                            let st_b = jets::rotated_jets_cols(
                                &rep.posed_b,
                                &spec.rates_b,
                                &mut c.t0,
                                &mut c.t1,
                                &mut c.t2,
                            );
                            if st_b != ATLAS_OK {
                                st_b
                            } else {
                                jets::cross3_with_scratch(
                                    &c.pull_res[0],
                                    &c.pull_res[1],
                                    &c.pull_res[2],
                                    &c.t0,
                                    &c.t1,
                                    &c.t2,
                                    &mut c.pull_n,
                                    &mut c.t3,
                                    &mut c.t4,
                                )
                            }
                        }
                    };
                    if st == ATLAS_FALLBACK {
                        clear_yield_req(out_req);
                        out_req.yield_code = ATLAS_YIELD_NEED_LINE;
                        out_req.edge_id = eid;
                        out_req.aux_u32 = ATLAS_NEED_LINE_FALLBACK;
                        return ATLAS_YIELD_NEED_LINE;
                    }
                    if st != ATLAS_OK {
                        return st;
                    }
                    if (rep.flags & ATLAS_REPLY_HAS_OFFSET) != 0 {
                        c.pull_has_off = 1;
                        c.pull_off = rep.offset_iv;
                    } else {
                        c.pull_has_off = if spec.has_offset != 0 { 1 } else { 0 };
                        c.pull_off = spec.neg_offset;
                    }
                    c.pull_neg = if spec.sign < 0 { 1 } else { 0 };
                    c.pull_save_wn = 1;
                    c.pull_step = 0;
                    c.phase = PHASE_PULL_NORMAL;
                } else if (rep.flags & ATLAS_REPLY_WORLD_NORMAL_ONLY) != 0 {
                    if (rep.flags & ATLAS_REPLY_HAS_LINE_OUT) != 0
                        || (hdr.pass_in.pass_flags & ATLAS_PASS_HAS_E1_E2) == 0
                    {
                        return ATLAS_ERR_INVALID;
                    }
                    let c = &mut hdr.clip;
                    c.pull_n[0] = rep.line_out[0];
                    c.pull_n[1] = rep.line_out[1];
                    c.pull_n[2] = rep.line_out[2];
                    c.pull_has_off = if (rep.flags & ATLAS_REPLY_HAS_OFFSET) != 0 { 1 } else { 0 };
                    c.pull_off = rep.offset_iv;
                    c.pull_neg = if (rep.flags & ATLAS_REPLY_NEG_SIGN) != 0 { 1 } else { 0 };
                    c.pull_save_wn = 0;
                    c.pull_step = 0;
                    c.phase = PHASE_PULL_NORMAL;
                } else {
                    if (rep.flags & ATLAS_REPLY_HAS_LINE_OUT) == 0 {
                        return ATLAS_ERR_INVALID;
                    }
                    let Some(dst) = mem.line_slice_mut(eid) else {
                        return ATLAS_ERR_INVALID;
                    };
                    dst[0] = rep.line_out[0];
                    dst[1] = rep.line_out[1];
                    dst[2] = rep.line_out[2];
                    record_line_ready(&mut hdr.counts, eid, dst, false);
                    if (rep.flags & ATLAS_REPLY_COINCIDENT_START) != 0 {
                        hdr.counts.coincident_start_mask.set(eid);
                    }
                    hdr.clip.phase = line_caller_return_phase(hdr.clip.need_line_caller);
                }
            }

            PHASE_PULL_NORMAL => {
                let c = &mut hdr.clip;
                if c.pull_step == 0 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[0],
                        &hdr.pass_in.e1[0],
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 1;
                }
                if c.pull_step == 1 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[1],
                        &hdr.pass_in.e1[1],
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 2;
                }
                if c.pull_step == 2 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &c.t0,
                        &c.t1,
                        &mut c.t2,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 3;
                }
                if c.pull_step == 3 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[2],
                        &hdr.pass_in.e1[2],
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 4;
                }
                if c.pull_step == 4 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &c.t2,
                        &c.t0,
                        &mut c.pull_res[0],
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 5;
                }
                if c.pull_step == 5 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[0],
                        &hdr.pass_in.e2[0],
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 6;
                }
                if c.pull_step == 6 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[1],
                        &hdr.pass_in.e2[1],
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 7;
                }
                if c.pull_step == 7 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &c.t0,
                        &c.t1,
                        &mut c.t2,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 8;
                }
                if c.pull_step == 8 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.pull_n[2],
                        &hdr.pass_in.e2[2],
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 9;
                }
                if c.pull_step == 9 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        &c.t2,
                        &c.t0,
                        &mut c.pull_res[1],
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 10;
                }
                if c.pull_step == 10 {
                    if c.pull_has_off != 0 {
                        make_constant_iv_jet(&c.pull_off, &mut c.pull_res[2]);
                    } else {
                        jets::jet_zero(&mut c.pull_res[2]);
                    }
                    if c.pull_neg == 0 {
                        let eid = c.need_line_edge;
                        let Some(dst) = mem.line_slice_mut(eid) else {
                            return ATLAS_ERR_INVALID;
                        };
                        dst[0] = c.pull_res[0];
                        dst[1] = c.pull_res[1];
                        dst[2] = c.pull_res[2];
                        record_line_ready(&mut hdr.counts, eid, dst, c.pull_has_off == 0);
                        let pub_st = publish_world_normal(
                            &mut hdr.counts,
                            &hdr.cfg,
                            mem,
                            eid,
                            &c.pull_n,
                            c.pull_save_wn,
                        );
                        if pub_st != ATLAS_OK {
                            return pub_st;
                        }
                        c.pull_save_wn = 0;
                        c.pull_step = 0;
                        c.phase = line_caller_return_phase(c.need_line_caller);
                        continue;
                    }
                    c.pull_step = 11;
                }
                if c.pull_step == 11 {
                    let st = step_jet_scale_iv(
                        &mut hdr.fb,
                        &c.pull_res[0],
                        &AtlasDecIv80::NEG_ONE,
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 12;
                }
                if c.pull_step == 12 {
                    let st = step_jet_scale_iv(
                        &mut hdr.fb,
                        &c.pull_res[1],
                        &AtlasDecIv80::NEG_ONE,
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.pull_step = 13;
                }
                if c.pull_step == 13 {
                    let st = step_jet_scale_iv(
                        &mut hdr.fb,
                        &c.pull_res[2],
                        &AtlasDecIv80::NEG_ONE,
                        &mut c.t2,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    let eid = c.need_line_edge;
                    let Some(dst) = mem.line_slice_mut(eid) else {
                        return ATLAS_ERR_INVALID;
                    };
                    dst[0] = c.t0;
                    dst[1] = c.t1;
                    dst[2] = c.t2;
                    record_line_ready(&mut hdr.counts, eid, dst, c.pull_has_off == 0);
                    let pub_st = publish_world_normal(
                        &mut hdr.counts,
                        &hdr.cfg,
                        mem,
                        eid,
                        &c.pull_n,
                        c.pull_save_wn,
                    );
                    if pub_st != ATLAS_OK {
                        return pub_st;
                    }
                    c.pull_save_wn = 0;
                    c.pull_step = 0;
                    c.phase = line_caller_return_phase(c.need_line_caller);
                }
            }

            PHASE_RESOLVE_FLOW_NEG => {
                let c = &mut hdr.clip;
                if c.eval_step == 0 {
                    let st = step_jet_scale_iv(
                        &mut hdr.fb,
                        &hdr.pass_in.velocity[0],
                        &AtlasDecIv80::NEG_ONE,
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.eval_step = 1;
                }
                if c.eval_step == 1 {
                    let st = step_jet_scale_iv(
                        &mut hdr.fb,
                        &hdr.pass_in.velocity[1],
                        &AtlasDecIv80::NEG_ONE,
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    let eid = c.need_line_edge;
                    let Some(dst) = mem.line_slice_mut(eid) else {
                        return ATLAS_ERR_INVALID;
                    };
                    dst[0] = c.t0;
                    dst[1] = c.t1;
                    jets::jet_zero(&mut dst[2]);
                    record_line_ready(&mut hdr.counts, eid, dst, true);
                    c.eval_step = 0;
                    c.phase = line_caller_return_phase(c.need_line_caller);
                }
            }

            PHASE_INIT_LOOP => {
                let c = &mut hdr.clip;
                let z = hdr.counts.line_zero_mask[c.edge_id as usize];
                c.l0_z = z & 1;
                c.l1_z = (z >> 1) & 1;
                c.l2_z = (z >> 2) & 1;

                let n = c.in_len;
                let Some(in_verts) = mem.poly_buf(c.in_buf) else {
                    return ATLAS_ERR_INVALID;
                };
                if (n as usize) > in_verts.len() {
                    return ATLAS_ERR_POLY_CAP;
                }
                c.out_len = 0;
                c.tag_last = 0;
                c.v_idx = n - 1;
                c.is_pre = 1;
                c.prev_pt = in_verts[(n - 1) as usize];
                c.cur_pt = c.prev_pt;
                c.phase = PHASE_VALUE_START;
            }

            PHASE_VALUE_START => {
                let c = &mut hdr.clip;
                let p2 = c.cur_pt.active;
                if p2.get(c.edge_id) {
                    jets::jet_zero(&mut c.cur_jet);
                    c.cur_is_z = 1;
                    c.proved = PROVED_NONE;
                    c.phase = PHASE_REARRANGE_START;
                } else {
                    c.contains_caller = CONTAINS_CALLER_VALUE;
                    c.contains_active = p2;
                    c.contains_step = 0;
                    c.phase = PHASE_CONTAINS_STEP;
                }
            }

            PHASE_VALUE_AFTER_CONTAINS => {
                let c = &mut hdr.clip;
                if c.contains_res != 0 {
                    c.proved = PROVED_TRUE;
                    jets::jet_zero(&mut c.cur_jet);
                    c.cur_is_z = 1;
                    c.phase = PHASE_REARRANGE_START;
                } else {
                    c.proved = PROVED_FALSE;
                    c.cur_is_z = 2;
                    c.eval_step = 0;
                    c.phase = PHASE_EVAL_LINE;
                }
            }

            PHASE_EVAL_LINE => {
                let c = &mut hdr.clip;
                let Some(line) = mem.line_slice(c.edge_id) else {
                    return ATLAS_ERR_INVALID;
                };
                let Some(px) = mem.jet(c.cur_pt.x_slot) else {
                    return ATLAS_ERR_INVALID;
                };
                let Some(py) = mem.jet(c.cur_pt.y_slot) else {
                    return ATLAS_ERR_INVALID;
                };
                if c.l0_z != 0 && c.l1_z != 0 {
                    c.cur_jet = line[2];
                    c.phase = PHASE_REARRANGE_START;
                } else if c.l0_z != 0 {
                    if c.l2_z != 0 {
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[1],
                            py,
                            &mut c.cur_jet,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.phase = PHASE_REARRANGE_START;
                    } else {
                        if c.eval_step == 0 {
                            let st = step_jet_mul(
                                &mut hdr.fb,
                                &line[1],
                                py,
                                &mut c.t1,
                                reply.take(),
                                out_req,
                            );
                            if st != ATLAS_OK {
                                return st;
                            }
                            c.eval_step = 1;
                        }
                        if c.eval_step == 1 {
                            let st = step_jet_add(
                                &mut hdr.fb,
                                &c.t1,
                                &line[2],
                                &mut c.cur_jet,
                                reply.take(),
                                out_req,
                            );
                            if st != ATLAS_OK {
                                return st;
                            }
                            c.phase = PHASE_REARRANGE_START;
                        }
                    }
                } else if c.l1_z != 0 {
                    if c.eval_step == 0 {
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[0],
                            px,
                            &mut c.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        if c.l2_z != 0 {
                            c.cur_jet = c.t0;
                            c.phase = PHASE_REARRANGE_START;
                            continue;
                        }
                        c.eval_step = 1;
                    }
                    if c.eval_step == 1 {
                        let st = step_jet_add(
                            &mut hdr.fb,
                            &c.t0,
                            &line[2],
                            &mut c.cur_jet,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.phase = PHASE_REARRANGE_START;
                    }
                } else {
                    if c.eval_step == 0 {
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[0],
                            px,
                            &mut c.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.eval_step = 1;
                    }
                    if c.eval_step == 1 {
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[1],
                            py,
                            &mut c.t1,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.eval_step = 2;
                    }
                    if c.eval_step == 2 {
                        if c.l2_z != 0 {
                            let st = step_jet_add(
                                &mut hdr.fb,
                                &c.t0,
                                &c.t1,
                                &mut c.cur_jet,
                                reply.take(),
                                out_req,
                            );
                            if st != ATLAS_OK {
                                return st;
                            }
                            c.phase = PHASE_REARRANGE_START;
                            continue;
                        }
                        let st = step_jet_add(
                            &mut hdr.fb,
                            &c.t0,
                            &c.t1,
                            &mut c.t2,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.eval_step = 3;
                    }
                    if c.eval_step == 3 {
                        let st = step_jet_add(
                            &mut hdr.fb,
                            &c.t2,
                            &line[2],
                            &mut c.cur_jet,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                        c.phase = PHASE_REARRANGE_START;
                    }
                }
            }

            PHASE_REARRANGE_START => {
                let c = &mut hdr.clip;
                let skip_coincident =
                    (hdr.pass_in.bounds0_zero != 0
                        && (hdr.cfg.edge_flags[c.edge_id as usize]
                            & ATLAS_EDGE_HAS_COINCIDENT_START)
                            != 0)
                        || hdr.counts.coincident_start_mask.get(c.edge_id);
                if is_cut_edge(&hdr.cfg, c.edge_id)
                    && !skip_coincident
                    && limbs::iv_straddles_zero(&c.cur_jet.c[0])
                {
                    clear_yield_req(out_req);
                    out_req.yield_code = ATLAS_YIELD_REARRANGE;
                    out_req.edge_id = c.edge_id;
                    out_req.poly_index = c.v_idx;
                    out_req.poly_count = c.in_len;
                    out_req.active = c.cur_pt.active;
                    out_req.jet_a = c.cur_jet;
                    c.phase = PHASE_WAIT_REARRANGE;
                    return ATLAS_YIELD_REARRANGE;
                }
                c.phase = PHASE_GUARD_START;
            }

            PHASE_WAIT_REARRANGE => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK && rep.status != ATLAS_REPLY_NONE {
                    return ATLAS_ERR_INVALID;
                }
                if (rep.flags & ATLAS_REPLY_HAS_JET_OUT) != 0 {
                    hdr.clip.cur_jet = rep.jet_out;
                    hdr.clip.cur_is_z = 2;
                }
                hdr.clip.phase = PHASE_GUARD_START;
            }

            PHASE_GUARD_START => {
                let c = &mut hdr.clip;
                let key = GuardKey {
                    edge_id: c.edge_id,
                    poly_index: c.v_idx,
                    poly_count: c.in_len,
                };
                if hdr.pass_in.pass_kind == 0 {
                    let st = mem.ref_insert(&mut hdr.counts, key, &c.cur_jet);
                    if st != ATLAS_OK {
                        return st;
                    }
                    let (s0, s1) = limbs::iv_sgn_pair(&c.cur_jet.c[0]);
                    if s0 < 0 && s1 >= 0 && mem.sign_get(&hdr.counts, key).is_none() {
                        let Some(vx) = mem.jet(c.cur_pt.x_slot) else {
                            return ATLAS_ERR_INVALID;
                        };
                        let Some(vy) = mem.jet(c.cur_pt.y_slot) else {
                            return ATLAS_ERR_INVALID;
                        };
                        clear_yield_req(out_req);
                        out_req.yield_code = ATLAS_YIELD_FACE_RAY_SIGN;
                        out_req.edge_id = c.edge_id;
                        out_req.poly_index = c.v_idx;
                        out_req.poly_count = c.in_len;
                        out_req.active = c.cur_pt.active;
                        out_req.jet_c = *vx;
                        out_req.jet_d = *vy;
                        c.phase = PHASE_WAIT_FACE_RAY_SIGN;
                        return ATLAS_YIELD_FACE_RAY_SIGN;
                    }
                    c.phase = PHASE_INSIDE;
                } else {
                    if !mem.ref_get(&hdr.counts, key, &mut c.ref_jet) {
                        return ATLAS_ERR_INVALID;
                    }
                    c.guard_step = 0;
                    c.phase = PHASE_GUARD_PASS2;
                }
            }

            PHASE_WAIT_FACE_RAY_SIGN => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                let c = &mut hdr.clip;
                let key = GuardKey {
                    edge_id: c.edge_id,
                    poly_index: c.v_idx,
                    poly_count: c.in_len,
                };
                if rep.status == ATLAS_REPLY_SIGN_TRUE
                    || ((rep.flags & ATLAS_REPLY_SET_SIGN) != 0
                        && (rep.flags & ATLAS_REPLY_SIGN_VAL) != 0)
                {
                    let st = mem.sign_insert(&mut hdr.counts, key, true);
                    if st != ATLAS_OK {
                        return st;
                    }
                } else if rep.status == ATLAS_REPLY_SIGN_FALSE
                    || ((rep.flags & ATLAS_REPLY_SET_SIGN) != 0
                        && (rep.flags & ATLAS_REPLY_SIGN_VAL) == 0)
                {
                    let st = mem.sign_insert(&mut hdr.counts, key, false);
                    if st != ATLAS_OK {
                        return st;
                    }
                } else if rep.status != ATLAS_REPLY_NONE && rep.status != ATLAS_REPLY_OK {
                    return ATLAS_ERR_INVALID;
                }
                c.phase = PHASE_INSIDE;
            }

            PHASE_GUARD_PASS2 => {
                let c = &mut hdr.clip;
                if c.guard_step == 0 {
                    let st = step_iv_mul(
                        &mut hdr.fb,
                        &hdr.pass_in.disp_iv,
                        &c.cur_jet.c[1],
                        &mut c.g_prod,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.guard_step = 1;
                }
                if c.guard_step == 1 {
                    let st = step_iv_add(
                        &mut hdr.fb,
                        &c.ref_jet.c[0],
                        &c.g_prod,
                        &mut c.g_mean,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.guard_step = 2;
                }
                if c.guard_step == 2 {
                    limbs::iv_intersect(&c.g_mean, &c.cur_jet.c[0], &mut c.g_pair);
                    let key = GuardKey {
                        edge_id: c.edge_id,
                        poly_index: c.v_idx,
                        poly_count: c.in_len,
                    };
                    let (in_signs, sign_val) = match mem.sign_get(&hdr.counts, key) {
                        Some(v) => (true, v),
                        None => (false, false),
                    };
                    c.guard_in_signs = if in_signs { 1 } else { 0 };
                    c.guard_sign_val = if sign_val { 1 } else { 0 };
                    if hdr.pass_in.bounds0_zero == 0 {
                        c.guard_plain = 1;
                        c.zero_start = 0;
                        c.guard_step = 4;
                    } else {
                        let is_coincident_start = ((hdr.cfg.edge_flags[c.edge_id as usize]
                            & ATLAS_EDGE_HAS_COINCIDENT_START)
                            != 0)
                            || hdr.counts.coincident_start_mask.get(c.edge_id);
                        let plain = !is_coincident_start;
                        c.guard_plain = if plain { 1 } else { 0 };
                        if plain {
                            clear_yield_req(out_req);
                            out_req.yield_code = ATLAS_YIELD_EXACT_START_ZERO;
                            out_req.edge_id = c.edge_id;
                            out_req.poly_index = c.v_idx;
                            out_req.poly_count = c.in_len;
                            out_req.active = c.cur_pt.active;
                            c.guard_step = 3;
                            c.phase = PHASE_WAIT_ZERO_START;
                            return ATLAS_YIELD_EXACT_START_ZERO;
                        } else if limbs::iv_straddles_zero(&c.g_pair)
                            && limbs::rec_sgn(&c.g_pair.lo) < 0
                            && !in_signs
                        {
                            clear_yield_req(out_req);
                            out_req.yield_code = ATLAS_YIELD_REDUCED_ZERO_START;
                            out_req.edge_id = c.edge_id;
                            out_req.poly_index = c.v_idx;
                            out_req.poly_count = c.in_len;
                            out_req.active = c.cur_pt.active;
                            c.guard_step = 3;
                            c.phase = PHASE_WAIT_ZERO_START;
                            return ATLAS_YIELD_REDUCED_ZERO_START;
                        } else {
                            c.zero_start = 0;
                            c.guard_step = 4;
                        }
                    }
                }
                if c.guard_step == 4 {
                    let (p_s0, p_s1) = limbs::iv_sgn_pair(&c.g_pair);
                    let in_signs = c.guard_in_signs != 0;
                    let need_dec_branch = c.zero_start != 0
                        || (p_s0 < 0 && p_s1 >= 0 && (hdr.pass_in.bounds0_zero != 0 || !in_signs));
                    if !need_dec_branch {
                        if limbs::rec_cmp(&c.g_pair.lo, &c.g_pair.hi) > 0 {
                            return ATLAS_CONTRADICTION;
                        }
                        c.cur_jet.c[0] = c.g_pair;
                        c.cur_is_z = 2;
                        if hdr.pass_in.bounds_point == 0
                            && !limbs::iv_straddles_zero(&c.cur_jet.c[1])
                        {
                            let key = GuardKey {
                                edge_id: c.edge_id,
                                poly_index: c.v_idx,
                                poly_count: c.in_len,
                            };
                            if p_s0 >= 0 {
                                let st = mem.sign_insert(&mut hdr.counts, key, true);
                                if st != ATLAS_OK {
                                    return st;
                                }
                            } else if p_s1 <= 0 {
                                let st = mem.sign_insert(&mut hdr.counts, key, false);
                                if st != ATLAS_OK {
                                    return st;
                                }
                            }
                        }
                        c.phase = PHASE_INSIDE;
                    } else {
                        let Some(vx) = mem.jet(c.cur_pt.x_slot) else {
                            return ATLAS_ERR_INVALID;
                        };
                        let Some(vy) = mem.jet(c.cur_pt.y_slot) else {
                            return ATLAS_ERR_INVALID;
                        };
                        clear_yield_req(out_req);
                        out_req.yield_code = ATLAS_YIELD_GUARD_DEC_BRANCH;
                        out_req.edge_id = c.edge_id;
                        out_req.poly_index = c.v_idx;
                        out_req.poly_count = c.in_len;
                        out_req.active = c.cur_pt.active;
                        out_req.aux_u32 = (if c.zero_start != 0 {
                            ATLAS_GUARD_ZERO_START
                        } else {
                            0
                        }) | (if c.guard_plain != 0 {
                            ATLAS_GUARD_PLAIN
                        } else {
                            0
                        }) | (if c.guard_in_signs != 0 {
                            ATLAS_GUARD_ALREADY_IN_SIGNS
                        } else {
                            0
                        }) | (if c.guard_in_signs != 0 && c.guard_sign_val != 0 {
                            ATLAS_GUARD_SIGN_VAL
                        } else {
                            0
                        });
                        out_req.jet_a = c.cur_jet;
                        out_req.jet_b = c.ref_jet;
                        out_req.jet_c = *vx;
                        out_req.jet_d = *vy;
                        out_req.iv_a = c.g_pair;
                        c.phase = PHASE_WAIT_GUARD_DEC;
                        return ATLAS_YIELD_GUARD_DEC_BRANCH;
                    }
                }
            }

            PHASE_WAIT_ZERO_START => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if rep.status != ATLAS_REPLY_OK && rep.status != ATLAS_REPLY_BOOL_TRUE {
                    return ATLAS_ERR_INVALID;
                }
                hdr.clip.zero_start = if rep.status == ATLAS_REPLY_BOOL_TRUE { 1 } else { 0 };
                hdr.clip.guard_step = 4;
                hdr.clip.phase = PHASE_GUARD_PASS2;
            }

            PHASE_WAIT_GUARD_DEC => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                if (rep.flags & ATLAS_REPLY_HAS_JET_OUT) == 0 {
                    return ATLAS_ERR_INVALID;
                }
                let c = &mut hdr.clip;
                c.cur_jet = rep.jet_out;
                c.cur_is_z = 2;
                if (rep.flags & ATLAS_REPLY_SET_SIGN) != 0 {
                    let key = GuardKey {
                        edge_id: c.edge_id,
                        poly_index: c.v_idx,
                        poly_count: c.in_len,
                    };
                    let st = mem.sign_insert(
                        &mut hdr.counts,
                        key,
                        (rep.flags & ATLAS_REPLY_SIGN_VAL) != 0,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                }
                c.phase = PHASE_INSIDE;
            }

            PHASE_INSIDE => {
                let c = &mut hdr.clip;
                let key = GuardKey {
                    edge_id: c.edge_id,
                    poly_index: c.v_idx,
                    poly_count: c.in_len,
                };
                let inside_val = match mem.sign_get(&hdr.counts, key) {
                    Some(b) => b,
                    None => {
                        let (s0, s1) = limbs::iv_sgn_pair(&c.cur_jet.c[0]);
                        if s0 >= 0 {
                            true
                        } else if s1 < 0 {
                            false
                        } else {
                            return ATLAS_BRANCH;
                        }
                    }
                };
                if c.is_pre != 0 {
                    c.old_jet = c.cur_jet;
                    c.old_inside = if inside_val { 1 } else { 0 };
                    c.old_is_z = c.cur_is_z;
                    c.is_pre = 0;
                    c.v_idx = 0;
                    let Some(in_verts) = mem.poly_buf(c.in_buf) else {
                        return ATLAS_ERR_INVALID;
                    };
                    c.cur_pt = in_verts[0];
                    c.phase = PHASE_VALUE_START;
                } else {
                    c.cur_inside = if inside_val { 1 } else { 0 };
                    c.phase = PHASE_TRANSITION;
                }
            }

            PHASE_TRANSITION => {
                let c = &mut hdr.clip;
                c.skip_on_cut = 0;
                if c.cur_inside == c.old_inside {
                    c.phase = PHASE_PUSH_CUR;
                    continue;
                }
                let old_z = if c.old_is_z != 2 {
                    c.old_is_z != 0
                } else {
                    let z = jets::jet_is_zero(&c.old_jet);
                    c.old_is_z = if z { 1 } else { 0 };
                    z
                };
                let on_cut = if old_z {
                    ON_CUT_PREV
                } else {
                    let cur_z = if c.cur_is_z != 2 {
                        c.cur_is_z != 0
                    } else {
                        let z = jets::jet_is_zero(&c.cur_jet);
                        c.cur_is_z = if z { 1 } else { 0 };
                        z
                    };
                    if cur_z {
                        ON_CUT_CURR
                    } else {
                        ON_CUT_NONE
                    }
                };
                c.on_cut = on_cut;
                if on_cut == ON_CUT_CURR && c.cur_inside != 0 {
                    c.skip_on_cut = 1;
                    c.phase = PHASE_PUSH_CUR;
                    continue;
                }
                if on_cut == ON_CUT_PREV && c.old_inside != 0 {
                    c.skip_on_cut = 1;
                    if c.v_idx > 0 {
                        if c.out_len == 0 {
                            return ATLAS_ERR_INVALID;
                        }
                        let idx = (c.out_len - 1) as usize;
                        let Some(out_verts) = mem.poly_buf_mut(c.out_buf) else {
                            return ATLAS_ERR_INVALID;
                        };
                        out_verts[idx].active.set(c.edge_id);
                    } else {
                        c.tag_last = 1;
                    }
                    c.phase = PHASE_PUSH_CUR;
                    continue;
                }
                let active = match on_cut {
                    ON_CUT_PREV => c.prev_pt.active,
                    ON_CUT_CURR => c.cur_pt.active,
                    _ => {
                        let mut a = c.prev_pt.active.bit_and(&c.cur_pt.active);
                        if hdr.cfg.origin_bit < ATLAS_MI_MAX_EDGES as u32 {
                            a.clear(hdr.cfg.origin_bit);
                        }
                        a
                    }
                };
                c.cross_active = active;
                if on_cut == ON_CUT_PREV {
                    let (Some(px), Some(py)) = (mem.jet(c.prev_pt.x_slot), mem.jet(c.prev_pt.y_slot)) else {
                        return ATLAS_ERR_INVALID;
                    };
                    c.cross_x = *px;
                    c.cross_y = *py;
                    c.phase = PHASE_PUSH_CROSSING;
                } else if on_cut == ON_CUT_CURR {
                    let (Some(cx), Some(cy)) = (mem.jet(c.cur_pt.x_slot), mem.jet(c.cur_pt.y_slot)) else {
                        return ATLAS_ERR_INVALID;
                    };
                    c.cross_x = *cx;
                    c.cross_y = *cy;
                    c.phase = PHASE_PUSH_CROSSING;
                } else {
                    if (hdr.cfg.edge_flags[c.edge_id as usize] & ATLAS_EDGE_IS_VOXEL) != 0 {
                        let other_voxels =
                            active.bit_and(&hdr.counts.voxel_mask).without_bit(c.edge_id);
                        if !other_voxels.is_empty() {
                            clear_yield_req(out_req);
                            out_req.yield_code = ATLAS_YIELD_WORLD_CROSSING;
                            out_req.edge_id = c.edge_id;
                            out_req.active = active;
                            c.phase = PHASE_WAIT_WORLD_CROSSING;
                            return ATLAS_YIELD_WORLD_CROSSING;
                        }
                    }
                    c.ix_step = 0;
                    c.ix_word = 0;
                    c.ix_rem_words = active.w[0];
                    c.phase = PHASE_ACTIVE_IX;
                }
            }

            PHASE_WAIT_WORLD_CROSSING => {
                let Some(rep) = reply.take() else {
                    return ATLAS_ERR_INVALID;
                };
                let c = &mut hdr.clip;
                if (rep.flags & ATLAS_REPLY_HAS_CROSSING_OUT) != 0 {
                    c.cross_x = rep.crossing_x;
                    c.cross_y = rep.crossing_y;
                    c.phase = PHASE_PUSH_CROSSING;
                } else {
                    c.ix_step = 0;
                    c.ix_word = 0;
                    c.ix_rem_words = c.cross_active.w[0];
                    c.phase = PHASE_ACTIVE_IX;
                }
            }

            PHASE_ACTIVE_IX => {
                // Step `_fast_active_intersection`
                if hdr.clip.ix_step == 0 {
                    let mut found_edge = None;
                    while hdr.clip.ix_word < 4 {
                        if hdr.clip.ix_rem_words != 0 {
                            let tz = hdr.clip.ix_rem_words.trailing_zeros();
                            hdr.clip.ix_rem_words &= hdr.clip.ix_rem_words - 1;
                            let bit = hdr.clip.ix_word * 64 + tz;
                            if bit < hdr.cfg.num_edges && bit != hdr.cfg.origin_bit {
                                found_edge = Some(bit);
                                break;
                            }
                        } else {
                            hdr.clip.ix_word += 1;
                            if hdr.clip.ix_word < 4 {
                                hdr.clip.ix_rem_words =
                                    hdr.clip.cross_active.w[hdr.clip.ix_word as usize];
                            }
                        }
                    }
                    let Some(e) = found_edge else {
                        hdr.clip.interp_step = 0;
                        hdr.clip.phase = PHASE_INTERP;
                        continue;
                    };
                    hdr.clip.ix_edge = e;
                    hdr.clip.ix_step = 1;
                    if let Some(st) = ensure_line(hdr, mem, e, LINE_CALLER_ACTIVE_IX, out_req) {
                        return st;
                    }
                    if hdr.clip.phase != PHASE_ACTIVE_IX {
                        continue;
                    }
                }

                let c = &mut hdr.clip;
                let Some(line) = mem.line_slice(c.edge_id) else {
                    return ATLAS_ERR_INVALID;
                };
                let Some(edge) = mem.line_slice(c.ix_edge) else {
                    return ATLAS_ERR_INVALID;
                };
                let ez = hdr.counts.line_zero_mask[c.ix_edge as usize];
                let e0_z = (ez & 1) != 0;
                let e1_z = (ez & 2) != 0;
                let e2_z = (ez & 4) != 0;

                if c.ix_step == 1 {
                    if c.l0_z != 0 || e1_z {
                        c.ix_p0_jz = 1;
                        jets::jet_zero(&mut c.t0);
                    } else {
                        c.ix_p0_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[0],
                            &edge[1],
                            &mut c.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 2;
                }
                if c.ix_step == 2 {
                    if c.l1_z != 0 || e0_z {
                        c.ix_q0_jz = 1;
                        jets::jet_zero(&mut c.t1);
                    } else {
                        c.ix_q0_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[1],
                            &edge[0],
                            &mut c.t1,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    if c.ix_p0_jz != 0 && c.ix_q0_jz != 0 {
                        c.ix_step = 0;
                        continue;
                    }
                    c.ix_step = 3;
                }
                if c.ix_step == 3 {
                    if c.ix_p0_jz != 0 {
                        let st = jets::jet_neg(&c.t1, &mut c.t2);
                        if st != ATLAS_OK {
                            return st;
                        }
                    } else if c.ix_q0_jz != 0 {
                        c.t2 = c.t0;
                    } else {
                        let st = step_jet_sub(
                            &mut hdr.fb,
                            &c.t0,
                            &c.t1,
                            &mut c.t2,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    if limbs::iv_straddles_zero(&c.t2.c[0]) {
                        c.ix_step = 0;
                        continue;
                    }
                    c.ix_step = 4;
                }
                // `c.t2` holds `det` across steps 4..11.
                if c.ix_step == 4 {
                    if c.l1_z != 0 || e2_z {
                        c.ix_px_jz = 1;
                        jets::jet_zero(&mut c.t0);
                    } else {
                        c.ix_px_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[1],
                            &edge[2],
                            &mut c.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 5;
                }
                if c.ix_step == 5 {
                    if c.l2_z != 0 || e1_z {
                        c.ix_qx_jz = 1;
                        jets::jet_zero(&mut c.t1);
                    } else {
                        c.ix_qx_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[2],
                            &edge[1],
                            &mut c.t1,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 6;
                }
                if c.ix_step == 6 {
                    if c.ix_px_jz != 0 {
                        if c.ix_qx_jz != 0 {
                            c.t3 = AtlasJet80::NEG_ZERO;
                        } else {
                            let st = jets::jet_neg(&c.t1, &mut c.t3);
                            if st != ATLAS_OK {
                                return st;
                            }
                        }
                    } else if c.ix_qx_jz != 0 {
                        if jets::jet_is_zero(&c.t0) {
                            c.t3 = AtlasJet80::NEG_ZERO;
                        } else {
                            c.t3 = c.t0;
                        }
                    } else {
                        let st = step_jet_sub(
                            &mut hdr.fb,
                            &c.t0,
                            &c.t1,
                            &mut c.t3,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 7;
                }
                if c.ix_step == 7 {
                    let st = step_jet_div(
                        &mut hdr.fb,
                        &c.t3,
                        &c.t2,
                        &mut c.cross_x,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.ix_step = 8;
                }
                if c.ix_step == 8 {
                    if c.l2_z != 0 || e0_z {
                        c.ix_px_jz = 1;
                        jets::jet_zero(&mut c.t0);
                    } else {
                        c.ix_px_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[2],
                            &edge[0],
                            &mut c.t0,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 9;
                }
                if c.ix_step == 9 {
                    if c.l0_z != 0 || e2_z {
                        c.ix_qx_jz = 1;
                        jets::jet_zero(&mut c.t1);
                    } else {
                        c.ix_qx_jz = 0;
                        let st = step_jet_mul(
                            &mut hdr.fb,
                            &line[0],
                            &edge[2],
                            &mut c.t1,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 10;
                }
                if c.ix_step == 10 {
                    if c.ix_px_jz != 0 {
                        if c.ix_qx_jz != 0 {
                            c.t3 = AtlasJet80::NEG_ZERO;
                        } else {
                            let st = jets::jet_neg(&c.t1, &mut c.t3);
                            if st != ATLAS_OK {
                                return st;
                            }
                        }
                    } else if c.ix_qx_jz != 0 {
                        if jets::jet_is_zero(&c.t0) {
                            c.t3 = AtlasJet80::NEG_ZERO;
                        } else {
                            c.t3 = c.t0;
                        }
                    } else {
                        let st = step_jet_sub(
                            &mut hdr.fb,
                            &c.t0,
                            &c.t1,
                            &mut c.t3,
                            reply.take(),
                            out_req,
                        );
                        if st != ATLAS_OK {
                            return st;
                        }
                    }
                    c.ix_step = 11;
                }
                if c.ix_step == 11 {
                    let st = step_jet_div(
                        &mut hdr.fb,
                        &c.t3,
                        &c.t2,
                        &mut c.cross_y,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.phase = PHASE_PUSH_CROSSING;
                }
            }

            PHASE_INTERP => {
                let c = &mut hdr.clip;
                let (Some(px), Some(py)) = (mem.jet(c.prev_pt.x_slot), mem.jet(c.prev_pt.y_slot)) else {
                    return ATLAS_ERR_INVALID;
                };
                let (Some(cx), Some(cy)) = (mem.jet(c.cur_pt.x_slot), mem.jet(c.cur_pt.y_slot)) else {
                    return ATLAS_ERR_INVALID;
                };
                if c.interp_step == 0 {
                    let st = step_jet_sub(
                        &mut hdr.fb,
                        &c.old_jet,
                        &c.cur_jet,
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 1;
                }
                if c.interp_step == 1 {
                    let st = step_jet_div(
                        &mut hdr.fb,
                        &c.old_jet,
                        &c.t0,
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 2;
                }
                // `c.t1` holds `fraction`.
                if c.interp_step == 2 {
                    let st = step_jet_sub(&mut hdr.fb, cx, px, &mut c.t2, reply.take(), out_req);
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 3;
                }
                if c.interp_step == 3 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.t1,
                        &c.t2,
                        &mut c.t3,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 4;
                }
                if c.interp_step == 4 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        px,
                        &c.t3,
                        &mut c.cross_x,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 5;
                }
                if c.interp_step == 5 {
                    let st = step_jet_sub(&mut hdr.fb, cy, py, &mut c.t2, reply.take(), out_req);
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 6;
                }
                if c.interp_step == 6 {
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &c.t1,
                        &c.t2,
                        &mut c.t3,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.interp_step = 7;
                }
                if c.interp_step == 7 {
                    let st = step_jet_add(
                        &mut hdr.fb,
                        py,
                        &c.t3,
                        &mut c.cross_y,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.phase = PHASE_PUSH_CROSSING;
                }
            }

            PHASE_PUSH_CROSSING => {
                let c = &mut hdr.clip;
                if c.out_len >= hdr.layout.max_poly_verts {
                    return ATLAS_ERR_POLY_CAP;
                }
                let xs = match mem.alloc_jet_with(&mut hdr.counts, &c.cross_x) {
                    Ok(s) => s,
                    Err(e) => return e,
                };
                let ys = match mem.alloc_jet_with(&mut hdr.counts, &c.cross_y) {
                    Ok(s) => s,
                    Err(e) => return e,
                };
                let mut a = c.cross_active;
                a.set(c.edge_id);
                let Some(out_verts) = mem.poly_buf_mut(c.out_buf) else {
                    return ATLAS_ERR_INVALID;
                };
                out_verts[c.out_len as usize] = AtlasPolyVertex {
                    x_slot: xs,
                    y_slot: ys,
                    active: a,
                };
                c.out_len += 1;
                c.phase = PHASE_PUSH_CUR;
            }

            PHASE_PUSH_CUR => {
                let c = &mut hdr.clip;
                if c.cur_inside == 0 {
                    c.phase = PHASE_NEXT_VERT;
                } else if c.proved == PROVED_NONE {
                    c.contains_caller = CONTAINS_CALLER_POST_INSIDE;
                    c.contains_active = c.cur_pt.active;
                    c.contains_step = 0;
                    c.phase = PHASE_CONTAINS_STEP;
                } else {
                    c.phase = PHASE_POST_CONTAINS_PUSH;
                }
            }

            PHASE_POST_CONTAINS_PUSH => {
                let c = &mut hdr.clip;
                if c.out_len >= hdr.layout.max_poly_verts {
                    return ATLAS_ERR_POLY_CAP;
                }
                let mut a = c.cur_pt.active;
                if c.proved == PROVED_TRUE
                    || c.skip_on_cut != 0
                    || (c.v_idx + 1 == c.in_len && c.tag_last != 0)
                {
                    a.set(c.edge_id);
                }
                let Some(out_verts) = mem.poly_buf_mut(c.out_buf) else {
                    return ATLAS_ERR_INVALID;
                };
                out_verts[c.out_len as usize] = AtlasPolyVertex {
                    x_slot: c.cur_pt.x_slot,
                    y_slot: c.cur_pt.y_slot,
                    active: a,
                };
                c.out_len += 1;
                c.phase = PHASE_NEXT_VERT;
            }

            PHASE_NEXT_VERT => {
                let c = &mut hdr.clip;
                c.prev_pt = c.cur_pt;
                c.old_jet = c.cur_jet;
                c.old_inside = c.cur_inside;
                c.old_is_z = c.cur_is_z;
                c.v_idx += 1;
                if c.v_idx < c.in_len {
                    let Some(in_verts) = mem.poly_buf(c.in_buf) else {
                        return ATLAS_ERR_INVALID;
                    };
                    c.cur_pt = in_verts[c.v_idx as usize];
                    c.phase = PHASE_VALUE_START;
                } else {
                    if c.out_len < 3 {
                        c.out_len = 0;
                    } else {
                        let Some(out_verts) = mem.poly_buf(c.out_buf) else {
                            return ATLAS_ERR_INVALID;
                        };
                        let mut all_ident = true;
                        for i in 0..(c.out_len as usize) {
                            if !out_verts[i].active.get(c.edge_id) {
                                all_ident = false;
                                break;
                            }
                        }
                        if all_ident {
                            let Some(line) = mem.line_slice(c.edge_id) else {
                                return ATLAS_ERR_INVALID;
                            };
                            if !limbs::iv_straddles_zero(&line[0].c[0])
                                || !limbs::iv_straddles_zero(&line[1].c[0])
                            {
                                c.out_len = 0;
                            }
                        }
                    }
                    let st = mem.compact_poly_jets(
                        &mut hdr.counts,
                        c.out_buf,
                        c.out_len,
                        c.keep_pool_base,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    return ATLAS_OK;
                }
            }

            PHASE_CONTAINS_STEP => {
                let st = step_contains(hdr, mem, reply.take(), out_req);
                if st != ATLAS_OK {
                    return st;
                }
            }

            _ => return ATLAS_ERR_INVALID,
        }
    }
}

#[inline]
fn resume_after_contains(hdr: &mut AtlasArenaHeader, res: bool) -> i32 {
    let c = &mut hdr.clip;
    c.contains_res = if res { 1 } else { 0 };
    if c.contains_caller == CONTAINS_CALLER_VALUE {
        c.phase = PHASE_VALUE_AFTER_CONTAINS;
    } else {
        c.proved = if res { PROVED_TRUE } else { PROVED_FALSE };
        c.phase = PHASE_POST_CONTAINS_PUSH;
    }
    ATLAS_OK
}

#[inline]
fn finish_contains(hdr: &mut AtlasArenaHeader, res: bool) -> i32 {
    contains_cache_put(
        &mut hdr.contains_cache,
        hdr.clip.edge_id,
        &hdr.clip.contains_active,
        res,
    );
    resume_after_contains(hdr, res)
}

fn step_contains(
    hdr: &mut AtlasArenaHeader,
    mem: ArenaMem,
    mut reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    loop {
        match hdr.clip.contains_step {
            0 => {
                if let Some(cached) = contains_cache_get(
                    &hdr.contains_cache,
                    hdr.clip.edge_id,
                    &hdr.clip.contains_active,
                ) {
                    return resume_after_contains(hdr, cached);
                }
                let ec = hdr.cfg.equiv_class[hdr.clip.edge_id as usize];
                if ec != 0 {
                    let active = hdr.clip.contains_active;
                    for word in 0..4 {
                        let mut w = active.w[word];
                        while w != 0 {
                            let bit = (word as u32) * 64 + w.trailing_zeros();
                            w &= w - 1;
                            if bit < hdr.cfg.num_edges
                                && bit != hdr.cfg.origin_bit
                                && hdr.cfg.equiv_class[bit as usize] == ec
                            {
                                return finish_contains(hdr, true);
                            }
                        }
                    }
                }
                hdr.clip.contains_edge = 0;
                hdr.clip.contains_step = 1;
            }

            1 => {
                let compat = hdr.cfg.ray_compat[hdr.clip.edge_id as usize]
                    .bit_and(&hdr.clip.contains_active)
                    .without_bit(hdr.cfg.origin_bit);
                let found = compat
                    .next_set_from(hdr.clip.contains_edge)
                    .filter(|&e| e < hdr.cfg.num_edges);
                let Some(e) = found else {
                    hdr.clip.contains_step = 3;
                    continue;
                };
                hdr.clip.contains_edge = e;
                hdr.clip.contains_step = 2;
                if let Some(st) = ensure_line(hdr, mem, e, LINE_CALLER_CONTAINS_RAY, out_req) {
                    return st;
                }
                if hdr.clip.phase != PHASE_CONTAINS_STEP {
                    return ATLAS_OK;
                }
            }

            2 => {
                let e = hdr.clip.contains_edge;
                let Some(le) = mem.line_slice(e) else {
                    return ATLAS_ERR_INVALID;
                };
                if !limbs::iv_straddles_zero(&le[0].c[0])
                    || !limbs::iv_straddles_zero(&le[1].c[0])
                {
                    return finish_contains(hdr, true);
                }
                hdr.clip.contains_edge = e + 1;
                hdr.clip.contains_step = 1;
            }

            3 => {
                if (hdr.counts.line_zero_mask[hdr.clip.edge_id as usize] & 4) == 0
                    || hdr.clip.contains_active.count_ones() < 2
                {
                    return finish_contains(hdr, false);
                }
                hdr.clip.contains_edge = 0;
                hdr.clip.contains_homog_len = 0;
                hdr.clip.contains_step = 4;
            }

            4 => {
                let active = hdr.clip.contains_active.without_bit(hdr.cfg.origin_bit);
                let found = active
                    .next_set_from(hdr.clip.contains_edge)
                    .filter(|&e| e < hdr.cfg.num_edges);
                let Some(e) = found else {
                    if hdr.clip.contains_homog_len < 2 {
                        return finish_contains(hdr, false);
                    }
                    hdr.clip.contains_i = 0;
                    hdr.clip.contains_j = 1;
                    hdr.clip.contains_step = 6;
                    continue;
                };
                hdr.clip.contains_edge = e;
                hdr.clip.contains_step = 5;
                if let Some(st) = ensure_line(hdr, mem, e, LINE_CALLER_CONTAINS_HOMOG, out_req) {
                    return st;
                }
                if hdr.clip.phase != PHASE_CONTAINS_STEP {
                    return ATLAS_OK;
                }
            }

            5 => {
                let e = hdr.clip.contains_edge;
                if (hdr.counts.line_zero_mask[e as usize] & 4) != 0 {
                    let hlen = hdr.clip.contains_homog_len as usize;
                    if hlen < ATLAS_MI_MAX_EDGES {
                        hdr.clip.contains_homog[hlen] = e;
                        hdr.clip.contains_homog_len += 1;
                    }
                }
                hdr.clip.contains_edge = e + 1;
                hdr.clip.contains_step = 4;
            }

            6 => {
                let c = &mut hdr.clip;
                let one = c.contains_homog[c.contains_i as usize];
                let two = c.contains_homog[c.contains_j as usize];
                let (Some(a), Some(b)) = (mem.line_slice(one), mem.line_slice(two)) else {
                    return ATLAS_ERR_INVALID;
                };
                let (p, q, r, s) = (&a[0].c[0], &b[1].c[0], &a[1].c[0], &b[0].c[0]);
                if !(limbs::iv_is_zero(p)
                    || limbs::iv_is_zero(q)
                    || limbs::iv_is_zero(r)
                    || limbs::iv_is_zero(s))
                {
                    let st = step_iv_mul(
                        &mut hdr.fb,
                        p,
                        q,
                        &mut c.inc_left,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.contains_step = 7;
                } else {
                    c.contains_step = 10;
                }
            }

            7 => {
                let c = &mut hdr.clip;
                let one = c.contains_homog[c.contains_i as usize];
                let two = c.contains_homog[c.contains_j as usize];
                let (Some(a), Some(b)) = (mem.line_slice(one), mem.line_slice(two)) else {
                    return ATLAS_ERR_INVALID;
                };
                let st = step_iv_mul(
                    &mut hdr.fb,
                    &a[1].c[0],
                    &b[0].c[0],
                    &mut c.inc_right,
                    reply.take(),
                    out_req,
                );
                if st != ATLAS_OK {
                    return st;
                }
                c.contains_step = 8;
            }

            8 => {
                let c = &mut hdr.clip;
                if !(limbs::iv_is_zero(&c.inc_left) || limbs::iv_is_zero(&c.inc_right)) {
                    limbs::iv_neg(&c.inc_right, &mut c.inc_neg_r);
                    c.contains_step = 9;
                } else {
                    c.contains_step = 10;
                }
            }

            9 => {
                let c = &mut hdr.clip;
                let st = step_iv_add(
                    &mut hdr.fb,
                    &c.inc_left,
                    &c.inc_neg_r,
                    &mut c.g_pair,
                    reply.take(),
                    out_req,
                );
                if st != ATLAS_OK {
                    return st;
                }
                c.contains_step = 13;
            }

            10 => {
                let c = &mut hdr.clip;
                let one = c.contains_homog[c.contains_i as usize];
                let two = c.contains_homog[c.contains_j as usize];
                let z_one = hdr.counts.line_zero_mask[one as usize];
                let z_two = hdr.counts.line_zero_mask[two as usize];
                if (z_one & 1) != 0 || (z_two & 2) != 0 {
                    c.contains_t0_z = 1;
                } else {
                    c.contains_t0_z = 0;
                    let (Some(a), Some(b)) = (mem.line_slice(one), mem.line_slice(two)) else {
                        return ATLAS_ERR_INVALID;
                    };
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &a[0],
                        &b[1],
                        &mut c.t0,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                }
                c.contains_step = 11;
            }

            11 => {
                let c = &mut hdr.clip;
                let one = c.contains_homog[c.contains_i as usize];
                let two = c.contains_homog[c.contains_j as usize];
                let z_one = hdr.counts.line_zero_mask[one as usize];
                let z_two = hdr.counts.line_zero_mask[two as usize];
                if (z_one & 2) != 0 || (z_two & 1) != 0 {
                    c.contains_t1_z = 1;
                } else {
                    c.contains_t1_z = 0;
                    let (Some(a), Some(b)) = (mem.line_slice(one), mem.line_slice(two)) else {
                        return ATLAS_ERR_INVALID;
                    };
                    let st = step_jet_mul(
                        &mut hdr.fb,
                        &a[1],
                        &b[0],
                        &mut c.t1,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                }
                c.contains_step = 12;
            }

            12 => {
                let c = &mut hdr.clip;
                if c.contains_t0_z != 0 {
                    if c.contains_t1_z != 0 {
                        c.g_pair = AtlasDecIv80::NEG_ZERO;
                    } else {
                        limbs::iv_neg(&c.t1.c[0], &mut c.g_pair);
                    }
                } else if c.contains_t1_z != 0 {
                    if jets::jet_is_zero(&c.t0) {
                        c.g_pair = AtlasDecIv80::NEG_ZERO;
                    } else {
                        c.g_pair = c.t0.c[0];
                    }
                } else {
                    let st = step_jet_sub(
                        &mut hdr.fb,
                        &c.t0,
                        &c.t1,
                        &mut c.t2,
                        reply.take(),
                        out_req,
                    );
                    if st != ATLAS_OK {
                        return st;
                    }
                    c.g_pair = c.t2.c[0];
                }
                c.contains_step = 13;
            }

            13 => {
                let c = &mut hdr.clip;
                if !limbs::iv_straddles_zero(&c.g_pair) {
                    return finish_contains(hdr, true);
                }
                c.contains_j += 1;
                if c.contains_j >= c.contains_homog_len {
                    c.contains_i += 1;
                    c.contains_j = c.contains_i + 1;
                }
                if c.contains_j >= c.contains_homog_len {
                    return finish_contains(hdr, false);
                }
                c.contains_step = 6;
            }

            _ => return ATLAS_ERR_INVALID,
        }
    }
}
