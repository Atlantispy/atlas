//! C ABI constants, #[repr(C)] structures, edge bitsets, and contract digest.

use core::mem::{align_of, size_of};

pub const ATLAS_MI_ABI_VERSION: u32 = 5;
pub const ATLAS_MI_LIMB_BASE: i64 = 1_000_000_000;
pub const ATLAS_MI_NLIMBS: usize = 9;
pub const ATLAS_MI_REC_LEN: usize = 11;
pub const ATLAS_MI_ORDER: usize = 12;
pub const ATLAS_MI_N1: usize = 13;
pub const ATLAS_MI_MAX_EDGES: usize = 256;
pub const ATLAS_MI_STACK_ALLOWANCE: usize = 512 * 1024;

// 80-digit Decimal arithmetic bounds (matching compiled_leaf_limbs.py).
pub const ATLAS_MI_PREC: i64 = 80;
pub const ATLAS_MI_EMAX: i64 = 999_999;
pub const ATLAS_MI_EMIN: i64 = -999_999;
pub const ATLAS_MI_ETINY: i64 = ATLAS_MI_EMIN - ATLAS_MI_PREC + 1; // -1_000_078
pub const ATLAS_MI_LIMB_WORK: usize = 20;

// Terminal statuses (0..9) and errors (< 0).
pub const ATLAS_OK: i32 = 0;
pub const ATLAS_OVERFLOW: i32 = 1;
pub const ATLAS_FALLBACK: i32 = 2;
pub const ATLAS_BRANCH: i32 = 3;
pub const ATLAS_CONTRADICTION: i32 = 4;
pub const ATLAS_NOT_READY: i32 = 5;
pub const ATLAS_ERR_INVALID: i32 = -1;
pub const ATLAS_ERR_POLY_CAP: i32 = -2;
pub const ATLAS_ERR_ARENA_SPACE: i32 = -3;

// Resumable coroutine yields (10..29).
pub const ATLAS_YIELD_NEED_LINE: i32 = 10;
pub const ATLAS_YIELD_REARRANGE: i32 = 11;
pub const ATLAS_YIELD_EXACT_START_ZERO: i32 = 12;
pub const ATLAS_YIELD_REDUCED_ZERO_START: i32 = 13;
pub const ATLAS_YIELD_FACE_RAY_SIGN: i32 = 14;
pub const ATLAS_YIELD_GUARD_DEC_BRANCH: i32 = 15;
pub const ATLAS_YIELD_WORLD_CROSSING: i32 = 16;
pub const ATLAS_YIELD_CIRCULAR_ENTER: i32 = 17;
pub const ATLAS_YIELD_DISK_EDGE_WORK: i32 = 18;
pub const ATLAS_YIELD_BOX_OUTSIDE: i32 = 19;
pub const ATLAS_YIELD_DECIMAL_FALLBACK: i32 = 20;
pub const ATLAS_YIELD_CIRCULAR_EXIT: i32 = 21;
pub const ATLAS_YIELD_DISK_TIGHTEN_WORK: i32 = 22;

// AtlasLeafConfig.flags bits.
pub const ATLAS_CFG_HAS_FIXED_RECT_COORDS: u32 = 1 << 0;
pub const ATLAS_CFG_TOP_R2_POS: u32 = 1 << 1;
pub const ATLAS_CFG_BOT_R2_POS: u32 = 1 << 2;

// AtlasLeafConfig.edge_flags[k] bits and shifts.
pub const ATLAS_EDGE_IS_VOXEL: u32 = 1 << 0;
pub const ATLAS_EDGE_HAS_COINCIDENT_START: u32 = 1 << 1;
pub const ATLAS_EDGE_IS_RECT: u32 = 1 << 2;
pub const ATLAS_EDGE_HAS_FIXED_PULL: u32 = 1 << 3;
pub const ATLAS_EDGE_IS_FIXED_PLANE_CUT: u32 = 1 << 4;
pub const ATLAS_EDGE_HAS_MOVING_CUT: u32 = 1 << 5;
pub const ATLAS_EDGE_TWO_RAY_CUT: u32 = 1 << 6;
pub const ATLAS_EDGE_RECT_AXIS_SHIFT: u32 = 8;
pub const ATLAS_EDGE_RECT_AXIS_MASK: u32 = 0x3 << 8;
pub const ATLAS_EDGE_RECT_END_SHIFT: u32 = 10;
pub const ATLAS_EDGE_RECT_END_MASK: u32 = 0x3 << 10;

// AtlasLeafPassInput.pass_flags bits.
pub const ATLAS_PASS_HAS_E1_E2: u32 = 1 << 0;
pub const ATLAS_PASS_HAS_CONE1: u32 = 1 << 1;
pub const ATLAS_PASS_IS_START: u32 = 1 << 2;

// AtlasChartIn.flags bits and outward_mode values.
pub const ATLAS_CHART_HAS_INV_DOT: u32 = 1 << 0;
pub const ATLAS_CHART_HAS_A_CONST: u32 = 1 << 1;
pub const ATLAS_CHART_HAS_JC_CONST: u32 = 1 << 2;
pub const ATLAS_CHART_HAS_B1_B2_CONST: u32 = 1 << 3;

pub const ATLAS_CHART_OUTWARD_ZERO: u32 = 0;
pub const ATLAS_CHART_OUTWARD_POS_ONE: u32 = 1;
pub const ATLAS_CHART_OUTWARD_NEG_ONE: u32 = 2;
pub const ATLAS_CHART_OUTWARD_IV: u32 = 3;

// AtlasYieldReq.aux_u32 flags for ATLAS_YIELD_NEED_LINE (10).
pub const ATLAS_NEED_LINE_FALLBACK: u32 = 1 << 0;

// AtlasYieldReq.aux_u32 flags for ATLAS_YIELD_GUARD_DEC_BRANCH (15).
pub const ATLAS_GUARD_ZERO_START: u32 = 1 << 0;
pub const ATLAS_GUARD_PLAIN: u32 = 1 << 1;
pub const ATLAS_GUARD_ALREADY_IN_SIGNS: u32 = 1 << 2;
pub const ATLAS_GUARD_SIGN_VAL: u32 = 1 << 3;

// AtlasYieldReply.status codes and flags bits.
pub const ATLAS_REPLY_OK: i32 = 0;
pub const ATLAS_REPLY_BOOL_TRUE: i32 = 1;
pub const ATLAS_REPLY_SIGN_TRUE: i32 = 2;
pub const ATLAS_REPLY_SIGN_FALSE: i32 = 3;
pub const ATLAS_REPLY_NONE: i32 = 4;

pub const ATLAS_REPLY_HAS_JET_OUT: u32 = 1 << 0;
pub const ATLAS_REPLY_HAS_LINE_OUT: u32 = 1 << 1;
pub const ATLAS_REPLY_SET_SIGN: u32 = 1 << 2;
pub const ATLAS_REPLY_SIGN_VAL: u32 = 1 << 3;
pub const ATLAS_REPLY_HAS_CROSSING_OUT: u32 = 1 << 4;
pub const ATLAS_REPLY_COINCIDENT_START: u32 = 1 << 5;
pub const ATLAS_REPLY_WORLD_NORMAL_ONLY: u32 = 1 << 6;
pub const ATLAS_REPLY_NEG_SIGN: u32 = 1 << 7;
pub const ATLAS_REPLY_HAS_OFFSET: u32 = 1 << 8;
pub const ATLAS_REPLY_POSED_NORMAL: u32 = 1 << 9;
pub const ATLAS_REPLY_POSED_RAYS: u32 = 1 << 10;

// Sub-operation codes (1..11) for ATLAS_YIELD_DECIMAL_FALLBACK (aux_u32).
pub const ATLAS_FB_IV_ADD: u32 = 1;
pub const ATLAS_FB_IV_SUB: u32 = 2;
pub const ATLAS_FB_IV_MUL: u32 = 3;
pub const ATLAS_FB_IV_DIV: u32 = 4;
pub const ATLAS_FB_JET_ADD: u32 = 5;
pub const ATLAS_FB_JET_SUB: u32 = 6;
pub const ATLAS_FB_JET_MUL: u32 = 7;
pub const ATLAS_FB_JET_DIV: u32 = 8;
pub const ATLAS_FB_JET_SQRT: u32 = 9;
pub const ATLAS_FB_JET_SCALE_IV: u32 = 10;
pub const ATLAS_FB_REC_LE_Q: u32 = 11;

/// Exact 32-byte ABI contract digest (SHA-256 of the locked ABI v5 tag).
pub const ATLAS_MI_CONTRACT_DIGEST: [u8; 32] = [
    0x5f, 0xe7, 0x20, 0x67, 0xe7, 0x3f, 0x27, 0xe1,
    0xad, 0x51, 0xaf, 0x2f, 0x3c, 0xc7, 0x31, 0x0a,
    0x85, 0xe7, 0xaf, 0xa4, 0xf6, 0x10, 0xbe, 0xbc,
    0x02, 0x20, 0x22, 0xaf, 0xa8, 0xb0, 0x96, 0x11,
];

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AtlasDec80Rec {
    pub v: [i64; ATLAS_MI_REC_LEN],
}

impl AtlasDec80Rec {
    pub const ZERO: Self = Self { v: [0; ATLAS_MI_REC_LEN] };
    pub const NEG_ZERO: Self = Self { v: [1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0] };
    pub const ONE: Self = Self { v: [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0] };
    pub const TWO: Self = Self { v: [0, 0, 2, 0, 0, 0, 0, 0, 0, 0, 0] };
    pub const FOUR: Self = Self { v: [0, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0] };
    pub const NEG_ONE: Self = Self { v: [1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0] };
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AtlasDecIv80 {
    pub lo: AtlasDec80Rec,
    pub hi: AtlasDec80Rec,
}

impl AtlasDecIv80 {
    pub const ZERO: Self = Self {
        lo: AtlasDec80Rec::ZERO,
        hi: AtlasDec80Rec::ZERO,
    };
    pub const NEG_ZERO: Self = Self {
        lo: AtlasDec80Rec::NEG_ZERO,
        hi: AtlasDec80Rec::NEG_ZERO,
    };
    pub const ONE: Self = Self {
        lo: AtlasDec80Rec::ONE,
        hi: AtlasDec80Rec::ONE,
    };
    pub const TWO: Self = Self {
        lo: AtlasDec80Rec::TWO,
        hi: AtlasDec80Rec::TWO,
    };
    pub const FOUR: Self = Self {
        lo: AtlasDec80Rec::FOUR,
        hi: AtlasDec80Rec::FOUR,
    };
    pub const NEG_ONE: Self = Self {
        lo: AtlasDec80Rec::NEG_ONE,
        hi: AtlasDec80Rec::NEG_ONE,
    };

    #[inline]
    pub const fn from_pair(lo: AtlasDec80Rec, hi: AtlasDec80Rec) -> Self {
        Self { lo, hi }
    }
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AtlasJet80 {
    pub c: [AtlasDecIv80; ATLAS_MI_N1],
}

impl AtlasJet80 {
    pub const ZERO: Self = Self {
        c: [AtlasDecIv80::ZERO; ATLAS_MI_N1],
    };

    pub const NEG_ZERO: Self = Self {
        c: [AtlasDecIv80::NEG_ZERO; ATLAS_MI_N1],
    };

    pub const ONE: Self = Self {
        c: [
            AtlasDecIv80::ONE,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
            AtlasDecIv80::ZERO,
        ],
    };
}

#[repr(C)]
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct AtlasEdgeBitset {
    pub w: [u64; 4],
}

impl AtlasEdgeBitset {
    pub const EMPTY: Self = Self { w: [0; 4] };

    #[inline]
    pub const fn get(&self, bit: u32) -> bool {
        if bit as usize >= ATLAS_MI_MAX_EDGES {
            return false;
        }
        let idx = (bit >> 6) as usize;
        ((self.w[idx] >> (bit & 63)) & 1) != 0
    }

    #[inline]
    pub fn set(&mut self, bit: u32) {
        if (bit as usize) < ATLAS_MI_MAX_EDGES {
            let idx = (bit >> 6) as usize;
            self.w[idx] |= 1u64 << (bit & 63);
        }
    }

    #[inline]
    pub fn clear(&mut self, bit: u32) {
        if (bit as usize) < ATLAS_MI_MAX_EDGES {
            let idx = (bit >> 6) as usize;
            self.w[idx] &= !(1u64 << (bit & 63));
        }
    }

    #[inline]
    pub const fn bit_and(&self, other: &Self) -> Self {
        Self {
            w: [
                self.w[0] & other.w[0],
                self.w[1] & other.w[1],
                self.w[2] & other.w[2],
                self.w[3] & other.w[3],
            ],
        }
    }

    #[inline]
    pub const fn without_bit(mut self, bit: u32) -> Self {
        if (bit as usize) < ATLAS_MI_MAX_EDGES {
            let idx = (bit >> 6) as usize;
            self.w[idx] &= !(1u64 << (bit & 63));
        }
        self
    }

    #[inline]
    pub const fn is_empty(&self) -> bool {
        (self.w[0] | self.w[1] | self.w[2] | self.w[3]) == 0
    }

    #[inline]
    pub const fn count_ones(&self) -> u32 {
        self.w[0].count_ones()
            + self.w[1].count_ones()
            + self.w[2].count_ones()
            + self.w[3].count_ones()
    }

    /// Return the lowest set bit index >= `start`, or `None`.
    #[inline]
    pub fn next_set_from(&self, start: u32) -> Option<u32> {
        let mut idx = (start >> 6) as usize;
        if idx >= 4 {
            return None;
        }
        let mut word = self.w[idx] & (!0u64 << (start & 63));
        loop {
            if word != 0 {
                return Some(((idx as u32) << 6) + word.trailing_zeros());
            }
            idx += 1;
            if idx >= 4 {
                return None;
            }
            word = self.w[idx];
        }
    }
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasLeafConfig {
    pub num_edges: u32,
    pub max_poly_verts: u32,
    pub ref_cap: u32,
    pub jet_pool_cap: u32,
    pub origin_bit: u32,
    pub num_clip_edges: u32,
    pub flow_neg_edge: u32,
    pub flow_pos_edge: u32,
    pub flags: u32,
    pub cone_one_edge: u32,
    pub clip_edge_ids: [u32; ATLAS_MI_MAX_EDGES],
    pub edge_flags: [u32; ATLAS_MI_MAX_EDGES],
    pub equiv_class: [u32; ATLAS_MI_MAX_EDGES],
    pub ray_compat: [AtlasEdgeBitset; ATLAS_MI_MAX_EDGES],
    pub init_poly_n: u32,
    pub _pad1: u32,
    pub init_poly_x: [AtlasJet80; 8],
    pub init_poly_y: [AtlasJet80; 8],
    pub init_poly_active: [AtlasEdgeBitset; 8],
    pub rect_authority: [[AtlasJet80; 2]; 2],
    pub top_r2_iv: AtlasDecIv80,
    pub top_r2_third_iv: AtlasDecIv80,
    pub top_radius_jet: AtlasJet80,
    pub bot_r2_iv: AtlasDecIv80,
    pub bot_r2_third_iv: AtlasDecIv80,
    pub bot_radius_jet: AtlasJet80,
    pub one_sixth_iv: AtlasDecIv80,
    pub fixed_pull_cap: u32,
    pub moving_cut_cap: u32,
    pub fixed_pull_slot: [u32; ATLAS_MI_MAX_EDGES],
    pub moving_cut_slot: [u32; ATLAS_MI_MAX_EDGES],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasLeafPassInput {
    pub pass_kind: u32,
    pub bounds0_zero: u32,
    pub bounds_point: u32,
    pub has_known: u32,
    pub disp_iv: AtlasDecIv80,
    pub velocity: [AtlasJet80; 2],
    pub preloaded_mask: AtlasEdgeBitset,
    pub known_pos_mask: [u64; 4],
    pub pass_flags: u32,
    pub _pad0: u32,
    pub pass_skip_pull_mask: AtlasEdgeBitset,
    pub e1: [AtlasJet80; 3],
    pub e2: [AtlasJet80; 3],
    pub cone1: [AtlasJet80; 3],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasYieldReq {
    pub yield_code: i32,
    pub edge_id: u32,
    pub poly_index: u32,
    pub poly_count: u32,
    pub aux_u32: u32,
    pub aux_u32_b: u32,
    pub active: AtlasEdgeBitset,
    pub jet_a: AtlasJet80,
    pub jet_b: AtlasJet80,
    pub jet_c: AtlasJet80,
    pub jet_d: AtlasJet80,
    pub iv_a: AtlasDecIv80,
    pub iv_b: AtlasDecIv80,
}

impl AtlasYieldReq {
    pub const ZERO: Self = Self {
        yield_code: 0,
        edge_id: 0,
        poly_index: 0,
        poly_count: 0,
        aux_u32: 0,
        aux_u32_b: 0,
        active: AtlasEdgeBitset::EMPTY,
        jet_a: AtlasJet80::ZERO,
        jet_b: AtlasJet80::ZERO,
        jet_c: AtlasJet80::ZERO,
        jet_d: AtlasJet80::ZERO,
        iv_a: AtlasDecIv80::ZERO,
        iv_b: AtlasDecIv80::ZERO,
    };
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasYieldReply {
    pub status: i32,
    pub flags: u32,
    pub jet_out: AtlasJet80,
    pub line_out: [AtlasJet80; 3],
    pub crossing_x: AtlasJet80,
    pub crossing_y: AtlasJet80,
    pub offset_iv: AtlasDecIv80,
    pub posed_a: [AtlasDecIv80; 3],
    pub posed_b: [AtlasDecIv80; 3],
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasFixedPullSpec {
    pub normal: [AtlasJet80; 3],
    pub neg_offset: AtlasDecIv80,
    pub sign: i32,
    pub has_offset: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasMovingCutSpec {
    pub rates_a: [AtlasDecIv80; 3],
    pub rates_b: [AtlasDecIv80; 3],
    pub neg_offset: AtlasDecIv80,
    pub sign: i32,
    pub mode: u32,
    pub has_offset: u32,
    pub _pad: u32,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasChartIn {
    pub flags: u32,
    pub outward_mode: u32,
    pub posed_a: [AtlasDecIv80; 3],
    pub posed_b: [AtlasDecIv80; 3],
    pub rates_a: [AtlasDecIv80; 3],
    pub rates_b: [AtlasDecIv80; 3],
    pub orig_dot_iv: AtlasDecIv80,
    pub jc_arg_iv: AtlasDecIv80,
    pub inv_dot_iv: AtlasDecIv80,
    pub a_const_in: AtlasJet80,
    pub jc_const_in: AtlasJet80,
    pub b1_const_in: AtlasJet80,
    pub b2_const_in: AtlasJet80,
    pub rel_a: [AtlasDecIv80; 3],
    pub rel_b: [AtlasDecIv80; 3],
    pub outward_sign_iv: AtlasDecIv80,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct AtlasChartOut {
    pub normal: [AtlasJet80; 3],
    pub e1: [AtlasJet80; 3],
    pub e2: [AtlasJet80; 3],
    pub cone: [AtlasJet80; 3],
    pub vel: [AtlasJet80; 2],
    pub scaled_vel: [AtlasJet80; 2],
    pub scales: [AtlasJet80; 2],
    pub b1: AtlasJet80,
    pub _scratch: [AtlasJet80; 8],
    pub ray_a: [AtlasJet80; 3],
    pub ray_b: [AtlasJet80; 3],
    pub vel_is_zero: u32,
    pub _pad: u32,
}

// Compile-time ABI size and alignment checks (Windows x86_64 C layout).
const _: () = assert!(size_of::<AtlasDec80Rec>() == 88 && align_of::<AtlasDec80Rec>() == 8);
const _: () = assert!(size_of::<AtlasDecIv80>() == 176 && align_of::<AtlasDecIv80>() == 8);
const _: () = assert!(size_of::<AtlasJet80>() == 2288 && align_of::<AtlasJet80>() == 8);
const _: () = assert!(size_of::<AtlasEdgeBitset>() == 32 && align_of::<AtlasEdgeBitset>() == 8);
const _: () = assert!(size_of::<AtlasLeafConfig>() == 64840 && align_of::<AtlasLeafConfig>() == 8);
const _: () = assert!(size_of::<AtlasLeafPassInput>() == 25464 && align_of::<AtlasLeafPassInput>() == 8);
const _: () = assert!(size_of::<AtlasYieldReq>() == 9560 && align_of::<AtlasYieldReq>() == 8);
const _: () = assert!(size_of::<AtlasYieldReply>() == 14968 && align_of::<AtlasYieldReply>() == 8);
const _: () = assert!(size_of::<AtlasFixedPullSpec>() == 7048 && align_of::<AtlasFixedPullSpec>() == 8);
const _: () = assert!(size_of::<AtlasMovingCutSpec>() == 1248 && align_of::<AtlasMovingCutSpec>() == 8);
const _: () = assert!(size_of::<AtlasChartIn>() == 13032 && align_of::<AtlasChartIn>() == 8);
const _: () = assert!(size_of::<AtlasChartOut>() == 75512 && align_of::<AtlasChartOut>() == 8);
