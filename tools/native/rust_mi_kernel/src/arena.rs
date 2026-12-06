//! Caller-owned slab arena, open-addressed state tables, polygon buffers, and
//! resumable arithmetic step helpers for `atlas_mi_kernel`.

use core::mem::{align_of, size_of};
use core::ptr;

use crate::abi::*;
use crate::jets;
use crate::limbs;

pub const ARENA_MAGIC: u64 = 0x4154_4C41_534D_4932; // "ATLASMI2"

pub const STATE_READY: u32 = 0;
pub const STATE_RUNNING: u32 = 1;
pub const STATE_PAUSED_YIELD: u32 = 2;
pub const STATE_FINISHED_OK: u32 = 3;
pub const STATE_FINISHED_ERR: u32 = 4;

pub const STAGE_CHECK_ZERO_VEL: u32 = 0;
pub const STAGE_CLIP_EDGES: u32 = 1;
pub const STAGE_FLOW_CLIP: u32 = 2;
pub const STAGE_FLOW_ANNULAR: u32 = 3;
pub const STAGE_FLOW_COMBINE: u32 = 4;
pub const STAGE_DONE: u32 = 5;

pub const EDGE_FLAG_VOXEL: u32 = 1 << 0;
pub const EDGE_FLAG_COINCIDENT_START: u32 = 1 << 1;
pub const EDGE_FLAG_RECT: u32 = 1 << 2;

pub const CFG_FLAG_HAS_FIXED_RECT_COORDS: u32 = 1 << 0;
pub const CFG_FLAG_TOP_R2_POS: u32 = 1 << 1;
pub const CFG_FLAG_BOT_R2_POS: u32 = 1 << 2;

pub const REPLY_OK: i32 = 0;
pub const REPLY_BOOL_TRUE: i32 = 1;
pub const REPLY_SIGN_TRUE: i32 = 2;
pub const REPLY_SIGN_FALSE: i32 = 3;
pub const REPLY_NONE: i32 = 4;

pub const REPLY_HAS_JET_OUT: u32 = 1 << 0;
pub const REPLY_HAS_LINE_OUT: u32 = 1 << 1;
pub const REPLY_SET_SIGN: u32 = 1 << 2;
pub const REPLY_SIGN_VAL: u32 = 1 << 3;
pub const REPLY_HAS_CROSSING_OUT: u32 = 1 << 4;
pub const REPLY_COINCIDENT_START: u32 = 1 << 5;

// Circular lease & disk tighten yield codes (`r3` §2)
pub const YIELD_CIRCULAR_ENTER: i32 = 17;
pub const YIELD_CIRCULAR_EXIT: i32 = 21;
pub const YIELD_DISK_TIGHTEN_WORK: i32 = 22;

// Fallback sub-operation IDs for ATLAS_YIELD_DECIMAL_FALLBACK (aux_u32)
pub const FB_OP_IV_ADD: u32 = 1;
pub const FB_OP_IV_SUB: u32 = 2;
pub const FB_OP_IV_MUL: u32 = 3;
pub const FB_OP_IV_DIV: u32 = 4;
pub const FB_OP_JET_ADD: u32 = 5;
pub const FB_OP_JET_SUB: u32 = 6;
pub const FB_OP_JET_MUL: u32 = 7;
pub const FB_OP_JET_DIV: u32 = 8;
pub const FB_OP_JET_SQRT: u32 = 9;
pub const FB_OP_JET_SCALE_IV: u32 = 10;
pub const FB_OP_REC_LE_R2: u32 = 11;

pub const ANN_FLAG_DOT_READY: u32 = 1 << 0;
pub const ANN_FLAG_NORM_READY: u32 = 1 << 1;
pub const ANN_FLAG_EDGE_STAGE_SHIFT: u32 = 2;
pub const ANN_FLAG_EDGE_STAGE_MASK: u32 = 3 << 2;

pub const PROVED_FALSE: u8 = 0;
pub const PROVED_TRUE: u8 = 1;
pub const PROVED_NONE: u8 = 2;

pub const ON_CUT_NONE: u8 = 0;
pub const ON_CUT_PREV: u8 = 1;
pub const ON_CUT_CURR: u8 = 2;

pub const CONTAINS_CACHE_LEN: usize = 64;

pub const ZERO_REC: AtlasDec80Rec = AtlasDec80Rec { v: [0; 11] };
pub const ONE_REC: AtlasDec80Rec = AtlasDec80Rec {
    v: [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
};
pub const TWO_REC: AtlasDec80Rec = AtlasDec80Rec {
    v: [0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0],
};
pub const FOUR_REC: AtlasDec80Rec = AtlasDec80Rec {
    v: [0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0],
};
pub const NEG_ONE_REC: AtlasDec80Rec = AtlasDec80Rec {
    v: [1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0],
};

pub const NEG_ZERO_REC: AtlasDec80Rec = AtlasDec80Rec::NEG_ZERO;

pub const ZERO_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: ZERO_REC,
    hi: ZERO_REC,
};
pub const NEG_ZERO_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: NEG_ZERO_REC,
    hi: NEG_ZERO_REC,
};
pub const ONE_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: ONE_REC,
    hi: ONE_REC,
};
pub const TWO_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: TWO_REC,
    hi: TWO_REC,
};
pub const FOUR_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: FOUR_REC,
    hi: FOUR_REC,
};
pub const NEG_ONE_IV: AtlasDecIv80 = AtlasDecIv80 {
    lo: NEG_ONE_REC,
    hi: NEG_ONE_REC,
};

pub const ZERO_JET: AtlasJet80 = AtlasJet80 { c: [ZERO_IV; 13] };
pub const NEG_ZERO_JET: AtlasJet80 = AtlasJet80 {
    c: [NEG_ZERO_IV; 13],
};
pub const ONE_JET: AtlasJet80 = AtlasJet80 {
    c: [
        ONE_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV, ZERO_IV,
        ZERO_IV, ZERO_IV, ZERO_IV,
    ],
};

#[inline]
pub fn make_constant_iv_jet(iv: &AtlasDecIv80, out: &mut AtlasJet80) {
    jets::jet_zero(out);
    out.c[0] = *iv;
}

#[inline]
pub fn bitset_empty() -> AtlasEdgeBitset {
    AtlasEdgeBitset { w: [0; 4] }
}

#[inline]
pub fn bitset_contains(b: &AtlasEdgeBitset, id: u32) -> bool {
    if id >= ATLAS_MI_MAX_EDGES as u32 {
        return false;
    }
    let idx = (id >> 6) as usize;
    let bit = id & 63;
    ((b.w[idx] >> bit) & 1) != 0
}

#[inline]
pub fn bitset_set(b: &mut AtlasEdgeBitset, id: u32) {
    if id < ATLAS_MI_MAX_EDGES as u32 {
        let idx = (id >> 6) as usize;
        let bit = id & 63;
        b.w[idx] |= 1u64 << bit;
    }
}

#[inline]
pub fn bitset_clear(b: &mut AtlasEdgeBitset, id: u32) {
    if id < ATLAS_MI_MAX_EDGES as u32 {
        let idx = (id >> 6) as usize;
        let bit = id & 63;
        b.w[idx] &= !(1u64 << bit);
    }
}

#[inline]
pub fn bitset_and(a: &AtlasEdgeBitset, b: &AtlasEdgeBitset) -> AtlasEdgeBitset {
    AtlasEdgeBitset {
        w: [a.w[0] & b.w[0], a.w[1] & b.w[1], a.w[2] & b.w[2], a.w[3] & b.w[3]],
    }
}

#[inline]
pub fn bitset_eq(a: &AtlasEdgeBitset, b: &AtlasEdgeBitset) -> bool {
    a.w[0] == b.w[0] && a.w[1] == b.w[1] && a.w[2] == b.w[2] && a.w[3] == b.w[3]
}

#[inline]
pub fn bitset_popcount(b: &AtlasEdgeBitset) -> u32 {
    b.w[0].count_ones() + b.w[1].count_ones() + b.w[2].count_ones() + b.w[3].count_ones()
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasPolyVertex {
    pub x_slot: u32,
    pub y_slot: u32,
    pub active: AtlasEdgeBitset,
}

#[repr(C)]
#[derive(Clone, Copy, PartialEq, Eq)]
pub struct GuardKey {
    pub edge_id: u32,
    pub poly_index: u32,
    pub poly_count: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct SignEntry {
    pub key: GuardKey,
    pub val: u8,
    pub _pad: [u8; 3],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct ContainsCacheEntry {
    pub active: AtlasEdgeBitset,
    pub edge_id: u32,
    pub res: u8,
    pub valid: u8,
    pub _pad: [u8; 2],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct ArenaLayout {
    pub header_bytes: usize,
    pub lines_off: usize,
    pub poly_off: usize,
    pub jet_pool_off: usize,
    pub ref_keys_off: usize,
    pub ref_vals_off: usize,
    pub ref_buckets_off: usize,
    pub sign_entries_off: usize,
    pub sign_buckets_off: usize,
    pub ann_dots_off: usize,
    pub ann_norms_off: usize,
    pub ann_edge_dx_off: usize,
    pub ann_edge_dy_off: usize,
    pub ann_edge_a_off: usize,
    pub ann_edge_b_off: usize,
    pub ann_flags_off: usize,
    pub total_bytes: usize,
    pub num_edges: u32,
    pub max_poly_verts: u32,
    pub ref_cap: u32,
    pub ref_bucket_cap: u32,
    pub sign_cap: u32,
    pub sign_bucket_cap: u32,
    pub jet_pool_cap: u32,
    pub _pad: u32,
}

#[inline]
const fn align_up_8(v: usize) -> Option<usize> {
    match v.checked_add(7) {
        Some(x) => Some(x & !7usize),
        None => None,
    }
}

pub fn compute_layout(
    num_edges: u32,
    max_poly_verts: u32,
    ref_cap: u32,
    jet_pool_cap: u32,
) -> Option<ArenaLayout> {
    if num_edges == 0
        || num_edges as usize > ATLAS_MI_MAX_EDGES
        || max_poly_verts == 0
        || ref_cap == 0
        || jet_pool_cap == 0
    {
        return None;
    }

    let ref_bucket_cap = ref_cap.checked_mul(2)?.checked_next_power_of_two()?;
    let sign_cap = ref_cap.max(64).checked_mul(2)?;
    let sign_bucket_cap = sign_cap.checked_mul(2)?.checked_next_power_of_two()?;

    let mut off = align_up_8(size_of::<AtlasArenaHeader>())?;

    let lines_off = off;
    off = align_up_8(
        off.checked_add(
            (num_edges as usize)
                .checked_mul(3)?
                .checked_mul(size_of::<AtlasJet80>())?,
        )?,
    )?;

    let poly_off = off;
    off = align_up_8(
        off.checked_add(
            3usize
                .checked_mul(max_poly_verts as usize)?
                .checked_mul(size_of::<AtlasPolyVertex>())?,
        )?,
    )?;

    let jet_pool_off = off;
    off = align_up_8(
        off.checked_add((jet_pool_cap as usize).checked_mul(size_of::<AtlasJet80>())?)?,
    )?;

    let ref_keys_off = off;
    off = align_up_8(
        off.checked_add((ref_cap as usize).checked_mul(size_of::<GuardKey>())?)?,
    )?;

    let ref_vals_off = off;
    off = align_up_8(
        off.checked_add((ref_cap as usize).checked_mul(size_of::<AtlasJet80>())?)?,
    )?;

    let ref_buckets_off = off;
    off = align_up_8(
        off.checked_add((ref_bucket_cap as usize).checked_mul(size_of::<u32>())?)?,
    )?;

    let sign_entries_off = off;
    off = align_up_8(
        off.checked_add((sign_cap as usize).checked_mul(size_of::<SignEntry>())?)?,
    )?;

    let sign_buckets_off = off;
    off = align_up_8(
        off.checked_add((sign_bucket_cap as usize).checked_mul(size_of::<u32>())?)?,
    )?;

    let pv = max_poly_verts as usize;
    let pv_jets = pv.checked_mul(size_of::<AtlasJet80>())?;

    let ann_dots_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;
    let ann_norms_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;
    let ann_edge_dx_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;
    let ann_edge_dy_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;
    let ann_edge_a_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;
    let ann_edge_b_off = off;
    off = align_up_8(off.checked_add(pv_jets)?)?;

    let ann_flags_off = off;
    off = align_up_8(off.checked_add(pv.checked_mul(size_of::<u32>())?)?)?;

    Some(ArenaLayout {
        header_bytes: lines_off,
        lines_off,
        poly_off,
        jet_pool_off,
        ref_keys_off,
        ref_vals_off,
        ref_buckets_off,
        sign_entries_off,
        sign_buckets_off,
        ann_dots_off,
        ann_norms_off,
        ann_edge_dx_off,
        ann_edge_dy_off,
        ann_edge_a_off,
        ann_edge_b_off,
        ann_flags_off,
        total_bytes: off,
        num_edges,
        max_poly_verts,
        ref_cap,
        ref_bucket_cap,
        sign_cap,
        sign_bucket_cap,
        jet_pool_cap,
        _pad: 0,
    })
}

#[repr(C)]
pub struct ArenaCounts {
    pub line_ready: AtlasEdgeBitset,
    pub coincident_start_mask: AtlasEdgeBitset,
    pub voxel_mask: AtlasEdgeBitset,
    pub jet_pool_used: u32,
    pub ref_count: u32,
    pub sign_count: u32,
    pub _pad: u32,
}

#[repr(C)]
pub struct FallbackState {
    pub active: u8,
    pub op: u8,
    pub _pad: [u8; 6],
}

#[repr(C)]
pub struct ClipFrame {
    pub phase: u8,
    pub need_line_caller: u8,
    pub contains_caller: u8,
    pub eval_step: u8,
    pub guard_step: u8,
    pub contains_step: u8,
    pub ix_step: u8,
    pub interp_step: u8,
    pub in_buf: u8,
    pub out_buf: u8,
    pub is_pre: u8,
    pub tag_last: u8,
    pub skip_on_cut: u8,
    pub old_inside: u8,
    pub cur_inside: u8,
    pub proved: u8,
    pub on_cut: u8,
    pub l0_z: u8,
    pub l1_z: u8,
    pub l2_z: u8,
    pub old_is_z: u8,
    pub cur_is_z: u8,
    pub zero_start: u8,
    pub guard_plain: u8,
    pub guard_in_signs: u8,
    pub guard_sign_val: u8,
    pub contains_res: u8,
    pub ix_p0_jz: u8,
    pub ix_q0_jz: u8,
    pub ix_px_jz: u8,
    pub ix_qx_jz: u8,
    pub _pad0: [u8; 1],
    pub edge_id: u32,
    pub need_line_edge: u32,
    pub in_len: u32,
    pub out_len: u32,
    pub v_idx: u32,
    pub keep_pool_base: u32,
    pub contains_edge: u32,
    pub contains_i: u32,
    pub contains_j: u32,
    pub contains_homog_len: u32,
    pub contains_homog: [u32; ATLAS_MI_MAX_EDGES],
    pub ix_word: u32,
    pub ix_rem_words: u64,
    pub ix_edge: u32,
    pub _pad1: u32,
    pub cross_active: AtlasEdgeBitset,
    pub contains_active: AtlasEdgeBitset,
    pub cur_pt: AtlasPolyVertex,
    pub prev_pt: AtlasPolyVertex,
    pub old_jet: AtlasJet80,
    pub cur_jet: AtlasJet80,
    pub ref_jet: AtlasJet80,
    pub cross_x: AtlasJet80,
    pub cross_y: AtlasJet80,
    pub g_prod: AtlasDecIv80,
    pub g_mean: AtlasDecIv80,
    pub g_pair: AtlasDecIv80,
    pub inc_left: AtlasDecIv80,
    pub inc_right: AtlasDecIv80,
    pub inc_neg_r: AtlasDecIv80,
    pub t0: AtlasJet80,
    pub t1: AtlasJet80,
    pub t2: AtlasJet80,
    pub t3: AtlasJet80,
    pub t4: AtlasJet80,
}

#[repr(C)]
pub struct AnnularFrame {
    pub phase: u8,
    pub sub_step: u8,
    pub ran: u8,
    pub disk_idx: u8,
    pub poly_buf: u8,
    pub lo_c: u8,
    pub hi_c: u8,
    pub arc_a_circle: u8,
    pub arc_b_circle: u8,
    pub arc_caller: u8,
    pub dot_caller: u8,
    pub norm_caller: u8,
    pub clamp_branch: u8,
    pub interior: u8,
    pub dot_i_le: u8,
    pub _pad0: u8,
    pub n_poly: u32,
    pub rect_tag_count: u32,
    pub edge_idx: u32,
    pub j_idx: u32,
    pub dot_target: u32,
    pub norm_target: u32,
    pub i_start: u32,
    pub i_end: u32,
    pub arc_ia: u32,
    pub arc_ib: u32,
    pub r2_iv: AtlasDecIv80,
    pub r2_third_iv: AtlasDecIv80,
    pub radius_jet: AtlasJet80,
    pub total0: AtlasJet80,
    pub total1: AtlasJet80,
    pub outer0: AtlasJet80,
    pub outer1: AtlasJet80,
    pub inner0: AtlasJet80,
    pub inner1: AtlasJet80,
    pub ax: AtlasJet80,
    pub ay: AtlasJet80,
    pub bx: AtlasJet80,
    pub by: AtlasJet80,
    pub lo: AtlasJet80,
    pub hi: AtlasJet80,
    pub root0: AtlasJet80,
    pub root1: AtlasJet80,
    pub start_x: AtlasJet80,
    pub start_y: AtlasJet80,
    pub end_x: AtlasJet80,
    pub end_y: AtlasJet80,
    pub arc_ax: AtlasJet80,
    pub arc_ay: AtlasJet80,
    pub arc_bx: AtlasJet80,
    pub arc_by: AtlasJet80,
    pub t0: AtlasJet80,
    pub t1: AtlasJet80,
    pub t2: AtlasJet80,
    pub t3: AtlasJet80,
    pub t4: AtlasJet80,
    pub t5: AtlasJet80,
    pub iv_t0: AtlasDecIv80,
    pub iv_t1: AtlasDecIv80,
    pub iv_t2: AtlasDecIv80,
    pub iv_t3: AtlasDecIv80,
    pub iv_t4: AtlasDecIv80,
}

#[repr(C)]
pub struct AtlasArenaHeader {
    pub magic: u64,
    pub abi_version: u32,
    pub state: u32,
    pub layout: ArenaLayout,
    pub cfg: AtlasLeafConfig,
    pub pass_in: AtlasLeafPassInput,
    pub stage: u32,
    pub clip_idx: u32,
    pub flow_idx: u32,
    pub saved_poly_buf: u8,
    pub _pad_u8: [u8; 3],
    pub saved_poly_len: u32,
    pub counts: ArenaCounts,
    pub fb: FallbackState,
    pub flux0: AtlasJet80,
    pub flux1: AtlasJet80,
    pub contains_cache: [ContainsCacheEntry; CONTAINS_CACHE_LEN],
    pub clip: ClipFrame,
    pub ann: AnnularFrame,
}

#[derive(Clone, Copy)]
pub struct ArenaMem {
    pub base: *mut u8,
    pub layout: ArenaLayout,
}

impl ArenaMem {
    #[inline]
    pub fn line_slice(&self, edge_id: u32) -> Option<&[AtlasJet80; 3]> {
        if edge_id >= self.layout.num_edges {
            return None;
        }
        let off = self.layout.lines_off + (edge_id as usize) * 3 * size_of::<AtlasJet80>();
        unsafe { Some(&*(self.base.add(off) as *const [AtlasJet80; 3])) }
    }

    #[inline]
    pub fn line_slice_mut(&self, edge_id: u32) -> Option<&mut [AtlasJet80; 3]> {
        if edge_id >= self.layout.num_edges {
            return None;
        }
        let off = self.layout.lines_off + (edge_id as usize) * 3 * size_of::<AtlasJet80>();
        unsafe { Some(&mut *(self.base.add(off) as *mut [AtlasJet80; 3])) }
    }

    #[inline]
    pub fn poly_buf(&self, buf_id: u8) -> Option<&[AtlasPolyVertex]> {
        if buf_id >= 3 {
            return None;
        }
        let cap = self.layout.max_poly_verts as usize;
        let off = self.layout.poly_off + (buf_id as usize) * cap * size_of::<AtlasPolyVertex>();
        unsafe {
            Some(core::slice::from_raw_parts(
                self.base.add(off) as *const AtlasPolyVertex,
                cap,
            ))
        }
    }

    #[inline]
    pub fn poly_buf_mut(&self, buf_id: u8) -> Option<&mut [AtlasPolyVertex]> {
        if buf_id >= 3 {
            return None;
        }
        let cap = self.layout.max_poly_verts as usize;
        let off = self.layout.poly_off + (buf_id as usize) * cap * size_of::<AtlasPolyVertex>();
        unsafe {
            Some(core::slice::from_raw_parts_mut(
                self.base.add(off) as *mut AtlasPolyVertex,
                cap,
            ))
        }
    }

    #[inline]
    pub fn jet(&self, slot: u32) -> Option<&AtlasJet80> {
        if slot >= self.layout.jet_pool_cap {
            return None;
        }
        let off = self.layout.jet_pool_off + (slot as usize) * size_of::<AtlasJet80>();
        unsafe { Some(&*(self.base.add(off) as *const AtlasJet80)) }
    }

    #[inline]
    pub fn jet_mut(&self, slot: u32) -> Option<&mut AtlasJet80> {
        if slot >= self.layout.jet_pool_cap {
            return None;
        }
        let off = self.layout.jet_pool_off + (slot as usize) * size_of::<AtlasJet80>();
        unsafe { Some(&mut *(self.base.add(off) as *mut AtlasJet80)) }
    }

    #[inline]
    pub fn jet_pool_mut(&self) -> &mut [AtlasJet80] {
        unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.jet_pool_off) as *mut AtlasJet80,
                self.layout.jet_pool_cap as usize,
            )
        }
    }

    #[inline]
    pub fn alloc_jet(&self, counts: &mut ArenaCounts) -> Result<u32, i32> {
        if counts.jet_pool_used >= self.layout.jet_pool_cap {
            return Err(ATLAS_ERR_ARENA_SPACE);
        }
        let slot = counts.jet_pool_used;
        counts.jet_pool_used += 1;
        Ok(slot)
    }

    #[inline]
    pub fn alloc_jet_with(&self, counts: &mut ArenaCounts, val: &AtlasJet80) -> Result<u32, i32> {
        let slot = self.alloc_jet(counts)?;
        if let Some(dst) = self.jet_mut(slot) {
            *dst = *val;
            Ok(slot)
        } else {
            Err(ATLAS_ERR_ARENA_SPACE)
        }
    }

    /// Compact live slots >= `keep_base` used by `poly[out_buf][0..out_len]` into `[keep_base .. keep_base + k)`.
    pub fn compact_poly_jets(
        &self,
        counts: &mut ArenaCounts,
        out_buf: u8,
        out_len: u32,
        keep_base: u32,
    ) -> i32 {
        let Some(verts) = self.poly_buf_mut(out_buf) else {
            return ATLAS_ERR_INVALID;
        };
        let n = out_len as usize;
        if n > verts.len() {
            return ATLAS_ERR_POLY_CAP;
        }
        let mut distinct: u32 = 0;
        for i in 0..n {
            for coord in 0..2 {
                let s = if coord == 0 {
                    verts[i].x_slot
                } else {
                    verts[i].y_slot
                };
                if s < keep_base {
                    continue;
                }
                let mut seen = false;
                for j in 0..=i {
                    if j < i {
                        if verts[j].x_slot == s || verts[j].y_slot == s {
                            seen = true;
                            break;
                        }
                    } else if coord == 1 && verts[j].x_slot == s {
                        seen = true;
                        break;
                    }
                }
                if !seen {
                    distinct += 1;
                }
            }
        }
        let target_end = keep_base + distinct;
        let pool = self.jet_pool_mut();

        for dst_slot in keep_base..target_end {
            let mut dst_used = false;
            for i in 0..n {
                if verts[i].x_slot == dst_slot || verts[i].y_slot == dst_slot {
                    dst_used = true;
                    break;
                }
            }
            if dst_used {
                continue;
            }
            let mut move_src = u32::MAX;
            for i in 0..n {
                if verts[i].x_slot >= target_end {
                    move_src = verts[i].x_slot;
                    break;
                }
                if verts[i].y_slot >= target_end {
                    move_src = verts[i].y_slot;
                    break;
                }
            }
            if move_src == u32::MAX {
                break;
            }
            if (move_src as usize) >= pool.len() || (dst_slot as usize) >= pool.len() {
                return ATLAS_ERR_ARENA_SPACE;
            }
            pool[dst_slot as usize] = pool[move_src as usize];
            for i in 0..n {
                if verts[i].x_slot == move_src {
                    verts[i].x_slot = dst_slot;
                }
                if verts[i].y_slot == move_src {
                    verts[i].y_slot = dst_slot;
                }
            }
        }
        counts.jet_pool_used = target_end;
        ATLAS_OK
    }

    #[inline]
    pub fn ann_flags(&self) -> &[u32] {
        unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.ann_flags_off) as *const u32,
                self.layout.max_poly_verts as usize,
            )
        }
    }

    #[inline]
    pub fn ann_flags_mut(&self) -> &mut [u32] {
        unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.ann_flags_off) as *mut u32,
                self.layout.max_poly_verts as usize,
            )
        }
    }

    #[inline]
    pub fn ann_jet_slice(&self, off: usize) -> &[AtlasJet80] {
        unsafe {
            core::slice::from_raw_parts(
                self.base.add(off) as *const AtlasJet80,
                self.layout.max_poly_verts as usize,
            )
        }
    }

    #[inline]
    pub fn ann_jet_slice_mut(&self, off: usize) -> &mut [AtlasJet80] {
        unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(off) as *mut AtlasJet80,
                self.layout.max_poly_verts as usize,
            )
        }
    }

    pub fn clear_refs(&self, counts: &mut ArenaCounts) {
        counts.ref_count = 0;
        unsafe {
            ptr::write_bytes(
                self.base.add(self.layout.ref_buckets_off),
                0xFF,
                (self.layout.ref_bucket_cap as usize) * size_of::<u32>(),
            );
        }
    }

    pub fn clear_signs(&self, counts: &mut ArenaCounts) {
        counts.sign_count = 0;
        unsafe {
            ptr::write_bytes(
                self.base.add(self.layout.sign_buckets_off),
                0xFF,
                (self.layout.sign_bucket_cap as usize) * size_of::<u32>(),
            );
        }
    }

    #[inline]
    fn hash_key(k: &GuardKey) -> u32 {
        let mut h = k.edge_id.wrapping_mul(0x9E37_79B1);
        h ^= k.poly_index.wrapping_mul(0x85EB_CA77);
        h ^= k.poly_count.wrapping_mul(0xC2B2_AE3D);
        h ^= h >> 16;
        h = h.wrapping_mul(0x7FEB_352D);
        h ^= h >> 15;
        h
    }

    pub fn ref_get(&self, counts: &ArenaCounts, key: GuardKey, out: &mut AtlasJet80) -> bool {
        let bcap = self.layout.ref_bucket_cap as usize;
        if bcap == 0 || counts.ref_count == 0 {
            return false;
        }
        let buckets = unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.ref_buckets_off) as *const u32,
                bcap,
            )
        };
        let keys = unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.ref_keys_off) as *const GuardKey,
                self.layout.ref_cap as usize,
            )
        };
        let vals = unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.ref_vals_off) as *const AtlasJet80,
                self.layout.ref_cap as usize,
            )
        };
        let mask = bcap - 1;
        let mut idx = (Self::hash_key(&key) as usize) & mask;
        for _ in 0..bcap {
            let slot = buckets[idx];
            if slot == u32::MAX {
                return false;
            }
            if (slot as usize) < (counts.ref_count as usize) && keys[slot as usize] == key {
                *out = vals[slot as usize];
                return true;
            }
            idx = (idx + 1) & mask;
        }
        false
    }

    pub fn ref_insert(&self, counts: &mut ArenaCounts, key: GuardKey, val: &AtlasJet80) -> i32 {
        let bcap = self.layout.ref_bucket_cap as usize;
        if bcap == 0 {
            return ATLAS_ERR_INVALID;
        }
        let buckets = unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.ref_buckets_off) as *mut u32,
                bcap,
            )
        };
        let keys = unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.ref_keys_off) as *mut GuardKey,
                self.layout.ref_cap as usize,
            )
        };
        let vals = unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.ref_vals_off) as *mut AtlasJet80,
                self.layout.ref_cap as usize,
            )
        };
        let mask = bcap - 1;
        let mut idx = (Self::hash_key(&key) as usize) & mask;
        for _ in 0..bcap {
            let slot = buckets[idx];
            if slot == u32::MAX {
                if counts.ref_count >= self.layout.ref_cap {
                    return ATLAS_ERR_ARENA_SPACE;
                }
                let new_slot = counts.ref_count;
                counts.ref_count += 1;
                keys[new_slot as usize] = key;
                vals[new_slot as usize] = *val;
                buckets[idx] = new_slot;
                return ATLAS_OK;
            }
            if (slot as usize) < (counts.ref_count as usize) && keys[slot as usize] == key {
                vals[slot as usize] = *val;
                return ATLAS_OK;
            }
            idx = (idx + 1) & mask;
        }
        ATLAS_ERR_ARENA_SPACE
    }

    pub fn sign_get(&self, counts: &ArenaCounts, key: GuardKey) -> Option<bool> {
        let bcap = self.layout.sign_bucket_cap as usize;
        if bcap == 0 || counts.sign_count == 0 {
            return None;
        }
        let buckets = unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.sign_buckets_off) as *const u32,
                bcap,
            )
        };
        let entries = unsafe {
            core::slice::from_raw_parts(
                self.base.add(self.layout.sign_entries_off) as *const SignEntry,
                self.layout.sign_cap as usize,
            )
        };
        let mask = bcap - 1;
        let mut idx = (Self::hash_key(&key) as usize) & mask;
        for _ in 0..bcap {
            let slot = buckets[idx];
            if slot == u32::MAX {
                return None;
            }
            if (slot as usize) < (counts.sign_count as usize)
                && entries[slot as usize].key == key
            {
                return Some(entries[slot as usize].val != 0);
            }
            idx = (idx + 1) & mask;
        }
        None
    }

    pub fn sign_insert(&self, counts: &mut ArenaCounts, key: GuardKey, val: bool) -> i32 {
        let bcap = self.layout.sign_bucket_cap as usize;
        if bcap == 0 {
            return ATLAS_ERR_INVALID;
        }
        let buckets = unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.sign_buckets_off) as *mut u32,
                bcap,
            )
        };
        let entries = unsafe {
            core::slice::from_raw_parts_mut(
                self.base.add(self.layout.sign_entries_off) as *mut SignEntry,
                self.layout.sign_cap as usize,
            )
        };
        let mask = bcap - 1;
        let mut idx = (Self::hash_key(&key) as usize) & mask;
        for _ in 0..bcap {
            let slot = buckets[idx];
            if slot == u32::MAX {
                if counts.sign_count >= self.layout.sign_cap {
                    return ATLAS_ERR_ARENA_SPACE;
                }
                let new_slot = counts.sign_count;
                counts.sign_count += 1;
                entries[new_slot as usize] = SignEntry {
                    key,
                    val: if val { 1 } else { 0 },
                    _pad: [0; 3],
                };
                buckets[idx] = new_slot;
                return ATLAS_OK;
            }
            if (slot as usize) < (counts.sign_count as usize)
                && entries[slot as usize].key == key
            {
                entries[slot as usize].val = if val { 1 } else { 0 };
                return ATLAS_OK;
            }
            idx = (idx + 1) & mask;
        }
        ATLAS_ERR_ARENA_SPACE
    }
}

#[inline]
pub fn clear_yield_req(req: &mut AtlasYieldReq) {
    // Only clear the header and scalar intervals; large jet_a..jet_d (9,152 B) are
    // written explicitly by callers that use them.
    req.yield_code = 0;
    req.edge_id = 0;
    req.poly_index = 0;
    req.poly_count = 0;
    req.aux_u32 = 0;
    req.aux_u32_b = 0;
    req.active = AtlasEdgeBitset::EMPTY;
    req.iv_a = AtlasDecIv80::ZERO;
    req.iv_b = AtlasDecIv80::ZERO;
}

#[inline]
pub fn contains_cache_hash(edge_id: u32, active: &AtlasEdgeBitset) -> usize {
    let mut h = edge_id as u64;
    h ^= active.w[0].wrapping_mul(0x9E37_79B9_7F4A_7C15);
    h ^= active.w[1].wrapping_mul(0xBF58_476D_1CE4_E5B9);
    h ^= active.w[2].wrapping_mul(0x94D0_49BB_1331_11EB);
    h ^= active.w[3].wrapping_mul(0xD6E8_FEB8_6659_FD93);
    ((h ^ (h >> 32)) as usize) & (CONTAINS_CACHE_LEN - 1)
}

#[inline]
pub fn contains_cache_get(
    cc: &[ContainsCacheEntry; CONTAINS_CACHE_LEN],
    edge_id: u32,
    active: &AtlasEdgeBitset,
) -> Option<bool> {
    let slot = contains_cache_hash(edge_id, active);
    let e = &cc[slot];
    if e.valid != 0 && e.edge_id == edge_id && bitset_eq(&e.active, active) {
        Some(e.res != 0)
    } else {
        None
    }
}

#[inline]
pub fn contains_cache_put(
    cc: &mut [ContainsCacheEntry; CONTAINS_CACHE_LEN],
    edge_id: u32,
    active: &AtlasEdgeBitset,
    res: bool,
) {
    let slot = contains_cache_hash(edge_id, active);
    cc[slot] = ContainsCacheEntry {
        active: *active,
        edge_id,
        res: if res { 1 } else { 0 },
        valid: 1,
        _pad: [0; 2],
    };
}

// --- Resumable jet / interval arithmetic wrappers ---

fn consume_fallback_jet(
    fb: &mut FallbackState,
    expected_op: u32,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
) -> i32 {
    let Some(rep) = reply else {
        return ATLAS_ERR_INVALID;
    };
    if fb.op as u32 != expected_op || (rep.flags & REPLY_HAS_JET_OUT) == 0 || rep.status != REPLY_OK {
        return ATLAS_ERR_INVALID;
    }
    *out = rep.jet_out;
    fb.active = 0;
    fb.op = 0;
    ATLAS_OK
}

fn consume_fallback_iv(
    fb: &mut FallbackState,
    expected_op: u32,
    out: &mut AtlasDecIv80,
    reply: Option<&AtlasYieldReply>,
) -> i32 {
    let Some(rep) = reply else {
        return ATLAS_ERR_INVALID;
    };
    if fb.op as u32 != expected_op || (rep.flags & REPLY_HAS_JET_OUT) == 0 || rep.status != REPLY_OK {
        return ATLAS_ERR_INVALID;
    }
    *out = rep.jet_out.c[0];
    fb.active = 0;
    fb.op = 0;
    ATLAS_OK
}

fn emit_fallback_jet(
    fb: &mut FallbackState,
    op: u32,
    a: &AtlasJet80,
    b: Option<&AtlasJet80>,
    iv: Option<&AtlasDecIv80>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    clear_yield_req(out_req);
    out_req.yield_code = ATLAS_YIELD_DECIMAL_FALLBACK;
    out_req.aux_u32 = op;
    out_req.jet_a = *a;
    if let Some(jb) = b {
        out_req.jet_b = *jb;
    }
    if let Some(iv_val) = iv {
        out_req.iv_a = *iv_val;
    }
    fb.active = 1;
    fb.op = op as u8;
    ATLAS_YIELD_DECIMAL_FALLBACK
}

fn emit_fallback_iv(
    fb: &mut FallbackState,
    op: u32,
    a: &AtlasDecIv80,
    b: &AtlasDecIv80,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    clear_yield_req(out_req);
    out_req.yield_code = ATLAS_YIELD_DECIMAL_FALLBACK;
    out_req.aux_u32 = op;
    out_req.iv_a = *a;
    out_req.iv_b = *b;
    fb.active = 1;
    fb.op = op as u8;
    ATLAS_YIELD_DECIMAL_FALLBACK
}

pub fn step_jet_add(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    b: &AtlasJet80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_ADD, out, reply);
    }
    if jets::jet_is_zero(a) {
        *out = *b;
        return ATLAS_OK;
    }
    if jets::jet_is_zero(b) {
        *out = *a;
        return ATLAS_OK;
    }
    let st = jets::jet_add(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_ADD, a, Some(b), None, out_req);
    }
    st
}

pub fn step_jet_sub(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    b: &AtlasJet80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_SUB, out, reply);
    }
    if jets::jet_is_zero(a) {
        return jets::jet_neg(b, out);
    }
    if jets::jet_is_zero(b) {
        *out = *a;
        return ATLAS_OK;
    }
    let st = jets::jet_sub(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_SUB, a, Some(b), None, out_req);
    }
    st
}

pub fn step_jet_mul(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    b: &AtlasJet80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_MUL, out, reply);
    }
    if jets::jet_is_zero(a) || jets::jet_is_zero(b) {
        jets::jet_zero(out);
        return ATLAS_OK;
    }
    let st = jets::jet_mul(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_MUL, a, Some(b), None, out_req);
    }
    st
}

pub fn step_jet_div(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    b: &AtlasJet80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_DIV, out, reply);
    }
    if limbs::iv_straddles_zero(&b.c[0]) {
        return ATLAS_BRANCH;
    }
    let st = jets::jet_div(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_DIV, a, Some(b), None, out_req);
    }
    st
}

pub fn step_jet_sqrt(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_SQRT, out, reply);
    }
    if jets::jet_is_zero(a) {
        jets::jet_zero(out);
        return ATLAS_OK;
    }
    if !limbs::iv_is_pos(&a.c[0]) {
        return ATLAS_BRANCH;
    }
    let st = jets::jet_sqrt(a, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_SQRT, a, None, None, out_req);
    }
    st
}

pub fn step_jet_scale_iv(
    fb: &mut FallbackState,
    a: &AtlasJet80,
    factor: &AtlasDecIv80,
    out: &mut AtlasJet80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_jet(fb, FB_OP_JET_SCALE_IV, out, reply);
    }
    let st = jets::jet_scale_iv(a, factor, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_jet(fb, FB_OP_JET_SCALE_IV, a, None, Some(factor), out_req);
    }
    st
}

pub fn step_iv_add(
    fb: &mut FallbackState,
    a: &AtlasDecIv80,
    b: &AtlasDecIv80,
    out: &mut AtlasDecIv80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_iv(fb, FB_OP_IV_ADD, out, reply);
    }
    let st = limbs::iv_add(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_iv(fb, FB_OP_IV_ADD, a, b, out_req);
    }
    st
}

pub fn step_iv_sub(
    fb: &mut FallbackState,
    a: &AtlasDecIv80,
    b: &AtlasDecIv80,
    out: &mut AtlasDecIv80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_iv(fb, FB_OP_IV_SUB, out, reply);
    }
    let st = limbs::iv_sub(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_iv(fb, FB_OP_IV_SUB, a, b, out_req);
    }
    st
}

pub fn step_iv_mul(
    fb: &mut FallbackState,
    a: &AtlasDecIv80,
    b: &AtlasDecIv80,
    out: &mut AtlasDecIv80,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        return consume_fallback_iv(fb, FB_OP_IV_MUL, out, reply);
    }
    let st = limbs::iv_mul(a, b, out);
    if st == ATLAS_FALLBACK {
        return emit_fallback_iv(fb, FB_OP_IV_MUL, a, b, out_req);
    }
    st
}

pub fn step_rec_le_r2(
    fb: &mut FallbackState,
    rec: &AtlasDec80Rec,
    r2_iv: &AtlasDecIv80,
    disk_idx: u32,
    out_le: &mut bool,
    reply: Option<&AtlasYieldReply>,
    out_req: &mut AtlasYieldReq,
) -> i32 {
    if fb.active != 0 {
        let Some(rep) = reply else {
            return ATLAS_ERR_INVALID;
        };
        if fb.op as u32 != FB_OP_REC_LE_R2 {
            return ATLAS_ERR_INVALID;
        }
        if rep.status == REPLY_BOOL_TRUE {
            *out_le = true;
        } else if rep.status == REPLY_OK {
            *out_le = false;
        } else {
            return ATLAS_ERR_INVALID;
        }
        fb.active = 0;
        fb.op = 0;
        return ATLAS_OK;
    }
    if limbs::rec_cmp(rec, &r2_iv.lo) <= 0 {
        *out_le = true;
        return ATLAS_OK;
    }
    if limbs::rec_cmp(rec, &r2_iv.hi) > 0 {
        *out_le = false;
        return ATLAS_OK;
    }
    // 1-ULP ambiguity between floor_80(r2) and ceil_80(r2): delegate exact Fraction check.
    clear_yield_req(out_req);
    out_req.yield_code = ATLAS_YIELD_DECIMAL_FALLBACK;
    out_req.aux_u32 = FB_OP_REC_LE_R2;
    out_req.aux_u32_b = disk_idx;
    out_req.iv_a.lo = *rec;
    fb.active = 1;
    fb.op = FB_OP_REC_LE_R2 as u8;
    ATLAS_YIELD_DECIMAL_FALLBACK
}

// --- Public Arena API helpers ---

pub fn required_bytes(
    num_edges: u32,
    max_poly_verts: u32,
    ref_cap: u32,
    jet_pool_cap: u32,
) -> usize {
    match compute_layout(num_edges, max_poly_verts, ref_cap, jet_pool_cap) {
        Some(l) => l.total_bytes,
        None => 0,
    }
}

pub fn validate_arena_mut<'a>(raw_buf: *mut u8) -> Result<(&'a mut AtlasArenaHeader, ArenaMem), i32> {
    if raw_buf.is_null() {
        return Err(ATLAS_ERR_INVALID);
    }
    let addr = raw_buf as usize;
    if addr % align_of::<AtlasArenaHeader>() != 0 {
        return Err(ATLAS_ERR_INVALID);
    }
    let hdr = unsafe { &mut *(raw_buf as *mut AtlasArenaHeader) };
    if hdr.magic != ARENA_MAGIC || hdr.abi_version != ATLAS_MI_ABI_VERSION {
        return Err(ATLAS_ERR_INVALID);
    }
    let mem = ArenaMem {
        base: raw_buf,
        layout: hdr.layout,
    };
    Ok((hdr, mem))
}

pub fn validate_arena_ref<'a>(raw_buf: *const u8) -> Result<&'a AtlasArenaHeader, i32> {
    if raw_buf.is_null() {
        return Err(ATLAS_ERR_INVALID);
    }
    let addr = raw_buf as usize;
    if addr % align_of::<AtlasArenaHeader>() != 0 {
        return Err(ATLAS_ERR_INVALID);
    }
    let hdr = unsafe { &*(raw_buf as *const AtlasArenaHeader) };
    if hdr.magic != ARENA_MAGIC || hdr.abi_version != ATLAS_MI_ABI_VERSION {
        return Err(ATLAS_ERR_INVALID);
    }
    Ok(hdr)
}

pub fn arena_init(raw_buf: *mut u8, raw_bytes: usize, cfg: *const AtlasLeafConfig) -> i32 {
    if raw_buf.is_null() || cfg.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let addr = raw_buf as usize;
    if addr % align_of::<AtlasArenaHeader>() != 0 {
        return ATLAS_ERR_INVALID;
    }
    let cfg_ref = unsafe { &*cfg };
    if cfg_ref.num_edges == 0
        || cfg_ref.num_edges as usize > ATLAS_MI_MAX_EDGES
        || cfg_ref.max_poly_verts == 0
        || cfg_ref.ref_cap == 0
        || cfg_ref.jet_pool_cap == 0
        || cfg_ref.num_clip_edges as usize > ATLAS_MI_MAX_EDGES
        || cfg_ref.init_poly_n > 8
        || cfg_ref.init_poly_n > cfg_ref.max_poly_verts
        || cfg_ref.flow_neg_edge >= cfg_ref.num_edges
        || cfg_ref.flow_pos_edge >= cfg_ref.num_edges
        || (cfg_ref.origin_bit != u32::MAX
            && cfg_ref.origin_bit >= ATLAS_MI_MAX_EDGES as u32)
    {
        return ATLAS_ERR_INVALID;
    }
    let n_clip = cfg_ref.num_clip_edges as usize;
    for i in 0..n_clip {
        if cfg_ref.clip_edge_ids[i] >= cfg_ref.num_edges {
            return ATLAS_ERR_INVALID;
        }
    }
    let Some(layout) = compute_layout(
        cfg_ref.num_edges,
        cfg_ref.max_poly_verts,
        cfg_ref.ref_cap,
        cfg_ref.jet_pool_cap,
    ) else {
        return ATLAS_ERR_INVALID;
    };
    if raw_bytes < layout.total_bytes {
        return ATLAS_ERR_INVALID;
    }

    let mut voxel_mask = bitset_empty();
    for id in 0..cfg_ref.num_edges {
        if (cfg_ref.edge_flags[id as usize] & EDGE_FLAG_VOXEL) != 0 {
            bitset_set(&mut voxel_mask, id);
        }
    }

    // Initialize fixed header fields in place without zeroing cfg (overwritten here)
    // or pass_in/flux/contains_cache/clip/ann scratch (initialized on leaf_begin/use).
    let hdr_ptr = raw_buf as *mut AtlasArenaHeader;
    unsafe {
        ptr::addr_of_mut!((*hdr_ptr).magic).write(ARENA_MAGIC);
        ptr::addr_of_mut!((*hdr_ptr).abi_version).write(ATLAS_MI_ABI_VERSION);
        ptr::addr_of_mut!((*hdr_ptr).state).write(STATE_READY);
        ptr::addr_of_mut!((*hdr_ptr).layout).write(layout);
        ptr::copy_nonoverlapping(cfg, ptr::addr_of_mut!((*hdr_ptr).cfg), 1);
        ptr::addr_of_mut!((*hdr_ptr).stage).write(0);
        ptr::addr_of_mut!((*hdr_ptr).clip_idx).write(0);
        ptr::addr_of_mut!((*hdr_ptr).flow_idx).write(0);
        ptr::addr_of_mut!((*hdr_ptr).saved_poly_buf).write(0);
        ptr::addr_of_mut!((*hdr_ptr)._pad_u8).write([0; 3]);
        ptr::addr_of_mut!((*hdr_ptr).saved_poly_len).write(0);
        ptr::addr_of_mut!((*hdr_ptr).counts).write(ArenaCounts {
            line_ready: bitset_empty(),
            coincident_start_mask: bitset_empty(),
            voxel_mask,
            jet_pool_used: 0,
            ref_count: 0,
            sign_count: 0,
            _pad: 0,
        });
        ptr::addr_of_mut!((*hdr_ptr).fb).write(FallbackState {
            active: 0,
            op: 0,
            _pad: [0; 6],
        });
    }

    let mem = ArenaMem {
        base: raw_buf,
        layout,
    };
    let counts = unsafe { &mut *ptr::addr_of_mut!((*hdr_ptr).counts) };
    mem.clear_refs(counts);
    mem.clear_signs(counts);
    ATLAS_OK
}

pub fn arena_set_line(raw_buf: *mut u8, edge_id: u32, line: *const AtlasJet80) -> i32 {
    if line.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let (hdr, mem) = match validate_arena_mut(raw_buf) {
        Ok(v) => v,
        Err(e) => return e,
    };
    if edge_id >= hdr.cfg.num_edges {
        return ATLAS_ERR_INVALID;
    }
    let Some(dst) = mem.line_slice_mut(edge_id) else {
        return ATLAS_ERR_INVALID;
    };
    unsafe {
        ptr::copy_nonoverlapping(line, dst.as_mut_ptr(), 3);
    }
    bitset_set(&mut hdr.counts.line_ready, edge_id);
    ATLAS_OK
}

pub fn arena_set_sign(
    raw_buf: *mut u8,
    edge_id: u32,
    poly_index: u32,
    poly_count: u32,
    sign_true: u32,
) -> i32 {
    let (hdr, mem) = match validate_arena_mut(raw_buf) {
        Ok(v) => v,
        Err(e) => return e,
    };
    if edge_id >= hdr.cfg.num_edges {
        return ATLAS_ERR_INVALID;
    }
    if hdr.state == STATE_FINISHED_OK || hdr.state == STATE_FINISHED_ERR {
        return ATLAS_ERR_INVALID;
    }
    let key = GuardKey {
        edge_id,
        poly_index,
        poly_count,
    };
    mem.sign_insert(&mut hdr.counts, key, sign_true != 0)
}

pub fn leaf_begin(raw_buf: *mut u8, pass_in: *const AtlasLeafPassInput) -> i32 {
    if pass_in.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let (hdr, mem) = match validate_arena_mut(raw_buf) {
        Ok(v) => v,
        Err(e) => return e,
    };
    unsafe {
        ptr::copy_nonoverlapping(pass_in, &mut hdr.pass_in as *mut AtlasLeafPassInput, 1);
    }
    if hdr.pass_in.pass_kind > 1 {
        return ATLAS_ERR_INVALID;
    }
    if hdr.pass_in.pass_kind == 0 {
        mem.clear_refs(&mut hdr.counts);
    }
    // Always clear pass-local signs, coincident_start_mask, and all non-preloaded lines.
    mem.clear_signs(&mut hdr.counts);
    hdr.counts.coincident_start_mask = bitset_empty();
    hdr.counts.line_ready = hdr.pass_in.preloaded_mask;

    // Populate ('flow', +1) directly from pass_in.velocity when not preloaded.
    let flow_pos = hdr.cfg.flow_pos_edge;
    if !bitset_contains(&hdr.counts.line_ready, flow_pos) {
        if let Some(dst) = mem.line_slice_mut(flow_pos) {
            dst[0] = hdr.pass_in.velocity[0];
            dst[1] = hdr.pass_in.velocity[1];
            jets::jet_zero(&mut dst[2]);
            bitset_set(&mut hdr.counts.line_ready, flow_pos);
        }
    }

    hdr.fb.active = 0;
    hdr.fb.op = 0;
    jets::jet_zero(&mut hdr.flux0);
    jets::jet_zero(&mut hdr.flux1);
    for entry in hdr.contains_cache.iter_mut() {
        entry.valid = 0;
    }

    hdr.counts.jet_pool_used = 0;
    let init_n = hdr.cfg.init_poly_n;
    if init_n * 2 > hdr.layout.jet_pool_cap {
        return ATLAS_ERR_ARENA_SPACE;
    }
    let Some(poly0) = mem.poly_buf_mut(0) else {
        return ATLAS_ERR_INVALID;
    };
    for i in 0..(init_n as usize) {
        let Ok(xs) = mem.alloc_jet_with(&mut hdr.counts, &hdr.cfg.init_poly_x[i]) else {
            return ATLAS_ERR_ARENA_SPACE;
        };
        let Ok(ys) = mem.alloc_jet_with(&mut hdr.counts, &hdr.cfg.init_poly_y[i]) else {
            return ATLAS_ERR_ARENA_SPACE;
        };
        poly0[i] = AtlasPolyVertex {
            x_slot: xs,
            y_slot: ys,
            active: hdr.cfg.init_poly_active[i],
        };
    }

    hdr.saved_poly_buf = 0;
    hdr.saved_poly_len = init_n;
    hdr.clip_idx = 0;
    hdr.flow_idx = 0;
    hdr.stage = STAGE_CHECK_ZERO_VEL;
    hdr.state = STATE_RUNNING;
    ATLAS_OK
}

pub fn leaf_outputs(
    raw_buf: *const u8,
    out_flux0: *mut AtlasJet80,
    out_flux1: *mut AtlasJet80,
    out_ref_count: *mut u32,
) -> i32 {
    if out_flux0.is_null() || out_flux1.is_null() || out_ref_count.is_null() {
        return ATLAS_ERR_INVALID;
    }
    let hdr = match validate_arena_ref(raw_buf) {
        Ok(v) => v,
        Err(e) => return e,
    };
    if hdr.state != STATE_FINISHED_OK {
        return ATLAS_ERR_INVALID;
    }
    unsafe {
        *out_flux0 = hdr.flux0;
        *out_flux1 = hdr.flux1;
        *out_ref_count = hdr.counts.ref_count;
    }
    ATLAS_OK
}
