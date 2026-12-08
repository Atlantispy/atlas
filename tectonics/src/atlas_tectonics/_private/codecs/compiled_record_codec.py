"""Compiled Numba canonical-bytes DAG packer & width scanner.

Packs an already-canonical ASCII JSON ``bytes`` buffer (e.g. ``SpatialALEGraph._json``)
directly into ``CompactRecord`` 20 columns in a single iterative Numba pass, optionally
recording exact ``width_gate.StreamScanner`` widths without a second pass or JSON decode.

All record bounds and constants are read dynamically from ``record_tables as T`` at call
time. Temporary hash tables and growable workspace arrays are tracked via ``_BudgetArrays``
against ``WorkBudget(T.MAX_BUILD_BYTES, parent=scope.run_budget)`` with traceback-unwind
retention (no ``finally`` release on failure). Plain import does not import ``numba`` at
package startup because callers import this module lazily from the interval producer route.
"""
from __future__ import annotations

import json
import math
import os
import struct
import sys
from contextlib import nullcontext
from hashlib import sha256
from pathlib import Path
from typing import Any

import numba
import numpy as np
from numba import njit

from atlas_tectonics._private import numba_cache as _NUMBA_CACHE
from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs import record_views as V
from atlas_tectonics._private.codecs.compact_contracts import (
    ContractError,
    LogicalIdentity,
)
from atlas_tectonics._private.codecs.record_views import CompactRecord
from atlas_tectonics._private.integration import width_gate as WG
from atlas_tectonics.integration.resources import MemoryLimitError, WorkBudget

_EMPTY_F64 = np.empty(0, dtype='<f8')
_EMPTY_F64.flags.writeable = False
_SCAN_DONE = object()

NONE32 = np.uint32(0xFFFFFFFF)
SHORT_FLAG = np.uint64(1) << np.uint64(63)
LOW63 = SHORT_FLAG - np.uint64(1)
M64 = np.uint64(0xFFFFFFFFFFFFFFFF)
MIX = np.uint64(0x9E3779B97F4A7C15)

RC_DONE = 0
RC_CHECK = 9
RC_GROW_NOD_TBL = 100
RC_GROW_NOD_ROWS = 110
RC_GROW_EDGES = 20
RC_GROW_TOK_TBL = 30
RC_GROW_TOK_ROWS = 31
RC_GROW_TOK_BYTES = 32
RC_GROW_INT_TBL = 40
RC_GROW_INT_ROWS = 41
RC_GROW_INT_BYTES = 42
RC_GROW_ID_TBL = 50
RC_GROW_ID_ROWS = 51
RC_GROW_SHP_TBL = 60
RC_GROW_SHP_ROWS = 61
RC_GROW_SHP_KEYS = 62
RC_GROW_PAIR_TBL = 70
RC_GROW_PAIR_ROWS = 71
RC_GROW_SCRATCH_KEYS = 80
RC_GROW_SCRATCH_CH = 81
RC_GROW_MAG_BUF = 82
RC_GROW_WT = 83
RC_FLOAT = 90
RC_BIGINT = 91

HEX_VAL = np.full(256, -1, dtype=np.int8)
for _c in b'0123456789':
    HEX_VAL[_c] = _c - 48
for _c in b'abcdef':
    HEX_VAL[_c] = _c - 87
HEX_VAL.flags.writeable = False


@njit(cache=False)
def _fnv1a64(buf, a, b):
    h = np.uint64(0xCBF29CE484222325)
    for i in range(a, b):
        h ^= np.uint64(buf[i])
        h = (h * np.uint64(0x100000001B3)) & M64
    return h


@njit(cache=False)
def _fnv1a64_bytes_with_prefix(prefix, buf, a, b):
    h = np.uint64(0xCBF29CE484222325)
    h ^= np.uint64(prefix)
    h = (h * np.uint64(0x100000001B3)) & M64
    for i in range(a, b):
        h ^= np.uint64(buf[i])
        h = (h * np.uint64(0x100000001B3)) & M64
    return h


@njit(cache=False)
def _fp_bytes(buf, a, b):
    size = np.uint64(b - a)
    if size <= 7:
        v = np.uint64(0)
        for i in range(a, b):
            v |= np.uint64(buf[i]) << np.uint64(8 * (i - a))
        return SHORT_FLAG | (size << np.uint64(56)) | v
    return _fnv1a64(buf, a, b) & LOW63


@njit(cache=False)
def _fp_u32_slice(arr, a, n_elem):
    n_bytes = np.uint64(n_elem * 4)
    if n_bytes <= 7:
        v = np.uint64(arr[a]) if n_elem == 1 else np.uint64(0)
        return SHORT_FLAG | (n_bytes << np.uint64(56)) | v
    h = np.uint64(0xCBF29CE484222325)
    for k in range(n_elem):
        x = np.uint64(arr[a + k])
        for s in range(4):
            h ^= (x >> np.uint64(8 * s)) & np.uint64(0xFF)
            h = (h * np.uint64(0x100000001B3)) & M64
    return h & LOW63


@njit(cache=False)
def _rehash(old_fps, old_idx, new_fps, new_idx, mask, shift):
    m = np.int64(mask)
    sh = np.uint64(shift)
    for s in range(old_idx.shape[0]):
        index = old_idx[s]
        if index != NONE32:
            fp = old_fps[s]
            at = np.int64(((fp * MIX) & M64) >> sh)
            while new_idx[at] != NONE32:
                at = (at + 1) & m
            new_fps[at] = fp
            new_idx[at] = index


@njit(cache=False)
def _intern_token(
    raw, a, b,
    tok_fps, tok_idx, tok_mask, tok_shift, tok_limit,
    token_offsets, token_bytes, counts,
    node_of_text, max_items,
):
    cnt = counts[0]
    if cnt >= max_items:
        return -4, 0
    if cnt >= tok_limit:
        return -1, 0
    fp = _fp_bytes(raw, a, b)
    m = np.int64(tok_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(tok_shift))
    trusted = fp >= SHORT_FLAG
    ln = b - a
    while True:
        cur = tok_idx[slot]
        if cur == NONE32:
            break
        if tok_fps[slot] == fp:
            if trusted:
                return np.int64(cur), 1
            ic = np.int64(cur)
            oa = np.int64(token_offsets[ic])
            ob = np.int64(token_offsets[ic + 1])
            if ob - oa == ln:
                eq = True
                for k in range(ln):
                    if token_bytes[oa + k] != raw[a + k]:
                        eq = False
                        break
                if eq:
                    return ic, 1
        slot = (slot + 1) & m

    if cnt + 2 > token_offsets.shape[0] or cnt + 1 > node_of_text.shape[0]:
        return -2, 0
    cur_end = np.int64(token_offsets[cnt])
    if cur_end + ln > token_bytes.shape[0]:
        return -3, ln
    token_bytes[cur_end:cur_end + ln] = raw[a:b]
    token_offsets[cnt + 1] = cur_end + ln
    tok_fps[slot] = fp
    tok_idx[slot] = np.uint32(cnt)
    node_of_text[cnt] = NONE32
    counts[0] = cnt + 1
    return cnt, 0


@njit(cache=False)
def _intern_id(
    id_tmp,
    id_fps, id_idx, id_mask, id_shift, id_limit,
    id_bytes, counts, node_of_ident, max_items,
):
    cnt = counts[1]
    if cnt >= max_items:
        return -4, 0
    if cnt >= id_limit:
        return -1, 0
    fp = _fnv1a64(id_tmp, 0, 32) & LOW63
    m = np.int64(id_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(id_shift))
    while True:
        cur = id_idx[slot]
        if cur == NONE32:
            break
        if id_fps[slot] == fp:
            ic = np.int64(cur)
            base = ic * 32
            eq = True
            for k in range(32):
                if id_bytes[base + k] != id_tmp[k]:
                    eq = False
                    break
            if eq:
                return ic, 1
        slot = (slot + 1) & m
    if cnt + 1 > node_of_ident.shape[0] or (cnt + 1) * 32 > id_bytes.shape[0]:
        return -2, 0
    base = cnt * 32
    for k in range(32):
        id_bytes[base + k] = id_tmp[k]
    id_fps[slot] = fp
    id_idx[slot] = np.uint32(cnt)
    node_of_ident[cnt] = NONE32
    counts[1] = cnt + 1
    return cnt, 0


@njit(cache=False)
def _intern_int(
    sign, mode, exponent, mag, mag_len,
    int_fps, int_idx, int_mask, int_shift, int_limit,
    int_offsets, int_signs, int_modes, int_exponents, int_bytes,
    counts, node_of_int, node_of_hex, max_items,
):
    cnt = counts[2]
    if cnt >= max_items:
        return -4, 0
    if cnt >= int_limit:
        return -1, 0
    if mode != 0:
        h = np.uint64(0xCBF29CE484222325)
        h = ((h ^ np.uint64(3)) * np.uint64(0x100000001B3)) & M64
        h = ((h ^ np.uint64(sign)) * np.uint64(0x100000001B3)) & M64
        e = np.uint64(exponent)
        for s in range(8):
            h = ((h ^ ((e >> np.uint64(8 * s)) & np.uint64(0xFF))) * np.uint64(0x100000001B3)) & M64
        fp = h & LOW63
    elif 1 + mag_len <= 7:
        v = np.uint64(sign)
        for k in range(mag_len):
            v |= np.uint64(mag[k]) << np.uint64(8 * (k + 1))
        fp = SHORT_FLAG | (np.uint64(1 + mag_len) << np.uint64(56)) | v
    else:
        fp = _fnv1a64_bytes_with_prefix(sign, mag, 0, mag_len) & LOW63
    trusted = fp >= SHORT_FLAG
    m = np.int64(int_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(int_shift))
    while True:
        cur = int_idx[slot]
        if cur == NONE32:
            break
        if int_fps[slot] == fp:
            ic = np.int64(cur)
            if trusted:
                return ic, 1
            if int_signs[ic] == sign and int_modes[ic] == mode:
                if mode != 0:
                    if np.int64(int_exponents[ic]) == exponent:
                        return ic, 1
                else:
                    oa = np.int64(int_offsets[ic])
                    ob = np.int64(int_offsets[ic + 1])
                    if ob - oa == mag_len:
                        eq = True
                        for k in range(mag_len):
                            if int_bytes[oa + k] != mag[k]:
                                eq = False
                                break
                        if eq:
                            return ic, 1
        slot = (slot + 1) & m

    if cnt + 2 > int_offsets.shape[0] or cnt + 1 > node_of_hex.shape[0]:
        return -2, 0
    cur_end = np.int64(int_offsets[cnt])
    if cur_end + mag_len > int_bytes.shape[0]:
        return -3, mag_len
    for k in range(mag_len):
        int_bytes[cur_end + k] = mag[k]
    int_offsets[cnt + 1] = cur_end + mag_len
    int_signs[cnt] = np.uint8(sign)
    int_modes[cnt] = np.uint8(mode)
    int_exponents[cnt] = np.uint64(exponent)
    int_fps[slot] = fp
    int_idx[slot] = np.uint32(cnt)
    node_of_int[cnt] = NONE32
    node_of_hex[cnt] = NONE32
    counts[2] = cnt + 1
    return cnt, 0


@njit(cache=False)
def _intern_shape(
    key_arr, k_start, k_count,
    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit,
    shape_offsets, shape_keys, counts, max_items,
):
    cnt = counts[3]
    if cnt >= max_items:
        return -4, 0
    if cnt >= shp_limit:
        return -1, 0
    fp = _fp_u32_slice(key_arr, k_start, k_count)
    m = np.int64(shp_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(shp_shift))
    trusted = fp >= SHORT_FLAG
    while True:
        cur = shp_idx[slot]
        if cur == NONE32:
            break
        if shp_fps[slot] == fp:
            ic = np.int64(cur)
            if trusted:
                return ic, 1
            oa = np.int64(shape_offsets[ic])
            ob = np.int64(shape_offsets[ic + 1])
            if ob - oa == k_count:
                eq = True
                for k in range(k_count):
                    if shape_keys[oa + k] != key_arr[k_start + k]:
                        eq = False
                        break
                if eq:
                    return ic, 1
        slot = (slot + 1) & m

    if cnt + 2 > shape_offsets.shape[0]:
        return -2, 0
    cur_end = np.int64(shape_offsets[cnt])
    if cur_end + k_count > shape_keys.shape[0]:
        return -3, k_count
    for k in range(k_count):
        shape_keys[cur_end + k] = key_arr[k_start + k]
    shape_offsets[cnt + 1] = cur_end + k_count
    shp_fps[slot] = fp
    shp_idx[slot] = np.uint32(cnt)
    counts[3] = cnt + 1
    return cnt, 0


@njit(cache=False)
def _intern_pair(
    c0, c1,
    pair_fps, pair_idx, pair_mask, pair_shift, pair_limit,
    q_num, q_den, counts, node_of_rat, max_items,
):
    cnt = counts[4]
    if cnt >= max_items:
        return -4
    if cnt >= pair_limit:
        return -1
    fp = (np.uint64(c0) << np.uint64(32)) | np.uint64(c1)
    m = np.int64(pair_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(pair_shift))
    while True:
        cur = pair_idx[slot]
        if cur == NONE32:
            break
        if pair_fps[slot] == fp:
            return np.int64(cur)
        slot = (slot + 1) & m
    if cnt + 1 > q_num.shape[0]:
        return -2
    q_num[cnt] = np.uint32(c0)
    q_den[cnt] = np.uint32(c1)
    pair_fps[slot] = fp
    pair_idx[slot] = np.uint32(cnt)
    node_of_rat[cnt] = NONE32
    counts[4] = cnt + 1
    return cnt


@njit(cache=False)
def _intern_container_node(
    kind, shape_id, child_arr, c_start, c_count, logical_len,
    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
    node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
    counts, max_items, max_edges,
):
    cnt = counts[5]
    if cnt >= max_items:
        return -4, 0
    if cnt >= nod_limit:
        return -1, 0
    h = np.uint64(0xCBF29CE484222325)
    h = ((h ^ np.uint64(kind)) * np.uint64(0x100000001B3)) & M64
    s32 = np.uint64(shape_id)
    for s in range(4):
        h = ((h ^ ((s32 >> np.uint64(8 * s)) & np.uint64(0xFF))) * np.uint64(0x100000001B3)) & M64
    for k in range(c_count):
        x = np.uint64(child_arr[c_start + k])
        for s in range(4):
            h = ((h ^ ((x >> np.uint64(8 * s)) & np.uint64(0xFF))) * np.uint64(0x100000001B3)) & M64
    fp = h & LOW63
    m = np.int64(nod_mask)
    slot = np.int64(((fp * MIX) & M64) >> np.uint64(nod_shift))
    while True:
        cur = nod_idx[slot]
        if cur == NONE32:
            break
        ic = np.int64(cur)
        if nod_fps[slot] == fp and node_kind[ic] == kind and np.int64(node_shape[ic]) == shape_id:
            oa = np.int64(node_offset[ic])
            ob = np.int64(node_offset[ic + 1])
            if ob - oa == c_count:
                eq = True
                for k in range(c_count):
                    if edges[oa + k] != child_arr[c_start + k]:
                        eq = False
                        break
                if eq:
                    return ic, 1
        slot = (slot + 1) & m

    if cnt + 2 > node_offset.shape[0]:
        return -2, 0
    edge_end = counts[6]
    if edge_end + c_count > max_edges:
        return -5, 0
    if edge_end + c_count > edges.shape[0]:
        return -3, c_count
    for k in range(c_count):
        edges[edge_end + k] = child_arr[c_start + k]
    node_kind[cnt] = np.uint8(kind)
    node_payload[cnt] = np.uint32(0)
    node_shape[cnt] = np.uint32(shape_id)
    node_length[cnt] = np.uint64(logical_len)
    node_charge[cnt] = np.uint64(4096)
    node_offset[cnt + 1] = np.uint64(edge_end + c_count)
    nod_fps[slot] = fp
    nod_idx[slot] = np.uint32(cnt)
    counts[5] = cnt + 1
    counts[6] = edge_end + c_count
    return cnt, 0


@njit(cache=False)
def _new_scalar_node(
    kind, payload, logical_len, charge,
    node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
    counts, max_items,
):
    cnt = counts[5]
    if cnt >= max_items:
        return -4
    if cnt + 2 > node_offset.shape[0]:
        return -2
    edge_end = counts[6]
    node_kind[cnt] = np.uint8(kind)
    node_payload[cnt] = np.uint32(payload)
    node_shape[cnt] = np.uint32(0)
    node_length[cnt] = np.uint64(logical_len)
    node_charge[cnt] = np.uint64(charge)
    node_offset[cnt + 1] = np.uint64(edge_end)
    counts[5] = cnt + 1
    return cnt


@njit(cache=False)
def _parse_and_pack_step(
    raw,
    cursor, counts,
    st_kind, st_start_pos, st_cstart, st_kstart, st_cnt,
    scratch_ch, scratch_keys, mag_buf, id_tmp, hex_val,
    tok_fps, tok_idx, tok_mask, tok_shift, tok_limit, token_offsets, token_bytes, node_of_text,
    id_fps, id_idx, id_mask, id_shift, id_limit, id_bytes, node_of_ident,
    int_fps, int_idx, int_mask, int_shift, int_limit, int_offsets, int_signs, int_modes, int_exponents, int_bytes, node_of_int, node_of_hex,
    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit, shape_offsets, shape_keys,
    pair_fps, pair_idx, pair_mask, pair_shift, pair_limit, q_num, q_den, node_of_rat,
    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit, node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
    fixed_nodes,
    wt_root_tok, wt_count, wt_ints, wt_max_n, wt_max_d, wt_node_is_hex, wt_node_hex_bits,
    k_null, k_bool, k_int, k_text, k_ident, k_hex, k_array, k_object, k_rat,
    max_items, max_edges, max_depth, max_tok_bytes, max_int_bytes, chunk_bytes,
    max_row_work, obj_row_base, arr_row_base,
):
    n_total = np.int64(raw.shape[0])
    pos = cursor[0]
    sp = cursor[1]
    ks_used = cursor[2]
    cs_used = cursor[3]
    phase = cursor[4]
    next_check = cursor[5]

    while True:
        if pos >= next_check:
            next_check = pos + chunk_bytes
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
            return RC_CHECK, 0

        if phase == 2:
            if pos >= n_total:
                return -10, pos
            b = raw[pos]
            if b == 125:
                top = sp - 1
                if st_cnt[top] != 0:
                    return -11, pos
                if obj_row_base > max_row_work:
                    return -30, pos
                if top > 0 and st_cstart[top] >= scratch_ch.shape[0]:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_SCRATCH_CH, 0
                sid, rc = _intern_shape(
                    scratch_keys, st_kstart[top], 0,
                    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit,
                    shape_offsets, shape_keys, counts, max_items,
                )
                if sid < 0:
                    if sid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_SHP_TBL if sid == -1 else RC_GROW_SHP_ROWS if sid == -2 else RC_GROW_SHP_KEYS), 0
                ln = (pos + 1) - st_start_pos[top]
                nid, nrc = _intern_container_node(
                    k_object, sid, scratch_ch, st_cstart[top], 0, ln,
                    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                    counts, max_items, max_edges,
                )
                if nid < 0:
                    if nid <= -4:
                        return -32 if nid == -4 else -33, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES), 0
                wt_node_is_hex[nid] = 0
                pos += 1
                sp = top
                ks_used = st_kstart[top]
                cs_used = st_cstart[top]
                if sp == 0:
                    fixed_nodes[3] = nid
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                    return RC_DONE, 0
                scratch_ch[cs_used] = np.uint32(nid)
                cs_used += 1
                st_cnt[sp - 1] += 1
                phase = 1
                continue

            if b != 34:
                return -12, pos
            s_start = pos
            p = pos + 1
            while p < n_total:
                ch = raw[p]
                if ch == 34:
                    p += 1
                    break
                if ch == 92:
                    p += 2
                else:
                    p += 1
            else:
                return -13, pos
            s_end = p
            if s_end - s_start > max_tok_bytes:
                return -14, pos
            if sp == 1:
                rk_idx = st_cnt[0] + 1
                if rk_idx >= wt_root_tok.shape[0]:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_WT, rk_idx + 1
            tok_id, trc = _intern_token(
                raw, s_start, s_end,
                tok_fps, tok_idx, tok_mask, tok_shift, tok_limit,
                token_offsets, token_bytes, counts, node_of_text, max_items,
            )
            if tok_id < 0:
                if tok_id == -4:
                    return -32, pos
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return (RC_GROW_TOK_TBL if tok_id == -1 else RC_GROW_TOK_ROWS if tok_id == -2 else RC_GROW_TOK_BYTES), trc
            if ks_used >= scratch_keys.shape[0]:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_SCRATCH_KEYS, 0
            if st_cnt[sp - 1] + 1 > max_items:
                return -19, pos
            if obj_row_base + 16 * (st_cnt[sp - 1] + 1) > max_row_work:
                return -30, pos
            scratch_keys[ks_used] = np.uint32(tok_id)
            ks_used += 1
            if p >= n_total or raw[p] != 58:
                return -15, p
            pos = p + 1
            if sp == 1:
                rk_idx = st_cnt[0] + 1
                wt_root_tok[rk_idx] = tok_id
                cursor[9] = rk_idx
            phase = 0
            continue

        if phase == 1:
            if sp == 0:
                if pos != n_total:
                    return -16, pos
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                return RC_DONE, 0
            if pos >= n_total:
                return -17, pos
            b = raw[pos]
            top = sp - 1
            fk = st_kind[top]
            if b == 44:
                if st_cnt[top] >= max_items:
                    return -19, pos
                pos += 1
                phase = 2 if fk == k_object else 0
                continue
            expected_close = 125 if fk == k_object else 93
            if b != expected_close:
                return -18, pos
            cnt = st_cnt[top]
            if cnt > max_items:
                return -19, pos
            cstart = st_cstart[top]
            kstart = st_kstart[top]
            if top > 0 and cstart >= scratch_ch.shape[0]:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_SCRATCH_CH, 0
            ln = (pos + 1) - st_start_pos[top]

            if fk == k_object:
                if obj_row_base + 16 * cnt > max_row_work:
                    return -30, pos
                sid, rc = _intern_shape(
                    scratch_keys, kstart, cnt,
                    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit,
                    shape_offsets, shape_keys, counts, max_items,
                )
                if sid < 0:
                    if sid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_SHP_TBL if sid == -1 else RC_GROW_SHP_ROWS if sid == -2 else RC_GROW_SHP_KEYS), rc
                nid, nrc = _intern_container_node(
                    k_object, sid, scratch_ch, cstart, cnt, ln,
                    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                    counts, max_items, max_edges,
                )
                if nid < 0:
                    if nid <= -4:
                        return -32 if nid == -4 else -33, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES), nrc
                wt_node_is_hex[nid] = 0
                if sp == 1:
                    cursor[9] = 0
            else:
                if arr_row_base + 4 * cnt > max_row_work:
                    return -31, pos
                is_rat_dag = False
                c0 = np.int64(0)
                c1 = np.int64(0)
                if cnt == 2:
                    c0 = np.int64(scratch_ch[cstart])
                    c1 = np.int64(scratch_ch[cstart + 1])
                    if node_kind[c0] == k_hex and node_kind[c1] == k_hex:
                        is_rat_dag = True
                if is_rat_dag:
                    pid = _intern_pair(
                        c0, c1,
                        pair_fps, pair_idx, pair_mask, pair_shift, pair_limit,
                        q_num, q_den, counts, node_of_rat, max_items,
                    )
                    if pid < 0:
                        if pid == -4:
                            return -32, pos
                        cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                        return (RC_GROW_PAIR_TBL if pid == -1 else RC_GROW_PAIR_ROWS), 0
                    nid = np.int64(node_of_rat[pid])
                    if nid == NONE32:
                        nid = _new_scalar_node(
                            k_rat, pid, ln, 4096,
                            node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                            counts, max_items,
                        )
                        if nid < 0:
                            if nid == -4:
                                return -32, pos
                            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                            return RC_GROW_NOD_ROWS, 0
                        node_of_rat[pid] = np.uint32(nid)
                        wt_node_is_hex[nid] = 0
                else:
                    nid, nrc = _intern_container_node(
                        k_array, 0, scratch_ch, cstart, cnt, ln,
                        nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
                        node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                        counts, max_items, max_edges,
                    )
                    if nid < 0:
                        if nid <= -4:
                            return -32 if nid == -4 else -33, pos
                        cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                        return (RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES), nrc
                    wt_node_is_hex[nid] = 0

                rk = cursor[9]
                is_rat_width = False
                if cnt == 2:
                    c0 = np.int64(scratch_ch[cstart])
                    c1 = np.int64(scratch_ch[cstart + 1])
                    if wt_node_is_hex[c0] != 0 and wt_node_is_hex[c1] != 0:
                        is_rat_width = True
                        wt_count[rk] += 1
                        b0 = wt_node_hex_bits[c0]
                        b1 = wt_node_hex_bits[c1]
                        wt_max_n[rk] = max(wt_max_n[rk], b0)
                        wt_max_d[rk] = max(wt_max_d[rk], b1)
                if not is_rat_width:
                    for j in range(cnt):
                        cj = np.int64(scratch_ch[cstart + j])
                        if wt_node_is_hex[cj] != 0:
                            wt_ints[rk] += 1
                            bj = wt_node_hex_bits[cj]
                            wt_max_n[rk] = max(wt_max_n[rk], bj)

            pos += 1
            sp = top
            ks_used = kstart
            cs_used = cstart
            if sp == 0:
                fixed_nodes[3] = nid
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                return RC_DONE, 0
            scratch_ch[cs_used] = np.uint32(nid)
            cs_used += 1
            st_cnt[sp - 1] += 1
            phase = 1
            continue

        if pos >= n_total:
            return -20, pos
        b = raw[pos]
        if b == 123:
            if sp >= max_depth:
                return -21, pos
            if pos + 1 < n_total and raw[pos + 1] == 125:
                if obj_row_base > max_row_work:
                    return -30, pos
                if sp > 0 and cs_used >= scratch_ch.shape[0]:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_SCRATCH_CH, 0
                sid, rc = _intern_shape(
                    scratch_keys, ks_used, 0,
                    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit,
                    shape_offsets, shape_keys, counts, max_items,
                )
                if sid < 0:
                    if sid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_SHP_TBL if sid == -1 else RC_GROW_SHP_ROWS if sid == -2 else RC_GROW_SHP_KEYS), 0
                nid, nrc = _intern_container_node(
                    k_object, sid, scratch_ch, cs_used, 0, 2,
                    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                    counts, max_items, max_edges,
                )
                if nid < 0:
                    if nid <= -4:
                        return -32 if nid == -4 else -33, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES), 0
                wt_node_is_hex[nid] = 0
                pos += 2
                if sp == 0:
                    fixed_nodes[3] = nid
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                    return RC_DONE, 0
                scratch_ch[cs_used] = np.uint32(nid)
                cs_used += 1
                st_cnt[sp - 1] += 1
                phase = 1
                continue
            st_kind[sp] = k_object
            st_start_pos[sp] = pos
            st_cstart[sp] = cs_used
            st_kstart[sp] = ks_used
            st_cnt[sp] = 0
            sp += 1
            pos += 1
            phase = 2
            continue

        if b == 91:
            if sp >= max_depth:
                return -22, pos
            if pos + 1 < n_total and raw[pos + 1] == 93:
                if arr_row_base > max_row_work:
                    return -31, pos
                if sp > 0 and cs_used >= scratch_ch.shape[0]:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_SCRATCH_CH, 0
                nid, nrc = _intern_container_node(
                    k_array, 0, scratch_ch, cs_used, 0, 2,
                    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                    counts, max_items, max_edges,
                )
                if nid < 0:
                    if nid <= -4:
                        return -32 if nid == -4 else -33, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES), 0
                wt_node_is_hex[nid] = 0
                pos += 2
                if sp == 0:
                    fixed_nodes[3] = nid
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                    return RC_DONE, 0
                scratch_ch[cs_used] = np.uint32(nid)
                cs_used += 1
                st_cnt[sp - 1] += 1
                phase = 1
                continue
            st_kind[sp] = k_array
            st_start_pos[sp] = pos
            st_cstart[sp] = cs_used
            st_kstart[sp] = ks_used
            st_cnt[sp] = 0
            sp += 1
            pos += 1
            phase = 0
            continue

        if b == 34:
            s_start = pos
            p = pos + 1
            has_esc = False
            while p < n_total:
                ch = raw[p]
                if ch == 34:
                    p += 1
                    break
                if ch == 92:
                    has_esc = True
                    p += 2
                else:
                    p += 1
            else:
                return -23, pos
            s_end = p
            slen = s_end - s_start
            if slen > max_tok_bytes:
                return -24, pos
            nid = -1
            if not has_esc:
                if slen == 66:
                    is_id = True
                    for k in range(32):
                        h1 = hex_val[raw[s_start + 1 + 2 * k]]
                        h2 = hex_val[raw[s_start + 2 + 2 * k]]
                        if h1 < 0 or h2 < 0:
                            is_id = False
                            break
                        id_tmp[k] = np.uint8((h1 << 4) | h2)
                    if is_id:
                        iid, _ = _intern_id(
                            id_tmp, id_fps, id_idx, id_mask, id_shift, id_limit,
                            id_bytes, counts, node_of_ident, max_items,
                        )
                        if iid < 0:
                            if iid == -4:
                                return -32, pos
                            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                            return (RC_GROW_ID_TBL if iid == -1 else RC_GROW_ID_ROWS), 0
                        nid = np.int64(node_of_ident[iid])
                        if nid == NONE32:
                            nid = _new_scalar_node(
                                k_ident, iid, 66, 4096 + 16 * 66,
                                node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                                counts, max_items,
                            )
                            if nid < 0:
                                if nid == -4:
                                    return -32, pos
                                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                return RC_GROW_NOD_ROWS, 0
                            node_of_ident[iid] = np.uint32(nid)
                            wt_node_is_hex[nid] = 0

                if nid < 0 and slen >= 5:
                    hp = s_start + 1
                    sign = 0
                    if raw[hp] == 45:
                        sign = 1
                        hp += 1
                    if hp + 2 < s_end and raw[hp] == 48 and raw[hp + 1] == 120:
                        d_start = hp + 2
                        d_end = s_end - 1
                        digits = d_end - d_start
                        if digits == 1 and raw[d_start] == 48 and sign == 0:
                            iid, _ = _intern_int(
                                0, 0, 0, mag_buf, 0,
                                int_fps, int_idx, int_mask, int_shift, int_limit,
                                int_offsets, int_signs, int_modes, int_exponents, int_bytes,
                                counts, node_of_int, node_of_hex, max_items,
                            )
                            if iid < 0:
                                if iid == -4:
                                    return -32, pos
                                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                return (RC_GROW_INT_TBL if iid == -1 else RC_GROW_INT_ROWS if iid == -2 else RC_GROW_INT_BYTES), 0
                            nid = np.int64(node_of_hex[iid])
                            if nid == NONE32:
                                nid = _new_scalar_node(
                                    k_hex, iid, slen, 4096 + 16 * slen,
                                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                                    counts, max_items,
                                )
                                if nid < 0:
                                    if nid == -4:
                                        return -32, pos
                                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                    return RC_GROW_NOD_ROWS, 0
                                node_of_hex[iid] = np.uint32(nid)
                                wt_node_is_hex[nid] = 1
                                wt_node_hex_bits[nid] = 0
                        elif digits >= 1:
                            first_d = raw[d_start]
                            top_val = hex_val[first_d]
                            if top_val > 0 and digits <= 2 * max_int_bytes:
                                top_bits = 4 if top_val >= 8 else (3 if top_val >= 4 else (2 if top_val >= 2 else 1))
                                bit_len = 4 * (digits - 1) + top_bits
                                mag_len = (bit_len + 7) >> 3
                                if mag_len <= max_int_bytes:
                                    valid_hex = True
                                    is_dyadic = mag_len > 8 and (top_val & (top_val - 1)) == 0
                                    if is_dyadic:
                                        for k in range(d_start + 1, d_end):
                                            hv = hex_val[raw[k]]
                                            if hv < 0:
                                                valid_hex = False
                                                break
                                            if hv != 0:
                                                is_dyadic = False
                                                break
                                    if valid_hex:
                                        if not is_dyadic:
                                            for k in range(d_start, d_end):
                                                if hex_val[raw[k]] < 0:
                                                    valid_hex = False
                                                    break
                                            if valid_hex:
                                                if mag_len > mag_buf.shape[0]:
                                                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                                    return RC_GROW_MAG_BUF, mag_len
                                                bidx = 0
                                                qpos = d_end - 1
                                                while qpos >= d_start + 1:
                                                    lo_n = hex_val[raw[qpos]]
                                                    hi_n = hex_val[raw[qpos - 1]]
                                                    mag_buf[bidx] = np.uint8((hi_n << 4) | lo_n)
                                                    bidx += 1
                                                    qpos -= 2
                                                if qpos == d_start:
                                                    mag_buf[bidx] = np.uint8(hex_val[raw[d_start]])
                                                    bidx += 1
                                                iid, _ = _intern_int(
                                                    sign, 0, 0, mag_buf, bidx,
                                                    int_fps, int_idx, int_mask, int_shift, int_limit,
                                                    int_offsets, int_signs, int_modes, int_exponents, int_bytes,
                                                    counts, node_of_int, node_of_hex, max_items,
                                                )
                                                if iid < 0:
                                                    if iid == -4:
                                                        return -32, pos
                                                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                                    return (RC_GROW_INT_TBL if iid == -1 else RC_GROW_INT_ROWS if iid == -2 else RC_GROW_INT_BYTES), bidx
                                                nid = np.int64(node_of_hex[iid])
                                                if nid == NONE32:
                                                    nid = _new_scalar_node(
                                                        k_hex, iid, slen, 4096 + 16 * slen,
                                                        node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                                                        counts, max_items,
                                                    )
                                                    if nid < 0:
                                                        if nid == -4:
                                                            return -32, pos
                                                        cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                                        return RC_GROW_NOD_ROWS, 0
                                                    node_of_hex[iid] = np.uint32(nid)
                                                    wt_node_is_hex[nid] = 1
                                                    wt_node_hex_bits[nid] = bit_len
                                        else:
                                            exp = bit_len - 1
                                            iid, _ = _intern_int(
                                                sign, 1, exp, mag_buf, 0,
                                                int_fps, int_idx, int_mask, int_shift, int_limit,
                                                int_offsets, int_signs, int_modes, int_exponents, int_bytes,
                                                counts, node_of_int, node_of_hex, max_items,
                                            )
                                            if iid < 0:
                                                if iid == -4:
                                                    return -32, pos
                                                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                                return (RC_GROW_INT_TBL if iid == -1 else RC_GROW_INT_ROWS if iid == -2 else RC_GROW_INT_BYTES), 0
                                            nid = np.int64(node_of_hex[iid])
                                            if nid == NONE32:
                                                nid = _new_scalar_node(
                                                    k_hex, iid, slen, 4096 + 16 * slen,
                                                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                                                    counts, max_items,
                                                )
                                                if nid < 0:
                                                    if nid == -4:
                                                        return -32, pos
                                                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                                                    return RC_GROW_NOD_ROWS, 0
                                                node_of_hex[iid] = np.uint32(nid)
                                                wt_node_is_hex[nid] = 1
                                                wt_node_hex_bits[nid] = bit_len

            if nid < 0:
                tid, trc = _intern_token(
                    raw, s_start, s_end,
                    tok_fps, tok_idx, tok_mask, tok_shift, tok_limit,
                    token_offsets, token_bytes, counts, node_of_text, max_items,
                )
                if tid < 0:
                    if tid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return (RC_GROW_TOK_TBL if tid == -1 else RC_GROW_TOK_ROWS if tid == -2 else RC_GROW_TOK_BYTES), trc
                nid = np.int64(node_of_text[tid])
                if nid == NONE32:
                    nid = _new_scalar_node(
                        k_text, tid, slen, 4096 + 16 * slen,
                        node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                        counts, max_items,
                    )
                    if nid < 0:
                        if nid == -4:
                            return -32, pos
                        cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                        return RC_GROW_NOD_ROWS, 0
                    node_of_text[tid] = np.uint32(nid)
                    wt_node_is_hex[nid] = 0
                    if not has_esc and slen >= 5:
                        wp = s_start + 1
                        if raw[wp] == 45:
                            wp += 1
                        if wp + 2 < s_end and raw[wp] == 48 and raw[wp + 1] == 120:
                            wd_start = wp + 2
                            wd_end = s_end - 1
                            wd_digits = wd_end - wd_start
                            if wd_digits >= 1:
                                ok_scan = True
                                for k in range(wd_start, wd_end):
                                    if hex_val[raw[k]] < 0:
                                        ok_scan = False
                                        break
                                if ok_scan:
                                    wt_node_is_hex[nid] = 2
                                    first_hv = np.int64(hex_val[raw[wd_start]])
                                    if wd_digits == 1 and first_hv == 0:
                                        wt_node_hex_bits[nid] = 0
                                    else:
                                        tb = 4 if first_hv >= 8 else (3 if first_hv >= 4 else (2 if first_hv >= 2 else (1 if first_hv >= 1 else 0)))
                                        wt_node_hex_bits[nid] = 4 * (wd_digits - 1) + tb

            if sp > 0 and cs_used >= scratch_ch.shape[0]:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_SCRATCH_CH, 0
            pos = s_end
            if sp == 0:
                fixed_nodes[3] = nid
                if wt_node_is_hex[nid] != 0:
                    wt_ints[0] += 1
                    bj = wt_node_hex_bits[nid]
                    wt_max_n[0] = max(wt_max_n[0], bj)
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                return RC_DONE, 0
            scratch_ch[cs_used] = np.uint32(nid)
            cs_used += 1
            st_cnt[sp - 1] += 1
            if st_kind[sp - 1] == k_object and wt_node_is_hex[nid] != 0:
                rk = cursor[9]
                wt_ints[rk] += 1
                bj = wt_node_hex_bits[nid]
                wt_max_n[rk] = max(wt_max_n[rk], bj)
            phase = 1
            continue

        if b == 110:
            if pos + 4 > n_total or raw[pos + 1] != 117 or raw[pos + 2] != 108 or raw[pos + 3] != 108:
                return -25, pos
            if sp > 0 and cs_used >= scratch_ch.shape[0]:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_SCRATCH_CH, 0
            nid = fixed_nodes[0]
            if nid < 0:
                nid = _new_scalar_node(
                    k_null, 0, 4, 4096,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                    counts, max_items,
                )
                if nid < 0:
                    if nid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_NOD_ROWS, 0
                fixed_nodes[0] = nid
                wt_node_is_hex[nid] = 0
            pos += 4
            if sp == 0:
                fixed_nodes[3] = nid
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                return RC_DONE, 0
            scratch_ch[cs_used] = np.uint32(nid)
            cs_used += 1
            st_cnt[sp - 1] += 1
            phase = 1
            continue

        if b == 116 or b == 102:
            is_true = b == 116
            if is_true:
                if pos + 4 > n_total or raw[pos + 1] != 114 or raw[pos + 2] != 117 or raw[pos + 3] != 101:
                    return -26, pos
                blen = 4
            else:
                if pos + 5 > n_total or raw[pos + 1] != 97 or raw[pos + 2] != 108 or raw[pos + 3] != 115 or raw[pos + 4] != 101:
                    return -26, pos
                blen = 5
            if sp > 0 and cs_used >= scratch_ch.shape[0]:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_SCRATCH_CH, 0
            fidx = 2 if is_true else 1
            nid = fixed_nodes[fidx]
            if nid < 0:
                nid = _new_scalar_node(
                    k_bool, 1 if is_true else 0, blen, 4096,
                    node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                    counts, max_items,
                )
                if nid < 0:
                    if nid == -4:
                        return -32, pos
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                    return RC_GROW_NOD_ROWS, 0
                fixed_nodes[fidx] = nid
                wt_node_is_hex[nid] = 0
            pos += blen
            if sp == 0:
                fixed_nodes[3] = nid
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
                return RC_DONE, 0
            scratch_ch[cs_used] = np.uint32(nid)
            cs_used += 1
            st_cnt[sp - 1] += 1
            phase = 1
            continue

        n_start = pos
        p = pos
        is_float = False
        while p < n_total:
            ch = raw[p]
            if ch == 44 or ch == 93 or ch == 125:
                break
            if ch == 46 or ch == 101 or ch == 69:
                is_float = True
            p += 1
        n_end = p
        nlen = n_end - n_start
        if nlen <= 0:
            return -27, pos
        if is_float or nlen > 18:
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = n_start, sp, ks_used, cs_used, phase, next_check
            return (RC_FLOAT if is_float else RC_BIGINT), n_end
        sign = 0
        q = n_start
        if raw[q] == 45:
            sign = 1
            q += 1
        if q >= n_end:
            return -28, pos
        val = np.uint64(0)
        while q < n_end:
            d = np.int64(raw[q]) - 48
            if d < 0 or d > 9:
                return -29, q
            val = val * np.uint64(10) + np.uint64(d)
            q += 1
        if val == 0:
            sign = 0
            mag_len = 0
        else:
            mag_len = 0
            tmpv = val
            while tmpv > 0:
                mag_buf[mag_len] = np.uint8(tmpv & np.uint64(0xFF))
                tmpv >>= np.uint64(8)
                mag_len += 1
        if mag_len > max_int_bytes:
            return -34, pos
        iid, _ = _intern_int(
            sign, 0, 0, mag_buf, mag_len,
            int_fps, int_idx, int_mask, int_shift, int_limit,
            int_offsets, int_signs, int_modes, int_exponents, int_bytes,
            counts, node_of_int, node_of_hex, max_items,
        )
        if iid < 0:
            if iid == -4:
                return -32, pos
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
            return (RC_GROW_INT_TBL if iid == -1 else RC_GROW_INT_ROWS if iid == -2 else RC_GROW_INT_BYTES), mag_len
        nid = np.int64(node_of_int[iid])
        if nid == NONE32:
            nid = _new_scalar_node(
                k_int, iid, nlen, max(4096, 4096 + 32 * nlen),
                node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                counts, max_items,
            )
            if nid < 0:
                if nid == -4:
                    return -32, pos
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
                return RC_GROW_NOD_ROWS, 0
            node_of_int[iid] = np.uint32(nid)
            wt_node_is_hex[nid] = 0
        if sp > 0 and cs_used >= scratch_ch.shape[0]:
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5] = pos, sp, ks_used, cs_used, phase, next_check
            return RC_GROW_SCRATCH_CH, 0
        pos = n_end
        if sp == 0:
            fixed_nodes[3] = nid
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[5], cursor[6] = pos, 0, 0, 0, 1, next_check, 1
            return RC_DONE, 0
        scratch_ch[cs_used] = np.uint32(nid)
        cs_used += 1
        st_cnt[sp - 1] += 1
        phase = 1
        continue


def _next_pow2(x: int) -> int:
    return 1 << max(6, (x - 1).bit_length())


class _BudgetArrays:
    """Deterministic WorkBudget tracker for temporary workspace NumPy arrays."""

    def __init__(self, work_budget: WorkBudget) -> None:
        self.live = T._Live(work_budget)
        self.booked: dict[str, int] = {}

    def alloc_empty(self, name: str, shape: int | tuple[int, ...], dtype: Any) -> np.ndarray:
        dt = np.dtype(dtype)
        size = int(np.prod(shape)) * dt.itemsize + 128
        self.live.take(size)
        arr = np.empty(shape, dtype=dt)
        self.booked[name] = size
        return arr

    def alloc_full(self, name: str, shape: int | tuple[int, ...], fill: Any, dtype: Any) -> np.ndarray:
        dt = np.dtype(dtype)
        size = int(np.prod(shape)) * dt.itemsize + 128
        self.live.take(size)
        arr = np.full(shape, fill, dtype=dt)
        self.booked[name] = size
        return arr

    def alloc_zeros(self, name: str, shape: int | tuple[int, ...], dtype: Any) -> np.ndarray:
        return self.alloc_full(name, shape, 0, dtype)

    def grow(self, name: str, old_arr: np.ndarray, new_cap: int, fill: Any = 0) -> np.ndarray:
        old_size = self.booked[name]
        new_size = int(new_cap) * old_arr.dtype.itemsize + 128
        self.live.take(new_size)
        out = np.empty(new_cap, dtype=old_arr.dtype)
        if fill != 0:
            out.fill(fill)
        out[:old_arr.shape[0]] = old_arr
        del old_arr
        self.booked[name] = new_size
        self.live.give(old_size)
        return out

    def drop(self, name: str) -> None:
        size = self.booked.pop(name, 0)
        if size:
            self.live.give(size)

    def make_table(self, name: str, slots: int):
        fps = self.alloc_zeros(name + '.fps', slots, np.uint64)
        idx = self.alloc_full(name + '.idx', slots, NONE32, np.uint32)
        mask = np.uint64(slots - 1)
        shift = 65 - slots.bit_length()
        limit = (2 * slots) // 3
        return fps, idx, mask, shift, limit

    def grow_table(self, name: str, fps: np.ndarray, idx: np.ndarray, new_slots: int):
        old_f = self.booked[name + '.fps']
        old_i = self.booked[name + '.idx']
        f_sz = int(new_slots) * 8 + 128
        i_sz = int(new_slots) * 4 + 128
        self.live.take(f_sz + i_sz)
        nfps = np.zeros(new_slots, dtype=np.uint64)
        nidx = np.full(new_slots, NONE32, dtype=np.uint32)
        mask = np.uint64(new_slots - 1)
        shift = 65 - new_slots.bit_length()
        limit = (2 * new_slots) // 3
        _rehash(fps, idx, nfps, nidx, mask, shift)
        del fps, idx
        self.booked[name + '.fps'] = f_sz
        self.booked[name + '.idx'] = i_sz
        self.live.give(old_f + old_i)
        return nfps, nidx, mask, shift, limit

    def release_all(self) -> None:
        self.booked.clear()
        self.live.close()


_ALL_NJITS = (
    _fnv1a64, _fnv1a64_bytes_with_prefix, _fp_bytes, _fp_u32_slice, _rehash,
    _intern_token, _intern_id, _intern_int, _intern_shape, _intern_pair,
    _intern_container_node, _new_scalar_node, _parse_and_pack_step,
)
_ENTRYPOINTS = (
    _rehash,
    _intern_int,
    _intern_token,
    _intern_shape,
    _intern_pair,
    _intern_container_node,
    _new_scalar_node,
    _parse_and_pack_step,
)


def _ub_str(s: str) -> int:
    ln = len(s)
    return (6 * ln + 2) if s.isascii() else (12 * ln + 2)


def _scan_and_prepare(value: Any, check: Any, depth: int = 0) -> tuple[int, int, int]:
    """O(MAX_DEPTH) cursor-index JSON-domain validator and upper-bound classifier.

    Returns ``(mode, ub_json_bytes, rat_norm_bytes)`` where ``mode`` is:
    - ``0``: pure JSON (may contain ``_ExactRationalPair`` leaves tracked in ``rat_norm_bytes``)
    - ``1``: contains ``_BuiltNode`` handles (no ``RecordRef`` or ``StreamingRows``)
    - ``2``: contains ``RecordRef`` or ``StreamingRows``
    Uses at most ``MAX_DEPTH`` stack frames regardless of container width.
    """
    has_built = False
    has_rat = False
    rat_norm_bytes = 0
    rat_copy_ub = 0
    ub_bytes = 0
    _dict = dict
    _list = list
    _str = str
    _int = int
    _float = float
    _bool = bool
    _Built = T._BuiltNode
    _Rat = T._ExactRationalPair
    _SR = T.StreamingRows
    _Ref = V.RecordRef

    # Stack frames have O(MAX_DEPTH) depth:
    # [0, list_obj, child_depth, idx, count] or [1, iter(dict_obj), dict_obj, child_depth]
    frames: list[list[Any]] = []
    cur_val = value
    cur_d = depth
    n_seen = 0

    while True:
        if (n_seen & 15) == 0:
            check()
        n_seen += 1
        t = type(cur_val)
        if t is _str:
            ln = len(cur_val)
            if ln > T.MAX_TOKEN_BYTES:
                raise ContractError('string exceeds token bound')
            ub_bytes += (6 * ln + 2) if cur_val.isascii() else (12 * ln + 2)
        elif t is _int:
            ub_bytes += (cur_val.bit_length() * 302) // 1000 + 3
        elif t is _float:
            # Leave nan/inf refusal exact-matched to json.dumps (ValueError).
            ub_bytes += 32
        elif t is _bool or cur_val is None:
            ub_bytes += 5
        elif t is _dict:
            if cur_d >= T.MAX_DEPTH:
                raise ContractError('record nesting exceeds bound')
            cnt = len(cur_val)
            if cnt > T.MAX_ITEMS:
                raise ContractError('container count exceeds bound')
            if 3 * T._ARRAY_OBJECT + T._BYTES_OBJECT + 512 + 16 * cnt > T.MAX_ROW_WORK_BYTES:
                raise ContractError('record row workspace exceeds fixed 32 MiB import bound')
            ub_bytes += 2 + 2 * cnt
            rat_copy_ub += cnt * 32 + 256
            if cnt > 0:
                frames.append([1, iter(cur_val), cur_val, cur_d + 1])
        elif t is _list:
            if cur_d >= T.MAX_DEPTH:
                raise ContractError('record nesting exceeds bound')
            cnt = len(cur_val)
            if cnt > T.MAX_ITEMS:
                raise ContractError('container count exceeds bound')
            if T._ARRAY_OBJECT + 256 + 4 * cnt > T.MAX_ROW_WORK_BYTES:
                raise ContractError('record row workspace exceeds fixed 32 MiB import bound')
            ub_bytes += 2 + cnt
            rat_copy_ub += cnt * 8 + 128
            if cnt > 0:
                frames.append([0, cur_val, cur_d + 1, 0, cnt])
        elif t is _Rat:
            if cur_d >= T.MAX_DEPTH:
                raise ContractError('record nesting exceeds bound')
            has_rat = True
            nb = (abs(cur_val.numerator).bit_length() + 3) // 4 + 4
            db = (abs(cur_val.denominator).bit_length() + 3) // 4 + 4
            ub_bytes += nb + db + 8
            rat_norm_bytes += 256 + 2 * T._STR_OBJECT + nb + db
        elif t is _Built:
            has_built = True
            ub_bytes += 64
        elif t is _SR or isinstance(cur_val, _Ref):
            return 2, ub_bytes, 0
        else:
            raise ContractError('unsupported JSON-domain type; no coercion')

        while frames:
            top = frames[-1]
            if top[0] == 0:
                idx = top[3]
                if idx < top[4]:
                    cur_val = top[1][idx]
                    cur_d = top[2]
                    top[3] = idx + 1
                    break
                frames.pop()
            else:
                k: Any = next(top[1], _SCAN_DONE)
                if k is _SCAN_DONE:
                    frames.pop()
                    continue
                if type(k) is not _str and not isinstance(k, _str):
                    len(k)  # raises exact TypeError on bool/float/int/object
                    raise TypeError('Object of type ' + type(k).__name__ + ' is not JSON serializable')
                kl = len(k)
                if kl > T.MAX_TOKEN_BYTES:
                    raise ContractError('string exceeds token bound')
                ub_bytes += (6 * kl + 2) if k.isascii() else (12 * kl + 2)
                cur_val = top[2][k]
                cur_d = top[3]
                break
        else:
            break

    total_rat = (rat_norm_bytes + rat_copy_ub) if (has_rat and not has_built) else 0
    return (1 if has_built else 0), ub_bytes, total_rat


def _replace_rationals_funded(value: Any) -> Any:
    t = type(value)
    if t is T._ExactRationalPair:
        return [hex(value.numerator), hex(value.denominator)]
    if t is list:
        out: list[Any] | None = None
        for i, item in enumerate(value):
            nv = _replace_rationals_funded(item)
            if nv is not item:
                if out is None:
                    out = list(value)
                out[i] = nv
        return value if out is None else out
    if t is dict:
        out_d: dict[Any, Any] | None = None
        for k, v in value.items():
            nv = _replace_rationals_funded(v)
            if nv is not v:
                if out_d is None:
                    out_d = dict(value)
                out_d[k] = nv
        return value if out_d is None else out_d
    return value


def _check_surrogates(value: Any) -> None:
    frames: list[list[Any]] = []
    cur = value
    while True:
        tv = type(cur)
        if tv is str or isinstance(cur, str):
            if T._SURROGATE_PAIR.search(cur):
                T._round_trip_refusal()
        elif tv is dict and cur:
            frames.append([1, iter(cur), cur])
        elif tv is list and cur:
            frames.append([0, cur, 0, len(cur)])
        while frames:
            top = frames[-1]
            if top[0] == 0:
                idx = top[2]
                if idx < top[3]:
                    cur = top[1][idx]
                    top[2] = idx + 1
                    break
                frames.pop()
            else:
                k_s: Any = next(top[1], _SCAN_DONE)
                if k_s is _SCAN_DONE:
                    frames.pop()
                    continue
                if T._SURROGATE_PAIR.search(k_s):
                    T._round_trip_refusal()
                cur = top[2][k_s]
                break
        else:
            break


def _encode_pure_json(value: Any) -> bytes:
    try:
        txt = json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False)
        raw = txt.encode('ascii')
        del txt
    except ValueError as exc:
        msg = str(exc)
        if 'Exceeds the limit' in msg or 'integer string conversion' in msg:
            raise ContractError('integer cannot use the unchanged legacy JSON profile') from exc
        raise
    if b'\\ud' in raw:
        _check_surrogates(value)
    return raw


class _CompiledPackState:
    """Shared incremental Numba packer state for both ``pack_canonical_bytes`` and ``RecordBuilder``."""

    def __init__(self, *, scope: Any, check: Any = lambda: None, n_bytes_hint: int | None = None) -> None:
        self.scope = scope
        self.check = check
        self.max_items = T.MAX_ITEMS
        self.max_edges = T.MAX_EDGES
        self.max_depth = T.MAX_DEPTH
        self.max_tok_bytes = T.MAX_TOKEN_BYTES
        self.max_int_bytes = T.MAX_INTEGER_BYTES
        self.max_build_bytes = T.MAX_BUILD_BYTES
        self.max_row_work = T.MAX_ROW_WORK_BYTES
        self.chunk_bytes = T.CHUNK
        self.obj_row_base = 3 * T._ARRAY_OBJECT + T._BYTES_OBJECT + 512
        self.arr_row_base = T._ARRAY_OBJECT + 256

        self.work_budget = WorkBudget(self.max_build_bytes, parent=scope.run_budget)
        self.ba = _BudgetArrays(self.work_budget)
        ba = self.ba

        if n_bytes_hint is None:
            est_n, est_t, est_i, est_e = 512, 256, 256, 1024
            tok_b_cap, int_b_cap, id_b_cap = 8192, 4096, 4096
            nod_slots, tok_slots, int_slots, id_slots, shp_slots, pair_slots = 1024, 512, 512, 256, 128, 256
            sch_cap, skey_cap, shp_key_cap, mag_cap = 2048, 512, 256, 4096
        else:
            nb = n_bytes_hint
            est_n = max(1024, min(self.max_items, nb // 1000))
            est_t = max(512, min(self.max_items, nb // 1500))
            est_i = max(512, min(self.max_items, nb // 4000))
            est_e = max(2048, min(self.max_edges, nb // 80))
            tok_b_cap = max(65536, nb // 24)
            int_b_cap = max(65536, nb // 40)
            id_b_cap = max(4096, est_i * 32)
            nod_slots = _next_pow2(est_n * 2)
            tok_slots = _next_pow2(est_t * 2)
            int_slots = _next_pow2(est_i * 2)
            id_slots = _next_pow2(max(256, est_i * 2))
            shp_slots = 256
            pair_slots = _next_pow2(est_i * 2)
            sch_cap = max(65536, est_e // 4)
            skey_cap = max(4096, est_t)
            shp_key_cap = max(4096, est_t)
            mag_cap = min(self.max_int_bytes, max(65536, nb // 100)) + 16

        self.nod_fps, self.nod_idx, self.nod_mask, self.nod_shift, self.nod_limit = ba.make_table('nod', nod_slots)
        self.tok_fps, self.tok_idx, self.tok_mask, self.tok_shift, self.tok_limit = ba.make_table('tok', tok_slots)
        self.int_fps, self.int_idx, self.int_mask, self.int_shift, self.int_limit = ba.make_table('int', int_slots)
        self.id_fps, self.id_idx, self.id_mask, self.id_shift, self.id_limit = ba.make_table('id', id_slots)
        self.shp_fps, self.shp_idx, self.shp_mask, self.shp_shift, self.shp_limit = ba.make_table('shp', shp_slots)
        self.pair_fps, self.pair_idx, self.pair_mask, self.pair_shift, self.pair_limit = ba.make_table('pair', pair_slots)

        self.node_kind = ba.alloc_empty('node.kind', est_n, np.uint8)
        self.node_payload = ba.alloc_empty('node.payload', est_n, np.uint32)
        self.node_shape = ba.alloc_empty('node.shape', est_n, np.uint32)
        self.node_length = ba.alloc_empty('node.length', est_n, np.uint64)
        self.node_charge = ba.alloc_empty('node.charge', est_n, np.uint64)
        self.node_offset = ba.alloc_zeros('node.offset', est_n + 1, np.uint64)
        self.wt_node_is_hex = ba.alloc_zeros('wt.node_hex', est_n, np.uint8)
        self.wt_node_hex_bits = ba.alloc_zeros('wt.node_bits', est_n, np.int64)
        self.edges = ba.alloc_empty('edge.child', est_e, np.uint32)

        self.token_offsets = ba.alloc_zeros('token.offset', est_t + 1, np.uint64)
        self.token_bytes = ba.alloc_empty('token.bytes', tok_b_cap, np.uint8)
        self.node_of_text = ba.alloc_full('node_of_text', est_t, NONE32, np.uint32)

        self.id_bytes = ba.alloc_empty('id.bytes', id_b_cap, np.uint8)
        self.node_of_ident = ba.alloc_full('node_of_ident', max(128, est_i), NONE32, np.uint32)

        self.int_offsets = ba.alloc_zeros('int.offset', est_i + 1, np.uint64)
        self.int_signs = ba.alloc_empty('int.sign', est_i, np.uint8)
        self.int_modes = ba.alloc_empty('int.mode', est_i, np.uint8)
        self.int_exponents = ba.alloc_empty('int.exponent', est_i, np.uint64)
        self.int_bytes = ba.alloc_empty('int.bytes', int_b_cap, np.uint8)
        self.node_of_int = ba.alloc_full('node_of_int', est_i, NONE32, np.uint32)
        self.node_of_hex = ba.alloc_full('node_of_hex', est_i, NONE32, np.uint32)

        self.shape_offsets = ba.alloc_zeros('shape.offset', shp_slots + 1, np.uint64)
        self.shape_keys = ba.alloc_empty('shape.key', shp_key_cap, np.uint32)
        self.q_num = ba.alloc_empty('q.numerator', est_i, np.uint32)
        self.q_den = ba.alloc_empty('q.denominator', est_i, np.uint32)
        self.node_of_rat = ba.alloc_full('node_of_rat', est_i, NONE32, np.uint32)

        self.float_values: list[float] = []
        self.float_list_booked = sys.getsizeof(self.float_values)
        self.float_list_cap = (self.float_list_booked - T._LIST_OBJECT) // 8
        self.float_items_booked = 0
        ba.live.take(self.float_list_booked)
        ba.booked['float.values'] = self.float_list_booked
        self.float_map = T._Map(ba.live)
        self.float_index = self.float_map.d

        self.cursor = np.zeros(12, dtype=np.int64)
        self.counts = np.zeros(10, dtype=np.int64)
        self.st_kind = np.empty(self.max_depth + 1, dtype=np.int64)
        self.st_start_pos = np.empty(self.max_depth + 1, dtype=np.int64)
        self.st_cstart = np.empty(self.max_depth + 1, dtype=np.int64)
        self.st_kstart = np.empty(self.max_depth + 1, dtype=np.int64)
        self.st_cnt = np.empty(self.max_depth + 1, dtype=np.int64)
        self.scratch_ch = ba.alloc_empty('scratch_ch', sch_cap, np.uint32)
        self.scratch_keys = ba.alloc_empty('scratch_keys', skey_cap, np.uint32)
        self.mag_buf = ba.alloc_empty('mag_buf', mag_cap, np.uint8)
        self.id_tmp = np.empty(32, dtype=np.uint8)
        self.fixed_nodes = np.full(4, -1, dtype=np.int64)

        self.wt_cap = 256
        self.wt_root_tok = np.full(self.wt_cap, -1, dtype=np.int64)
        self.wt_count = np.zeros(self.wt_cap, dtype=np.int64)
        self.wt_ints = np.zeros(self.wt_cap, dtype=np.int64)
        self.wt_max_n = np.zeros(self.wt_cap, dtype=np.int64)
        self.wt_max_d = np.zeros(self.wt_cap, dtype=np.int64)

        self._height_memo: dict[int, int] = {}
        self.peak_builder_bytes = 0
        self.column_bytes_total = 0
        self._closed = False
        self._released = False

    def _grow_node_rows(self) -> None:
        ba = self.ba
        ncap = self.node_kind.shape[0] * 2
        self.node_kind = ba.grow('node.kind', self.node_kind, ncap)
        self.node_payload = ba.grow('node.payload', self.node_payload, ncap)
        self.node_shape = ba.grow('node.shape', self.node_shape, ncap)
        self.node_length = ba.grow('node.length', self.node_length, ncap)
        self.node_charge = ba.grow('node.charge', self.node_charge, ncap)
        self.node_offset = ba.grow('node.offset', self.node_offset, ncap + 1)
        self.wt_node_is_hex = ba.grow('wt.node_hex', self.wt_node_is_hex, ncap)
        self.wt_node_hex_bits = ba.grow('wt.node_bits', self.wt_node_hex_bits, ncap)

    def _handle_rc(self, rc: int, aux: int) -> None:
        ba = self.ba
        if rc == RC_GROW_NOD_TBL:
            self.nod_fps, self.nod_idx, self.nod_mask, self.nod_shift, self.nod_limit = ba.grow_table(
                'nod', self.nod_fps, self.nod_idx, self.nod_idx.shape[0] * 2)
        elif rc == RC_GROW_NOD_ROWS:
            self._grow_node_rows()
        elif rc == RC_GROW_EDGES:
            cur = self.edges.shape[0]
            step = cur * 2 if cur < (64 << 10) else cur + max(cur >> 2, 16384)
            self.edges = ba.grow('edge.child', self.edges, max(step, int(self.counts[6]) + aux + 1024))
        elif rc == RC_GROW_TOK_TBL:
            self.tok_fps, self.tok_idx, self.tok_mask, self.tok_shift, self.tok_limit = ba.grow_table(
                'tok', self.tok_fps, self.tok_idx, self.tok_idx.shape[0] * 2)
        elif rc == RC_GROW_TOK_ROWS:
            tcap = self.node_of_text.shape[0] * 2
            self.token_offsets = ba.grow('token.offset', self.token_offsets, tcap + 1)
            self.node_of_text = ba.grow('node_of_text', self.node_of_text, tcap, NONE32)
        elif rc == RC_GROW_TOK_BYTES:
            cur = self.token_bytes.shape[0]
            step = cur * 2 if cur < (256 << 10) else cur + max(cur >> 2, 65536)
            self.token_bytes = ba.grow(
                'token.bytes', self.token_bytes, max(step, int(self.token_offsets[self.counts[0]]) + aux + 4096))
        elif rc == RC_GROW_INT_TBL:
            self.int_fps, self.int_idx, self.int_mask, self.int_shift, self.int_limit = ba.grow_table(
                'int', self.int_fps, self.int_idx, self.int_idx.shape[0] * 2)
        elif rc == RC_GROW_INT_ROWS:
            icap = self.node_of_hex.shape[0] * 2
            self.int_offsets = ba.grow('int.offset', self.int_offsets, icap + 1)
            self.int_signs = ba.grow('int.sign', self.int_signs, icap)
            self.int_modes = ba.grow('int.mode', self.int_modes, icap)
            self.int_exponents = ba.grow('int.exponent', self.int_exponents, icap)
            self.node_of_int = ba.grow('node_of_int', self.node_of_int, icap, NONE32)
            self.node_of_hex = ba.grow('node_of_hex', self.node_of_hex, icap, NONE32)
        elif rc == RC_GROW_INT_BYTES:
            cur = self.int_bytes.shape[0]
            step = cur * 2 if cur < (256 << 10) else cur + max(cur >> 2, 65536)
            self.int_bytes = ba.grow(
                'int.bytes', self.int_bytes, max(step, int(self.int_offsets[self.counts[2]]) + aux + 4096))
        elif rc == RC_GROW_ID_TBL:
            self.id_fps, self.id_idx, self.id_mask, self.id_shift, self.id_limit = ba.grow_table(
                'id', self.id_fps, self.id_idx, self.id_idx.shape[0] * 2)
        elif rc == RC_GROW_ID_ROWS:
            new_ic = self.node_of_ident.shape[0] * 2
            self.node_of_ident = ba.grow('node_of_ident', self.node_of_ident, new_ic, NONE32)
            self.id_bytes = ba.grow('id.bytes', self.id_bytes, new_ic * 32)
        elif rc == RC_GROW_SHP_TBL:
            self.shp_fps, self.shp_idx, self.shp_mask, self.shp_shift, self.shp_limit = ba.grow_table(
                'shp', self.shp_fps, self.shp_idx, self.shp_idx.shape[0] * 2)
        elif rc == RC_GROW_SHP_ROWS:
            self.shape_offsets = ba.grow('shape.offset', self.shape_offsets, self.shape_offsets.shape[0] * 2)
        elif rc == RC_GROW_SHP_KEYS:
            self.shape_keys = ba.grow(
                'shape.key', self.shape_keys, max(self.shape_keys.shape[0] * 2, int(self.shape_offsets[self.counts[3]]) + aux + 1024))
        elif rc == RC_GROW_PAIR_TBL:
            self.pair_fps, self.pair_idx, self.pair_mask, self.pair_shift, self.pair_limit = ba.grow_table(
                'pair', self.pair_fps, self.pair_idx, self.pair_idx.shape[0] * 2)
        elif rc == RC_GROW_PAIR_ROWS:
            pcap = self.q_num.shape[0] * 2
            self.q_num = ba.grow('q.numerator', self.q_num, pcap)
            self.q_den = ba.grow('q.denominator', self.q_den, pcap)
            self.node_of_rat = ba.grow('node_of_rat', self.node_of_rat, pcap, NONE32)
        elif rc == RC_GROW_SCRATCH_KEYS:
            self.scratch_keys = ba.grow('scratch_keys', self.scratch_keys, self.scratch_keys.shape[0] * 2)
        elif rc == RC_GROW_SCRATCH_CH:
            self.scratch_ch = ba.grow('scratch_ch', self.scratch_ch, self.scratch_ch.shape[0] * 2)
        elif rc == RC_GROW_MAG_BUF:
            self.mag_buf = ba.grow('mag_buf', self.mag_buf, max(self.mag_buf.shape[0] * 2, aux + 16))
        elif rc == RC_GROW_WT:
            new_wt = max(self.wt_cap * 2, aux + 16)
            self.wt_root_tok = np.concatenate((self.wt_root_tok, np.full(new_wt - self.wt_cap, -1, dtype=np.int64)))
            self.wt_count = np.concatenate((self.wt_count, np.zeros(new_wt - self.wt_cap, dtype=np.int64)))
            self.wt_ints = np.concatenate((self.wt_ints, np.zeros(new_wt - self.wt_cap, dtype=np.int64)))
            self.wt_max_n = np.concatenate((self.wt_max_n, np.zeros(new_wt - self.wt_cap, dtype=np.int64)))
            self.wt_max_d = np.concatenate((self.wt_max_d, np.zeros(new_wt - self.wt_cap, dtype=np.int64)))
            self.wt_cap = new_wt
        elif rc in (-21, -22):
            raise ContractError(f'record nesting exceeds bound (at byte {aux})')
        elif rc in (-19, -32):
            raise ContractError(f'container/record count exceeds bound (at byte {aux})')
        elif rc in (-30, -31):
            raise ContractError('record row workspace exceeds fixed 32 MiB import bound')
        elif rc == -33:
            raise ContractError('edge count exceeds bound')
        elif rc == -34:
            raise ContractError('integer exceeds bound')
        elif rc < 0:
            raise ContractError(f'canonical parse error rc={rc} at byte {aux}')
        else:
            raise RuntimeError(f'unexpected rc={rc}')

    def _scalar_node_for(self, node_arr: np.ndarray, idx: int, kind: int, logical_len: int, charge: int) -> int:
        nid = int(node_arr[idx])
        if nid == int(NONE32):
            while True:
                nid = int(_new_scalar_node(
                    kind, idx, logical_len, charge,
                    self.node_kind, self.node_payload, self.node_shape, self.node_length,
                    self.node_charge, self.node_offset, self.counts, self.max_items,
                ))
                if nid >= 0:
                    break
                if nid == -4:
                    raise ContractError('record count exceeds bound')
                self._grow_node_rows()
            node_arr[idx] = np.uint32(nid)
            self.wt_node_is_hex[nid] = 0
        return nid

    def _intern_int_node(self, val_i: int, *, kind: int, logical_len: int, charge: int) -> int:
        absv = -val_i if val_i < 0 else val_i
        sign = 1 if val_i < 0 else 0
        mag_len = (absv.bit_length() + 7) // 8 if absv else 0
        if mag_len > self.max_int_bytes:
            raise ContractError('integer exceeds bound')
        dyadic = mag_len > 8 and (absv & (absv - 1)) == 0
        if dyadic:
            mode, exp, mag_bytes = 1, absv.bit_length() - 1, b''
        else:
            mode, exp, mag_bytes = 0, 0, absv.to_bytes(mag_len, 'little')
        del absv
        if len(mag_bytes) > self.mag_buf.shape[0]:
            self.mag_buf = self.ba.grow('mag_buf', self.mag_buf, max(self.mag_buf.shape[0] * 2, len(mag_bytes) + 16))
        if mag_bytes:
            self.mag_buf[:len(mag_bytes)] = np.frombuffer(mag_bytes, dtype=np.uint8)
        while True:
            iid, _ = _intern_int(
                sign, mode, exp, self.mag_buf, len(mag_bytes),
                self.int_fps, self.int_idx, self.int_mask, self.int_shift, self.int_limit,
                self.int_offsets, self.int_signs, self.int_modes, self.int_exponents,
                self.int_bytes, self.counts, self.node_of_int, self.node_of_hex, self.max_items,
            )
            if iid >= 0:
                break
            if iid == -4:
                raise ContractError('record count exceeds bound')
            self._handle_rc(
                RC_GROW_INT_TBL if iid == -1 else RC_GROW_INT_ROWS if iid == -2 else RC_GROW_INT_BYTES,
                len(mag_bytes),
            )
        node_arr = self.node_of_hex if kind == T.HEX else self.node_of_int
        return self._scalar_node_for(node_arr, int(iid), kind, logical_len, charge)

    def _push_scalar_result(self, nid: int, n_end: int) -> None:
        cs_used = int(self.cursor[3])
        if self.cursor[1] > 0:
            if cs_used >= self.scratch_ch.shape[0]:
                self.scratch_ch = self.ba.grow('scratch_ch', self.scratch_ch, self.scratch_ch.shape[0] * 2)
            self.scratch_ch[cs_used] = np.uint32(nid)
            self.cursor[3] = cs_used + 1
            self.st_cnt[self.cursor[1] - 1] += 1
        else:
            self.fixed_nodes[3] = nid
        self.cursor[0] = n_end
        self.cursor[4] = 1

    def pack_bytes(
        self,
        raw_bytes: bytes | bytearray | memoryview,
        *,
        check: Any = None,
        max_depth: int | None = None,
        reset_wt: bool = False,
    ) -> int:
        """Pack one canonical JSON byte buffer into this shared DAG; return root node index."""
        if check is None:
            check = self.check
        if max_depth is None:
            max_depth = self.max_depth
        n_bytes = len(raw_bytes)
        raw = np.frombuffer(raw_bytes, dtype=np.uint8)
        if raw.flags.writeable:
            raw = raw.view()
            raw.flags.writeable = False

        if reset_wt:
            self.wt_root_tok.fill(-1)
            self.wt_count.fill(0)
            self.wt_ints.fill(0)
            self.wt_max_n.fill(0)
            self.wt_max_d.fill(0)

        self.cursor.fill(0)
        self.cursor[5] = self.chunk_bytes
        self.fixed_nodes[3] = -1

        numba_cfg: Any = numba.config
        err_ctx: Any = np.errstate(over='ignore') if bool(getattr(numba_cfg, 'DISABLE_JIT', False)) else nullcontext()
        with err_ctx:
            while True:
                rc, aux = _parse_and_pack_step(
                    raw, self.cursor, self.counts,
                    self.st_kind, self.st_start_pos, self.st_cstart, self.st_kstart, self.st_cnt,
                    self.scratch_ch, self.scratch_keys, self.mag_buf, self.id_tmp, HEX_VAL,
                    self.tok_fps, self.tok_idx, self.tok_mask, self.tok_shift, self.tok_limit,
                    self.token_offsets, self.token_bytes, self.node_of_text,
                    self.id_fps, self.id_idx, self.id_mask, self.id_shift, self.id_limit,
                    self.id_bytes, self.node_of_ident,
                    self.int_fps, self.int_idx, self.int_mask, self.int_shift, self.int_limit,
                    self.int_offsets, self.int_signs, self.int_modes, self.int_exponents,
                    self.int_bytes, self.node_of_int, self.node_of_hex,
                    self.shp_fps, self.shp_idx, self.shp_mask, self.shp_shift, self.shp_limit,
                    self.shape_offsets, self.shape_keys,
                    self.pair_fps, self.pair_idx, self.pair_mask, self.pair_shift, self.pair_limit,
                    self.q_num, self.q_den, self.node_of_rat,
                    self.nod_fps, self.nod_idx, self.nod_mask, self.nod_shift, self.nod_limit,
                    self.node_kind, self.node_payload, self.node_shape, self.node_length,
                    self.node_charge, self.node_offset, self.edges,
                    self.fixed_nodes,
                    self.wt_root_tok, self.wt_count, self.wt_ints, self.wt_max_n, self.wt_max_d,
                    self.wt_node_is_hex, self.wt_node_hex_bits,
                    T.NULL, T.BOOL, T.INTEGER, T.TEXT, T.IDENT, T.HEX, T.ARRAY, T.OBJECT, T.RATIONAL,
                    self.max_items, self.max_edges, max_depth, self.max_tok_bytes,
                    self.max_int_bytes, self.chunk_bytes,
                    self.max_row_work, self.obj_row_base, self.arr_row_base,
                )
                if rc == RC_DONE:
                    break
                elif rc == RC_CHECK:
                    check()
                elif rc == RC_FLOAT:
                    n_start, n_end = int(self.cursor[0]), int(aux)
                    try:
                        val = float(bytes(raw[n_start:n_end]))
                    except ValueError as exc:
                        raise ContractError(f'invalid float literal at byte {n_start}') from exc
                    if not math.isfinite(val):
                        raise ContractError('non-finite float literal')
                    raw_f = struct.pack('<d', val)
                    fp = T._U64.unpack(raw_f)[0]
                    entry = self.float_index.get(fp)
                    if entry is None:
                        if int(self.counts[5]) >= self.max_items:
                            raise ContractError('record count exceeds bound')
                        cnt = int(self.counts[5])
                        if cnt + 2 > self.node_offset.shape[0]:
                            self._grow_node_rows()
                        fid = len(self.float_values)
                        val_size = sys.getsizeof(val)
                        next_len = fid + 1
                        grow_list = next_len > self.float_list_cap
                        if grow_list:
                            new_cap = next_len + (next_len >> 3) + (3 if next_len < 9 else 6)
                            next_list_bytes = T._LIST_OBJECT + new_cap * 8
                            self.ba.live.take(next_list_bytes + val_size)
                        else:
                            next_list_bytes = 0
                            self.ba.live.take(val_size)
                        self.float_values.append(val)
                        actual_list = sys.getsizeof(self.float_values)
                        if grow_list:
                            if actual_list > next_list_bytes:
                                self.ba.live.take(actual_list - next_list_bytes)
                                next_list_bytes = actual_list
                            delta = self.float_list_booked + next_list_bytes - actual_list
                            if delta > 0:
                                self.ba.live.give(delta)
                            self.float_list_booked = actual_list
                            self.float_list_cap = max(self.float_list_cap, (actual_list - T._LIST_OBJECT) // 8)
                        elif actual_list > self.float_list_booked:
                            self.ba.live.take(actual_list - self.float_list_booked)
                            self.float_list_booked = actual_list
                            self.float_list_cap = max(self.float_list_cap, (actual_list - T._LIST_OBJECT) // 8)
                        self.float_items_booked += val_size
                        self.ba.booked['float.values'] = self.float_list_booked + self.float_items_booked
                        nid = cnt
                        self.float_map.put(fp, (fid, nid), sys.getsizeof(fp) + 56 + 2 * T._INT_OBJECT)
                        self.node_kind[nid] = T.FLOAT
                        self.node_payload[nid] = fid
                        self.node_shape[nid] = 0
                        self.node_length[nid] = n_end - n_start
                        self.node_charge[nid] = 4096
                        self.node_offset[nid + 1] = self.counts[6]
                        self.wt_node_is_hex[nid] = 0
                        self.counts[5] = cnt + 1
                    else:
                        _, nid = entry
                    self._push_scalar_result(nid, n_end)
                elif rc == RC_BIGINT:
                    n_start, n_end = int(self.cursor[0]), int(aux)
                    raw_txt = bytes(raw[n_start:n_end])
                    try:
                        val_i = int(raw_txt.decode('ascii'))
                        can = T.canonical(val_i)
                    except ValueError as exc:
                        raise ContractError('integer cannot use the unchanged legacy JSON profile') from exc
                    if can != raw_txt:
                        raise ContractError('non-canonical integer literal')
                    nid = self._intern_int_node(
                        val_i,
                        kind=T.INTEGER,
                        logical_len=len(raw_txt),
                        charge=max(4096, 4096 + 32 * len(raw_txt)),
                    )
                    self._push_scalar_result(nid, n_end)
                else:
                    self._handle_rc(int(rc), int(aux))

        if int(self.cursor[0]) != n_bytes:
            raise ContractError(f'trailing bytes at byte {int(self.cursor[0])}')
        return int(self.fixed_nodes[3])

    def _ensure_token_capacity(self, exact_len: int) -> int:
        cnt = int(self.counts[0])
        if cnt >= self.max_items:
            raise ContractError('token pool exceeds count bound')
        if cnt >= self.tok_limit:
            self._handle_rc(RC_GROW_TOK_TBL, 0)
        if cnt + 2 > self.token_offsets.shape[0] or cnt + 1 > self.node_of_text.shape[0]:
            self._handle_rc(RC_GROW_TOK_ROWS, 0)
        cur_end = int(self.token_offsets[cnt])
        if cur_end + exact_len > self.token_bytes.shape[0]:
            self._handle_rc(RC_GROW_TOK_BYTES, exact_len + 65536)
        return cur_end

    def _intern_token_slice(self, raw: np.ndarray | None, a: int, b: int) -> int:
        is_self = raw is None
        if is_self:
            cur_raw = self.token_bytes.view()
            cur_raw.flags.writeable = False
        else:
            cur_raw = raw
        while True:
            tid, trc = _intern_token(
                cur_raw, a, b,
                self.tok_fps, self.tok_idx, self.tok_mask, self.tok_shift, self.tok_limit,
                self.token_offsets, self.token_bytes, self.counts, self.node_of_text, self.max_items,
            )
            if tid >= 0:
                return int(tid)
            if tid == -4:
                raise ContractError('token pool exceeds count bound')
            self._handle_rc(
                RC_GROW_TOK_TBL if tid == -1 else RC_GROW_TOK_ROWS if tid == -2 else RC_GROW_TOK_BYTES,
                int(trc),
            )
            if is_self:
                cur_raw = self.token_bytes.view()
                cur_raw.flags.writeable = False

    def _intern_token_streamed(self, value: str) -> tuple[int, int]:
        chunk_work = 2 * T.CHUNK + 4096
        self.ba.live.take(chunk_work)
        exact_len = 0
        pair_check = False
        for part in T.string_parts(value):
            exact_len += len(part)
            pair_check = pair_check or (b'\\ud' in part)
        if pair_check and T._SURROGATE_PAIR.search(value):
            T._round_trip_refusal()
        T.require(exact_len <= self.max_tok_bytes, 'encoded string exceeds token bound')
        cur_end = self._ensure_token_capacity(exact_len)
        at = cur_end
        for part in T.string_parts(value):
            n_p = len(part)
            self.token_bytes[at:at + n_p] = np.frombuffer(part, dtype=np.uint8)
            at += n_p
        self.ba.live.give(chunk_work)
        return self._intern_token_slice(None, cur_end, cur_end + exact_len), exact_len

    def intern_str_piecewise(self, value: str) -> int:
        if len(value) == 64 and T._ID.match(value):
            return self.pack_bytes(_encode_pure_json(value))
        if (len(value) <= 2 * self.max_int_bytes + 4 and T._HEX.fullmatch(value) and value != '-0x0'
                and T._hex_magnitude_bytes(value) <= self.max_int_bytes):
            work = 4096 + 2 * len(value)
            self.ba.live.take(work)
            num = int(value, 16)
            logical = len(value) + 2
            nid = self._intern_int_node(num, kind=T.HEX, logical_len=logical, charge=4096 + 16 * logical)
            del num
            self.ba.live.give(work)
            return nid
        tid, exact_len = self._intern_token_streamed(value)
        return self._scalar_node_for(self.node_of_text, tid, T.TEXT, exact_len, 4096 + 16 * exact_len)

    def _intern_token_bytes(self, raw_tok_bytes: bytes) -> int:
        raw = np.frombuffer(raw_tok_bytes, dtype=np.uint8)
        if raw.flags.writeable:
            raw = raw.view()
            raw.flags.writeable = False
        return self._intern_token_slice(raw, 0, len(raw_tok_bytes))

    def intern_object_tokens(self, token_ids: list[int], child_ids: list[int]) -> int:
        count = len(token_ids)
        T.require(count <= self.max_items, 'container count exceeds bound')
        T.require(self.obj_row_base + 16 * count <= self.max_row_work,
                  'record row workspace exceeds fixed 32 MiB import bound')
        while count > self.scratch_keys.shape[0]:
            self._handle_rc(RC_GROW_SCRATCH_KEYS, count)
        while count > self.scratch_ch.shape[0]:
            self._handle_rc(RC_GROW_SCRATCH_CH, count)
        if count:
            ln = 2 + (count - 1) + count
            for i, tid in enumerate(token_ids):
                self.scratch_keys[i] = np.uint32(tid)
                cid = child_ids[i]
                self.scratch_ch[i] = np.uint32(cid)
                ln += int(self.token_offsets[tid + 1] - self.token_offsets[tid]) + int(self.node_length[cid])
        else:
            ln = 2
        while True:
            sid, rc = _intern_shape(
                self.scratch_keys, 0, count,
                self.shp_fps, self.shp_idx, self.shp_mask, self.shp_shift, self.shp_limit,
                self.shape_offsets, self.shape_keys, self.counts, self.max_items,
            )
            if sid >= 0:
                break
            if sid == -4:
                raise ContractError('record count exceeds bound')
            self._handle_rc(
                RC_GROW_SHP_TBL if sid == -1 else RC_GROW_SHP_ROWS if sid == -2 else RC_GROW_SHP_KEYS,
                int(rc),
            )
        return self._intern_container(T.OBJECT, int(sid), count, ln)

    def _intern_container(self, kind: int, shape_id: int, count: int, ln: int) -> int:
        while True:
            nid, nrc = _intern_container_node(
                kind, shape_id, self.scratch_ch, 0, count, ln,
                self.nod_fps, self.nod_idx, self.nod_mask, self.nod_shift, self.nod_limit,
                self.node_kind, self.node_payload, self.node_shape, self.node_length,
                self.node_charge, self.node_offset, self.edges, self.counts, self.max_items, self.max_edges,
            )
            if nid >= 0:
                self.wt_node_is_hex[nid] = 0
                return int(nid)
            if nid == -4:
                raise ContractError('record count exceeds bound')
            if nid == -5:
                raise ContractError('edge count exceeds bound')
            self._handle_rc(
                RC_GROW_NOD_TBL if nid == -1 else RC_GROW_NOD_ROWS if nid == -2 else RC_GROW_EDGES,
                int(nrc),
            )

    def intern_array(self, child_ids: list[int]) -> int:
        count = len(child_ids)
        T.require(count <= self.max_items, 'container count exceeds bound')
        T.require(self.arr_row_base + 4 * count <= self.max_row_work,
                  'record row workspace exceeds fixed 32 MiB import bound')
        while count > self.scratch_ch.shape[0]:
            self._handle_rc(RC_GROW_SCRATCH_CH, count)
        if count:
            ln = 2 + (count - 1)
            for i, cid in enumerate(child_ids):
                self.scratch_ch[i] = np.uint32(cid)
                ln += int(self.node_length[cid])
        else:
            ln = 2
        if count == 2:
            c0, c1 = int(child_ids[0]), int(child_ids[1])
            if self.node_kind[c0] == T.HEX and self.node_kind[c1] == T.HEX:
                while True:
                    pid = _intern_pair(
                        c0, c1,
                        self.pair_fps, self.pair_idx, self.pair_mask, self.pair_shift, self.pair_limit,
                        self.q_num, self.q_den, self.counts, self.node_of_rat, self.max_items,
                    )
                    if pid >= 0:
                        break
                    if pid == -4:
                        raise ContractError('record count exceeds bound')
                    self._handle_rc(RC_GROW_PAIR_TBL if pid == -1 else RC_GROW_PAIR_ROWS, 0)
                return self._scalar_node_for(self.node_of_rat, int(pid), T.RATIONAL, ln, 4096)
        return self._intern_container(T.ARRAY, 0, count, ln)

    def node_height(self, nid: int) -> int:
        memo = self._height_memo
        hit = memo.get(nid)
        if hit is not None:
            return hit
        stack: list[tuple[int, int]] = [(nid, 0)]
        while stack:
            cur, state = stack[-1]
            if cur in memo:
                stack.pop()
                continue
            k = int(self.node_kind[cur])
            if k not in (T.ARRAY, T.OBJECT, T.RATIONAL):
                memo[cur] = 0
                stack.pop()
                continue
            if k == T.RATIONAL:
                memo[cur] = 1
                stack.pop()
                continue
            ea = int(self.node_offset[cur])
            eb = int(self.node_offset[cur + 1])
            if ea == eb:
                memo[cur] = 1
                stack.pop()
                continue
            if state == 0:
                stack[-1] = (cur, 1)
                for p in range(ea, eb):
                    ch = int(self.edges[p])
                    if ch not in memo:
                        stack.append((ch, 0))
            else:
                mx = 0
                for p in range(ea, eb):
                    h = memo[int(self.edges[p])]
                    mx = max(mx, h)
                memo[cur] = 1 + mx
                stack.pop()
        return memo[nid]

    def _bigint_value(self, index: int) -> int:
        if self.int_modes[index]:
            val = 1 << int(self.int_exponents[index])
        else:
            a = int(self.int_offsets[index])
            b = int(self.int_offsets[index + 1])
            val = int.from_bytes(bytes(self.int_bytes[a:b]), 'little')
        return -val if self.int_signs[index] else val

    def _staging_arrays(self) -> dict[str, Any]:
        n = int(self.counts[5])
        e = int(self.counts[6])
        tokens = int(self.counts[0])
        integers = int(self.counts[2])
        ids = int(self.counts[1])
        shapes = int(self.counts[3])
        pairs = int(self.counts[4])
        tok_bytes_len = int(self.token_offsets[tokens])
        int_bytes_len = int(self.int_offsets[integers])
        shape_key_len = int(self.shape_offsets[shapes])
        return {
            'node.kind': self.node_kind[:n],
            'node.payload': self.node_payload[:n],
            'node.shape': self.node_shape[:n],
            'node.offset': self.node_offset[:n + 1],
            'edge.child': self.edges[:e],
            'shape.offset': self.shape_offsets[:shapes + 1],
            'shape.key': self.shape_keys[:shape_key_len],
            'token.offset': self.token_offsets[:tokens + 1],
            'token.bytes': self.token_bytes[:tok_bytes_len],
            'int.offset': self.int_offsets[:integers + 1],
            'int.bytes': self.int_bytes[:int_bytes_len],
            'int.sign': self.int_signs[:integers],
            'int.mode': self.int_modes[:integers],
            'int.exponent': self.int_exponents[:integers],
            'float.value': self.float_values,
            'id.bytes': self.id_bytes[:ids * 32],
            'q.numerator': self.q_num[:pairs],
            'q.denominator': self.q_den[:pairs],
        }

    def hash_root(self, root: int, *, check: Any = None) -> tuple[str, int]:
        if check is None:
            check = self.check
        arrays = self._staging_arrays()
        open_hasher = getattr(V._compiled_memory_emitter, 'open_hasher', None)
        if open_hasher is not None:
            emitter = open_hasher(arrays, self._bigint_value, self.scope.run_budget)
            if emitter is not None:
                try:
                    return emitter.hash_node(root, check)
                finally:
                    emitter.close()
        float_booked = 0
        if self.float_values:
            float_booked = len(self.float_values) * 8 + 128
            self.ba.live.take(float_booked)
            arrays['float.value'] = np.asarray(self.float_values, dtype='<f8')
        else:
            arrays['float.value'] = _EMPTY_F64
        stub = object.__new__(CompactRecord)
        stub._columns = V._Memory(arrays)
        stub._check = check
        stub._int = self._bigint_value
        access = V._Access(stub._columns)
        emit = stub._renderer(access)
        digest = sha256()
        total = 0

        def write(chunk: Any) -> None:
            nonlocal total
            digest.update(chunk)
            total += len(chunk)

        out = bytearray()
        try:
            emit(root, 0, out, T.CHUNK, write=write)
            if out:
                check()
                write(out)
        finally:
            out.clear()
        if float_booked:
            arrays['float.value'] = _EMPTY_F64
            self.ba.live.give(float_booked)
        return digest.hexdigest(), total

    def extract_widths(self) -> Any:
        raw_widths: dict[str, dict[str, int]] = {}
        for rk in range(self.wt_cap):
            c = int(self.wt_count[rk])
            ints_c = int(self.wt_ints[rk])
            if c == 0 and ints_c == 0:
                continue
            if rk == 0:
                name = '$'
            else:
                tid = int(self.wt_root_tok[rk])
                if tid < 0:
                    continue
                ta, tb = int(self.token_offsets[tid]), int(self.token_offsets[tid + 1])
                name = json.loads(bytes(self.token_bytes[ta:tb]))
            mn = int(self.wt_max_n[rk])
            md = int(self.wt_max_d[rk])
            existing = raw_widths.get(name)
            if existing is None:
                raw_widths[name] = {
                    'count': c,
                    'integers': ints_c,
                    'max_numerator_bits': mn,
                    'max_denominator_bits': md,
                }
            else:
                existing['count'] += c
                existing['integers'] += ints_c
                existing['max_numerator_bits'] = max(existing['max_numerator_bits'], mn)
                existing['max_denominator_bits'] = max(existing['max_denominator_bits'], md)
        return WG._freeze_fields(raw_widths)

    def drop_build_tables(self) -> None:
        self._height_memo.clear()
        self.float_map.clear()
        del self.nod_fps, self.nod_idx, self.tok_fps, self.tok_idx
        del self.int_fps, self.int_idx, self.id_fps, self.id_idx
        del self.shp_fps, self.shp_idx, self.pair_fps, self.pair_idx
        del self.node_of_text, self.node_of_ident, self.node_of_int, self.node_of_hex, self.node_of_rat
        del self.scratch_ch, self.scratch_keys, self.wt_node_is_hex, self.wt_node_hex_bits, self.mag_buf
        for drop_name in ('nod.fps', 'nod.idx', 'tok.fps', 'tok.idx', 'int.fps', 'int.idx',
                          'id.fps', 'id.idx', 'shp.fps', 'shp.idx', 'pair.fps', 'pair.idx',
                          'node_of_text', 'node_of_ident', 'node_of_int', 'node_of_hex', 'node_of_rat',
                          'scratch_ch', 'scratch_keys', 'wt.node_hex', 'wt.node_bits', 'mag_buf'):
            self.ba.drop(drop_name)

    def _check_reachable(self, root: int, appended: Any, referenced: Any) -> None:
        """Refuse appended nodes that the final root DAG does not reach."""
        if not appended or all(idx in referenced for idx in appended):
            return
        n = int(self.counts[5])
        seen: bytearray | None = None
        self.ba.live.take(T._BYTEARRAY_OBJECT + n + 1)
        try:
            seen = bytearray(n)
            seen[root] = 1
            for idx in range(root, -1, -1):
                if not seen[idx]:
                    continue
                k = int(self.node_kind[idx])
                if k == T.RATIONAL:
                    p = int(self.node_payload[idx])
                    c0 = int(self.q_num[p])
                    c1 = int(self.q_den[p])
                    assert c0 < idx and c1 < idx
                    seen[c0] = 1
                    seen[c1] = 1
                elif k in (T.ARRAY, T.OBJECT):
                    ea = int(self.node_offset[idx])
                    eb = int(self.node_offset[idx + 1])
                    for p in range(ea, eb):
                        c = int(self.edges[p])
                        assert c < idx
                        seen[c] = 1
            for idx in appended:
                T.require(seen[idx], 'final root does not reach appended node')
        finally:
            if seen is not None:
                seen.clear()
                seen = None
            self.ba.live.give(T._BYTEARRAY_OBJECT + n + 1)

    def finish_record(
        self,
        root: int,
        *,
        record_schema: str,
        digest_hex: str,
        n_bytes: int,
        appended: Any = (),
        referenced: Any = (),
    ) -> CompactRecord:
        n = int(self.counts[5])
        e = int(self.counts[6])
        tokens = int(self.counts[0])
        integers = int(self.counts[2])
        floats = len(self.float_values)
        ids = int(self.counts[1])
        shapes = int(self.counts[3])
        pairs = int(self.counts[4])
        tok_bytes_len = int(self.token_offsets[tokens])
        int_bytes_len = int(self.int_offsets[integers])
        shape_key_len = int(self.shape_offsets[shapes])

        if n > self.max_items or tokens > self.max_items or e > self.max_edges:
            raise ContractError('record count exceeds bound')

        self._check_reachable(root, appended, referenced)
        self.drop_build_tables()

        refs_dt = np.dtype(T.narrow(max(n, integers, tokens, floats, ids, pairs, shapes)))
        edge_dt = np.dtype(T.narrow(n))
        shape_dt = np.dtype(T.narrow(shapes))
        key_dt = np.dtype(T.narrow(tokens))
        q_dt = np.dtype(T.narrow(n))

        self.peak_builder_bytes = self.work_budget.peak_reserved_bytes

        dtypes = {
            'node.kind': 'u1', 'node.payload': refs_dt, 'node.shape': shape_dt,
            'node.length': '<u8', 'node.charge': '<u8', 'node.offset': '<u8',
            'edge.child': edge_dt, 'shape.offset': '<u8', 'shape.key': key_dt,
            'token.offset': '<u8', 'token.bytes': 'u1', 'int.offset': '<u8',
            'int.bytes': 'u1', 'int.sign': 'u1', 'int.mode': 'u1',
            'int.exponent': '<u8', 'float.value': '<f8', 'id.bytes': 'u1',
            'q.numerator': q_dt, 'q.denominator': q_dt,
        }
        col_counts = {
            'node.kind': n, 'node.payload': n, 'node.shape': n, 'node.length': n,
            'node.charge': n, 'node.offset': n + 1, 'edge.child': e,
            'shape.offset': shapes + 1, 'shape.key': shape_key_len,
            'token.offset': tokens + 1, 'token.bytes': tok_bytes_len,
            'int.offset': integers + 1, 'int.bytes': int_bytes_len,
            'int.sign': integers, 'int.mode': integers, 'int.exponent': integers,
            'float.value': floats, 'id.bytes': ids * 32,
            'q.numerator': pairs, 'q.denominator': pairs,
        }
        total = sum(np.dtype(dtypes[nm]).itemsize * col_counts[nm] for nm in dtypes)
        self.column_bytes_total = total

        identity = LogicalIdentity(record_schema, digest_hex, n_bytes)
        placeholder = {nm: {'dtype': np.dtype(dtypes[nm]).str, 'shape': [col_counts[nm]], 'sha256': '0' * 64}
                       for nm in dtypes}
        bound = len(T.canonical({'schema': T.SCHEMA, 'profile': T.PROFILE, 'features': [], 'root': root,
                                 'identity': identity.to_wire(), 'arrays': placeholder}))
        del placeholder

        bufs: dict[str, Any] = {
            'node.kind': self.node_kind, 'node.payload': self.node_payload, 'node.shape': self.node_shape,
            'node.length': self.node_length, 'node.charge': self.node_charge, 'node.offset': self.node_offset,
            'edge.child': self.edges, 'shape.offset': self.shape_offsets, 'shape.key': self.shape_keys,
            'token.offset': self.token_offsets, 'token.bytes': self.token_bytes,
            'int.offset': self.int_offsets, 'int.bytes': self.int_bytes, 'int.sign': self.int_signs,
            'int.mode': self.int_modes, 'int.exponent': self.int_exponents, 'float.values': self.float_values,
            'id.bytes': self.id_bytes, 'q.numerator': self.q_num, 'q.denominator': self.q_den,
        }
        col_specs = (
            ('node.kind', 'node.kind', n, 'u1'),
            ('node.payload', 'node.payload', n, refs_dt),
            ('node.shape', 'node.shape', n, shape_dt),
            ('node.length', 'node.length', n, '<u8'),
            ('node.charge', 'node.charge', n, '<u8'),
            ('node.offset', 'node.offset', n + 1, '<u8'),
            ('edge.child', 'edge.child', e, edge_dt),
            ('shape.offset', 'shape.offset', shapes + 1, '<u8'),
            ('shape.key', 'shape.key', shape_key_len, key_dt),
            ('token.offset', 'token.offset', tokens + 1, '<u8'),
            ('token.bytes', 'token.bytes', tok_bytes_len, 'u1'),
            ('int.offset', 'int.offset', integers + 1, '<u8'),
            ('int.bytes', 'int.bytes', int_bytes_len, 'u1'),
            ('int.sign', 'int.sign', integers, 'u1'),
            ('int.mode', 'int.mode', integers, 'u1'),
            ('int.exponent', 'int.exponent', integers, '<u8'),
            ('float.value', 'float.values', None, '<f8'),
            ('id.bytes', 'id.bytes', ids * 32, 'u1'),
            ('q.numerator', 'q.numerator', pairs, q_dt),
            ('q.denominator', 'q.denominator', pairs, q_dt),
        )
        ba = self.ba

        def build() -> tuple[bytes, dict[str, np.ndarray]]:
            arrays: dict[str, np.ndarray] = {}
            for col_name, buf_key, limit, dt in col_specs:
                src_arr = bufs.pop(buf_key)
                src_view = src_arr if limit is None else src_arr[:limit]
                raw_bytes_col = np.ascontiguousarray(src_view, dtype=dt).tobytes()
                arrays[col_name] = np.frombuffer(raw_bytes_col, dtype=dt)
                del src_view
                if limit is None:
                    src_arr.clear()
                del src_arr
                ba.drop(buf_key)
            meta_dict = {
                'schema': T.SCHEMA, 'profile': T.PROFILE, 'features': [], 'root': root,
                'identity': identity.to_wire(),
                'arrays': {
                    nm: {
                        'dtype': arr.dtype.str, 'shape': list(arr.shape),
                        'sha256': sha256(memoryview(arr).cast('B')).hexdigest(),
                    }
                    for nm, arr in arrays.items()
                },
            }
            return T.canonical(meta_dict), arrays

        try:
            rec = CompactRecord._from_columns(build, total, scope=self.scope, check=self.check, metadata_bound=bound)
        except MemoryLimitError as exc:
            raise MemoryLimitError(
                f'compact record columns ({total} bytes) do not fit the retained scope; publish large records '
                'as segments instead of an in-memory CompactRecord') from exc
        bufs.clear()
        self.release()
        try:
            self.check()
        except BaseException:
            rec.close()
            raise
        return rec

    def close(self) -> None:
        self._closed = True

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        self.close()
        self._height_memo.clear()
        for attr in (
            'nod_fps', 'nod_idx', 'tok_fps', 'tok_idx', 'int_fps', 'int_idx',
            'id_fps', 'id_idx', 'shp_fps', 'shp_idx', 'pair_fps', 'pair_idx',
            'node_kind', 'node_payload', 'node_shape', 'node_length', 'node_charge', 'node_offset',
            'wt_node_is_hex', 'wt_node_hex_bits', 'edges',
            'token_offsets', 'token_bytes', 'node_of_text',
            'id_bytes', 'node_of_ident',
            'int_offsets', 'int_signs', 'int_modes', 'int_exponents', 'int_bytes',
            'node_of_int', 'node_of_hex', 'shape_offsets', 'shape_keys',
            'q_num', 'q_den', 'node_of_rat', 'scratch_ch', 'scratch_keys', 'mag_buf',
            'wt_root_tok', 'wt_count', 'wt_ints', 'wt_max_n', 'wt_max_d',
        ):
            if hasattr(self, attr):
                delattr(self, attr)
        if hasattr(self, 'float_map'):
            self.float_map.clear()
        if hasattr(self, 'float_values'):
            self.float_values.clear()
        self.ba.release_all()


class _CompiledRecordBuilderBackend:
    """Backend compatible with ``RecordBuilder`` owning ``_CompiledPackState``."""

    def __init__(self, scope: Any, check: Any = lambda: None) -> None:
        self.scope = scope
        self.check = check
        self.state = _CompiledPackState(scope=scope, check=check)
        self.work_budget = self.state.work_budget
        self.live = self.state.ba.live
        self._build_token = object()
        self._referenced: set[int] = set()
        self.memo_hits = 0

    def _ub_peak(self, ub_bytes: int) -> int:
        return 3 * ub_bytes + 2 * T._STR_OBJECT + T._BYTES_OBJECT + 512

    def _try_pack_pure_json(
        self,
        value: Any,
        ub_bytes: int,
        rat_norm_bytes: int = 0,
        *,
        max_depth: int | None = None,
        need_digest: bool = False,
    ) -> tuple[int, str | None, int] | None:
        """Pre-admit proven upper bound before ``json.dumps``; return ``None`` without encoding if declined."""
        if ub_bytes > (2 << 20):
            return None
        ub_peak = self._ub_peak(ub_bytes)
        raw_lease = self.work_budget.try_reserve(ub_peak + rat_norm_bytes, category='record-workspace')
        if not raw_lease.__enter__():
            raw_lease.__exit__(None, None, None)
            return None
        prepared = _replace_rationals_funded(value) if rat_norm_bytes > 0 else value
        # Leave raw_lease active on exception frames for traceback retention.
        raw = _encode_pure_json(prepared)
        del prepared
        nid = self.state.pack_bytes(raw, check=self.check, max_depth=max_depth)
        sha_hex = sha256(raw).hexdigest() if need_digest else None
        n_bytes = len(raw) if need_digest else 0
        del raw
        raw_lease.__exit__(None, None, None)
        return nid, sha_hex, n_bytes

    def _intern_key_tid(self, k: str) -> int:
        ub = _ub_str(k)
        if ub <= (2 << 20):
            lease = self.work_budget.try_reserve(self._ub_peak(ub), category='record-workspace')
            if lease.__enter__():
                # Leave lease active on exception frames for traceback retention.
                raw = _encode_pure_json(k)
                tid = self.state._intern_token_bytes(raw)
                del raw
                lease.__exit__(None, None, None)
                return tid
            lease.__exit__(None, None, None)
        tid, _ = self.state._intern_token_streamed(k)
        return tid

    def _add_piecewise(
        self,
        value: Any,
        depth: int,
        pre_scanned: tuple[int, int, int] | None = None,
    ) -> int:
        """Bounded piecewise builder reusing ``_intern_*`` with zero whole-value JSON buffer."""
        mode, ub_bytes, rat_norm = (
            _scan_and_prepare(value, self.check, depth=depth)
            if pre_scanned is None
            else pre_scanned
        )
        if mode == 2:
            raise ContractError(T._PURE_JSON_REF_ERROR)
        if mode == 0:
            packed = self._try_pack_pure_json(
                value, ub_bytes, rat_norm_bytes=rat_norm,
                max_depth=self.state.max_depth - depth, need_digest=False,
            )
            if packed is not None:
                return packed[0]

        t = type(value)
        if t is T._BuiltNode:
            if value.token is not self._build_token:
                raise ContractError('foreign built node')
            nid = value.index
            need = self.state.node_height(nid)
            T.require(depth + need <= T.MAX_DEPTH, 'record nesting exceeds bound')
            self._referenced.add(nid)
            return nid
        if t is T._ExactRationalPair:
            T.require(depth < T.MAX_DEPTH, 'record nesting exceeds bound')
            rat_work = 256 + 2 * ((abs(value.numerator).bit_length() + 3) // 4 + (abs(value.denominator).bit_length() + 3) // 4)
            self.state.ba.live.take(rat_work)
            n_id = self.state.intern_str_piecewise(hex(value.numerator))
            d_id = self.state.intern_str_piecewise(hex(value.denominator))
            res = self.state.intern_array([n_id, d_id])
            self.state.ba.live.give(rat_work)
            return res
        if t is list:
            T.require(depth < T.MAX_DEPTH, 'record nesting exceeds bound')
            cnt = len(value)
            cont_work = T._LIST_OBJECT + cnt * 8 + 128
            self.state.ba.live.take(cont_work)
            cids = [self._add_piecewise(item, depth + 1) for item in value]
            res = self.state.intern_array(cids)
            del cids
            self.state.ba.live.give(cont_work)
            return res
        if t is dict:
            T.require(depth < T.MAX_DEPTH, 'record nesting exceeds bound')
            cnt = len(value)
            cont_work = T._LIST_OBJECT + cnt * (2 * 8 + T._INT_OBJECT) + 256
            self.state.ba.live.take(cont_work)
            keys = sorted(value)
            tids = [self._intern_key_tid(k) for k in keys]
            cids = [self._add_piecewise(value[k], depth + 1) for k in keys]
            res = self.state.intern_object_tokens(tids, cids)
            del keys, tids, cids
            self.state.ba.live.give(cont_work)
            return res
        if t is str:
            return self.state.intern_str_piecewise(value)
        ub = ((value.bit_length() * 302) // 1000 + 3) if t is int else 32
        need = 3 * ub + 2 * T._STR_OBJECT + T._BYTES_OBJECT + 64
        raw_lease = self.work_budget.reserve(need, category='record-workspace')
        raw_lease.__enter__()
        # Leave raw_lease active on exception frames for traceback retention.
        raw = _encode_pure_json(value)
        nid = self.state.pack_bytes(raw, check=self.check, max_depth=self.state.max_depth - depth)
        del raw
        raw_lease.__exit__(None, None, None)
        return nid

    def _pack_root(self, value: Any, *, has_appended: bool) -> tuple[int, str, int] | None:
        scanned = _scan_and_prepare(value, self.check, depth=0)
        mode, ub_bytes, rat_norm = scanned
        if mode == 2:
            raise ContractError(T._PURE_JSON_REF_ERROR)
        if mode == 0:
            packed = self._try_pack_pure_json(value, ub_bytes, rat_norm_bytes=rat_norm, need_digest=True)
            if packed is not None:
                root, sha_hex, n_bytes = packed
                assert sha_hex is not None
                return root, sha_hex, n_bytes
            if not has_appended:
                return None
        root = self._add_piecewise(value, 0, pre_scanned=scanned)
        sha_hex, n_bytes = self.state.hash_root(root, check=self.check)
        return root, sha_hex, n_bytes

    def append_one(self, value: Any, *, has_appended: bool) -> tuple[int, str, int] | None:
        return self._pack_root(value, has_appended=has_appended)

    def finish_all(self, value: Any, record_schema: str, appended: Any) -> CompactRecord | None:
        res = self._pack_root(value, has_appended=bool(appended))
        if res is None:
            return None
        root, sha_hex, n_bytes = res
        return self.state.finish_record(
            root,
            record_schema=record_schema,
            digest_hex=sha_hex,
            n_bytes=n_bytes,
            appended=appended,
            referenced=self._referenced,
        )

    def close(self) -> None:
        self.state.close()

    def release(self) -> None:
        self._referenced.clear()
        self.state.release()


def pack_canonical_bytes(
    raw_bytes: bytes | bytearray | memoryview,
    *,
    record_schema: str,
    scope: Any,
    check: Any = lambda: None,
    scan_widths: bool = False,
    digest_hex: str | None = None,
):
    """Pack canonical ASCII JSON bytes directly into a 20-column ``CompactRecord``.

    Returns ``(record, frozen_widths_or_none, peak_builder_bytes, column_bytes_total)``.
    """
    LogicalIdentity(record_schema, '0' * 64, 0)
    state = _CompiledPackState(scope=scope, check=check, n_bytes_hint=len(raw_bytes))
    root = state.pack_bytes(raw_bytes, check=check)
    widths = state.extract_widths() if scan_widths else None
    if digest_hex is None:
        digest_hex = sha256(raw_bytes).hexdigest()
    rec = state.finish_record(
        root,
        record_schema=record_schema,
        digest_hex=digest_hex,
        n_bytes=len(raw_bytes),
    )
    return rec, widths, state.peak_builder_bytes, state.column_bytes_total


# ---------------------------------------------------------------------------
# Keyed Numba cache provenance, self-test, compilation locking & hook route
# ---------------------------------------------------------------------------

_PROVENANCE_SCHEMA = 'atlas.record-codec.numba-cache-provenance.v2'
_PROVENANCE_FILENAME = _NUMBA_CACHE.PROVENANCE_FILENAME
_MODULE_PREFIX = 'compiled_record_codec'
_ROUTE_NAME = 'compiled:numba-canonical-bytes'
_ENV_CACHE_DIR = 'ATLAS_RECORD_CODEC_CACHE'
_ENV_CACHE_KEY = 'ATLAS_RECORD_CODEC_CACHE_KEY'
_ENV_CACHE_ROOT = 'ATLAS_RECORD_CODEC_CACHE_ROOT'
_ENV_SOURCE_ID = 'ATLAS_RECORD_CODEC_SOURCE_IDENTITY'
_CODEC_PATH = Path(__file__).resolve()
_ROUTE_LOCK = _NUMBA_CACHE.CACHE_LOCK
_INSTALLED_INFO: dict[str, Any] | None = None

_RouteError = _NUMBA_CACHE.RouteError
fallback_route_reason = _NUMBA_CACHE.fallback_route_reason
is_safe_cache_dir = _NUMBA_CACHE.is_safe_cache_dir


def default_cache_root() -> Path:
    """User-owned shared compiled record codec cache root outside pinned/hashed package trees."""
    return _NUMBA_CACHE.default_cache_root('record-codec-cache', env_var=_ENV_CACHE_ROOT)


def rebind_cache_dir(cache_dir: str | os.PathLike[str]) -> str:
    """Bind ``NUMBA_CACHE_DIR`` and enable caching for compiled record codec dispatchers."""
    return _NUMBA_CACHE.rebind_cache_dir(_ALL_NJITS, cache_dir)


def cache_load_only():
    """Force compiled record codec dispatchers to load from disk cache only, blocking compile."""
    return _NUMBA_CACHE.cache_load_only(_ALL_NJITS, label=_MODULE_PREFIX)


def disable_compile(*, require_entrypoints: bool = True) -> list[str]:
    """Lock compilation on all populated compiled record codec dispatchers."""
    return _NUMBA_CACHE.disable_compile(
        _ALL_NJITS,
        _ENTRYPOINTS,
        label=_MODULE_PREFIX,
        require_entrypoints=require_entrypoints,
    )


def cache_provenance(*, source_identity: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return ``(cache_key, provenance_dict)`` bound to codec source, toolchain, and CPU."""
    return _NUMBA_CACHE.cache_provenance(
        schema=_PROVENANCE_SCHEMA,
        source_paths=(_CODEC_PATH,),
        source_identity=source_identity,
    )


def cache_generation(*, source_identity: str | None = None) -> str:
    """Return only the 64-hex compiled record codec ``cache_key``."""
    return cache_provenance(source_identity=source_identity)[0]


def verify_cache_dir(
    cache_dir: str | os.PathLike[str],
    *,
    expected_key: str | None = None,
    source_identity: str | None = None,
    require_dir_name: bool = True,
) -> dict[str, Any]:
    """Offline build/qualification: verify ``cache_dir`` provenance and compiled artefacts."""
    return _NUMBA_CACHE.verify_cache_dir(
        cache_dir,
        schema=_PROVENANCE_SCHEMA,
        source_paths=(_CODEC_PATH,),
        module_prefix=_MODULE_PREFIX,
        entrypoints=_ENTRYPOINTS,
        label='compiled-record-codec',
        expected_key=expected_key,
        source_identity=source_identity,
        require_dir_name=require_dir_name,
    )


def _self_test() -> None:
    """Exercise all compiled record codec @njit entrypoints and verify parity against RecordCodec."""
    from atlas_tectonics._private.codecs.content_cache import create_retained_scope

    sample = {
        'arr': [f'tok_{i:04d}' for i in range(800)],
        'big': 10 ** 19,
        'bools': [True, False, None],
        'f': -0.0,
        'hex_txt': '0x01',
        'id': 'a' * 64,
        'q': ['0x1', hex(1 << 80)],
        'surr': chr(0x1F600),
    }
    raw = T.canonical(sample)
    budget = WorkBudget(64 << 20)
    scope = create_retained_scope(budget, process_epoch='record-codec-self-test')
    prev_factory = T._compiled_builder_factory
    try:
        scan_ref = WG.OptionalScan()
        scan_ref.feed(raw)
        ref_w = scan_ref.result()
        ref = T.RecordCodec().pack_record(sample, record_schema='test.record-codec.v1', scope=scope, check=lambda: None)
        ref_id = ref.identity()
        ref.close()

        got, got_w, _, _ = pack_canonical_bytes(
            raw, record_schema='test.record-codec.v1', scope=scope, check=lambda: None, scan_widths=True,
        )
        got._validate()
        assert got.identity() == ref_id
        assert got_w == ref_w
        got.close()

        T._compiled_builder_factory = _CompiledRecordBuilderBackend
        rb = T.RecordBuilder(scope=scope, pure_json=True)
        h0 = rb.append('0x1', record_schema='test.record-codec.row.v1')
        h1 = rb.append('0x2', record_schema='test.record-codec.row.v1')
        h2 = rb.append(
            {'big': 10 ** 19, 'f': -0.0, 'id': 'b' * 64, 'q': T._ExactRationalPair(3, 5)},
            record_schema='test.record-codec.row.v1',
        )
        rb_root = {'pair': [h0, h1], 'row': h2, 'q': T._ExactRationalPair(7, 9), 'txt': 'self-test'}
        rb_rec = rb.finish(rb_root, record_schema='test.record-codec.root.v1')
        rb_rec._validate()
        rb_expected = T.RecordCodec().pack_record(
            {
                'pair': ['0x1', '0x2'],
                'row': {'big': 10 ** 19, 'f': -0.0, 'id': 'b' * 64, 'q': ['0x3', '0x5']},
                'q': ['0x7', '0x9'],
                'txt': 'self-test',
            },
            record_schema='test.record-codec.root.v1',
            scope=scope,
            check=lambda: None,
        )
        assert rb_rec.identity() == rb_expected.identity()
        rb_expected.close()
        rb_rec.close()
        del h0, h1, h2, rb_root
        rb.close()

        for fn in _ENTRYPOINTS:
            dispatcher: Any = fn
            sigs = getattr(dispatcher, 'signatures', ())
            numba_cfg: Any = numba.config
            if not bool(getattr(numba_cfg, 'DISABLE_JIT', False)):
                if fn in (_rehash, _parse_and_pack_step):
                    assert len(sigs) == 1, f'expected 1 signature for {dispatcher.__name__}, got {len(sigs)}'
                else:
                    assert len(sigs) >= 1, f'expected compiled signatures for {dispatcher.__name__}, got 0'
    finally:
        T._compiled_builder_factory = prev_factory
        scope.close()
    assert budget.reserved_bytes == 0


def _load_cached_entrypoints() -> None:
    """Deserialise all 8 Python-called @njit entrypoints from disk cache with minimal operands."""
    old_fps = np.zeros(8, dtype=np.uint64)
    old_idx = np.full(8, NONE32, dtype=np.uint32)
    new_fps = np.zeros(16, dtype=np.uint64)
    new_idx = np.full(16, NONE32, dtype=np.uint32)
    _rehash(old_fps, old_idx, new_fps, new_idx, np.uint64(15), 61)

    int_fps = np.zeros(8, dtype=np.uint64)
    int_idx = np.full(8, NONE32, dtype=np.uint32)
    int_offsets = np.zeros(4, dtype=np.uint64)
    int_signs = np.zeros(3, dtype=np.uint8)
    int_modes = np.zeros(3, dtype=np.uint8)
    int_exponents = np.zeros(3, dtype=np.uint64)
    int_bytes = np.zeros(8, dtype=np.uint8)
    mag_buf = np.zeros(8, dtype=np.uint8)
    counts = np.zeros(10, dtype=np.int64)
    node_of_int = np.full(3, NONE32, dtype=np.uint32)
    node_of_hex = np.full(3, NONE32, dtype=np.uint32)
    _intern_int(
        0, 0, 0, mag_buf, 0,
        int_fps, int_idx, np.uint64(7), 62, 5,
        int_offsets, int_signs, int_modes, int_exponents, int_bytes,
        counts, node_of_int, node_of_hex, 100,
    )

    node_kind = np.zeros(4, dtype=np.uint8)
    node_payload = np.zeros(4, dtype=np.uint32)
    node_shape = np.zeros(4, dtype=np.uint32)
    node_length = np.zeros(4, dtype=np.uint64)
    node_charge = np.zeros(4, dtype=np.uint64)
    node_offset = np.zeros(5, dtype=np.uint64)
    _new_scalar_node(
        0, 0, 4, 4096,
        node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
        counts, 100,
    )

    raw = np.frombuffer(b'null', dtype=np.uint8)
    cursor = np.zeros(12, dtype=np.int64)
    cursor[5] = 65536
    counts.fill(0)
    node_of_int.fill(NONE32)
    node_of_hex.fill(NONE32)
    st_i = np.empty(4, dtype=np.int64)
    scratch_u4 = np.empty(4, dtype=np.uint32)
    id_tmp = np.empty(32, dtype=np.uint8)
    u8_a = np.zeros(8, dtype=np.uint64)
    u4_a = np.full(8, NONE32, dtype=np.uint32)
    u8_rows = np.zeros(5, dtype=np.uint64)
    u4_rows = np.full(4, NONE32, dtype=np.uint32)
    u1_rows = np.zeros(8, dtype=np.uint8)
    edges = np.zeros(4, dtype=np.uint32)
    fixed_nodes = np.full(4, -1, dtype=np.int64)
    wt_i = np.zeros(4, dtype=np.int64)
    wt_u1 = np.zeros(4, dtype=np.uint8)
    _parse_and_pack_step(
        raw, cursor, counts,
        st_i, st_i, st_i, st_i, st_i,
        scratch_u4, scratch_u4, mag_buf, id_tmp, HEX_VAL,
        u8_a, u4_a, np.uint64(7), 62, 5, u8_rows, u1_rows, u4_rows,
        u8_a, u4_a, np.uint64(7), 62, 5, np.zeros(128, dtype=np.uint8), u4_rows,
        u8_a, u4_a, np.uint64(7), 62, 5, u8_rows, u1_rows, u1_rows, u8_rows, u1_rows, u4_rows, u4_rows,
        u8_a, u4_a, np.uint64(7), 62, 5, u8_rows, scratch_u4,
        u8_a, u4_a, np.uint64(7), 62, 5, scratch_u4, scratch_u4, u4_rows,
        u8_a, u4_a, np.uint64(7), 62, 5, node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
        fixed_nodes,
        wt_i, wt_i, wt_i, wt_i, wt_i, wt_u1, wt_i,
        0, 1, 2, 4, 5, 6, 7, 8, 9,
        100, 100, 128, 1024, 1024, 65536,
        1 << 20, 768, 320,
    )

    tok_raw = np.frombuffer(b'"a"', dtype=np.uint8)
    if tok_raw.flags.writeable:
        tok_raw = tok_raw.view()
        tok_raw.flags.writeable = False
    counts_ep = np.zeros(10, dtype=np.int64)
    _intern_token(
        tok_raw, 0, 3,
        np.zeros(8, dtype=np.uint64), np.full(8, NONE32, dtype=np.uint32), np.uint64(7), 62, 5,
        np.zeros(5, dtype=np.uint64), np.zeros(8, dtype=np.uint8), counts_ep, np.full(4, NONE32, dtype=np.uint32), 100,
    )
    _intern_shape(
        scratch_u4, 0, 0,
        np.zeros(8, dtype=np.uint64), np.full(8, NONE32, dtype=np.uint32), np.uint64(7), 62, 5,
        np.zeros(5, dtype=np.uint64), np.empty(4, dtype=np.uint32), counts_ep, 100,
    )
    _intern_pair(
        0, 1,
        np.zeros(8, dtype=np.uint64), np.full(8, NONE32, dtype=np.uint32), np.uint64(7), 62, 5,
        np.zeros(4, dtype=np.uint32), np.zeros(4, dtype=np.uint32), counts_ep, np.full(4, NONE32, dtype=np.uint32), 100,
    )
    _intern_container_node(
        T.ARRAY, 0, scratch_u4, 0, 0, 2,
        np.zeros(8, dtype=np.uint64), np.full(8, NONE32, dtype=np.uint32), np.uint64(7), 62, 5,
        np.zeros(4, dtype=np.uint8), np.zeros(4, dtype=np.uint32), np.zeros(4, dtype=np.uint32),
        np.zeros(4, dtype=np.uint64), np.zeros(4, dtype=np.uint64), np.zeros(5, dtype=np.uint64),
        np.zeros(4, dtype=np.uint32), counts_ep, 100, 100,
    )


def prewarm_cache(
    cache_root: str | os.PathLike[str],
    *,
    lock: bool = False,
    source_identity: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build/qualification only: compile in private staging dir, self-test, seal, and publish."""
    return _NUMBA_CACHE.prewarm_cache(
        cache_root,
        schema=_PROVENANCE_SCHEMA,
        source_paths=(_CODEC_PATH,),
        module_prefix=_MODULE_PREFIX,
        dispatchers=_ALL_NJITS,
        entrypoints=_ENTRYPOINTS,
        self_test=_self_test,
        label='compiled-record-codec',
        staging_prefix='rec-codec',
        lock=lock,
        source_identity=source_identity,
    )


def ensure_warm_cache(
    cache_root: str | os.PathLike[str],
    *,
    source_identity: str | None = None,
) -> tuple[str, str]:
    """Select immutable ``(cache_dir, cache_key)`` under ``cache_root``; warm in child if absent."""
    return _NUMBA_CACHE.ensure_warm_cache(
        cache_root,
        schema=_PROVENANCE_SCHEMA,
        source_paths=(_CODEC_PATH,),
        prewarm_module='atlas_tectonics._private.codecs.compiled_record_codec',
        label='compiled-record-codec',
        source_identity=source_identity,
        env_source_identity=_ENV_SOURCE_ID,
    )


def _set_hook(enabled: bool) -> None:
    from atlas_tectonics._private.integration.geometry import (
        exchange_record_patch as XP,
    )

    XP._compiled_pack_bytes = pack_canonical_bytes if enabled else None
    T._compiled_builder_factory = _CompiledRecordBuilderBackend if enabled else None


def uninstall() -> None:
    """Clear ``exchange_record_patch._compiled_pack_bytes``, ``record_tables._compiled_builder_factory``, and route state."""
    global _INSTALLED_INFO
    with _ROUTE_LOCK:
        _set_hook(False)
        _INSTALLED_INFO = None


def installed_info() -> dict[str, Any] | None:
    """Return a copy of the active compiled record codec route state, if installed."""
    with _ROUTE_LOCK:
        return None if _INSTALLED_INFO is None else dict(_INSTALLED_INFO)


def installed_generation() -> str | None:
    """Return the active immutable cache generation identifier (64-hex string), if installed."""
    with _ROUTE_LOCK:
        return None if _INSTALLED_INFO is None else _INSTALLED_INFO['generation']


def install(cache_dir: str | os.PathLike[str] | None = None, *, lock: bool = True) -> str:
    """Install ``exchange_record_patch._compiled_pack_bytes`` and ``record_tables._compiled_builder_factory`` under ``CACHE_LOCK``.

    When ``cache_dir`` (or ``ATLAS_RECORD_CODEC_CACHE``) is supplied, deserialises from disk
    cache under ``cache_load_only()`` and locks via ``disable_compile(require_entrypoints=True)``
    when ``lock=True``. When neither is supplied, binds for JIT-in-memory use.
    """
    global _INSTALLED_INFO

    def _apply() -> None:
        _set_hook(True)

    def _clear() -> None:
        global _INSTALLED_INFO
        _set_hook(False)
        _INSTALLED_INFO = None

    with _ROUTE_LOCK:
        info = _NUMBA_CACHE.install_cached_route(
            cache_dir=cache_dir,
            env_cache_var=_ENV_CACHE_DIR,
            env_key_var=_ENV_CACHE_KEY,
            dispatchers=_ALL_NJITS,
            entrypoints=_ENTRYPOINTS,
            load_entrypoints=_load_cached_entrypoints,
            label='compiled-record-codec',
            route_name=_ROUTE_NAME,
            lock=lock,
            require_cache_dir=False,
            apply_hook=_apply,
            clear_hook=_clear,
        )
        _INSTALLED_INFO = info
        return info['route']
