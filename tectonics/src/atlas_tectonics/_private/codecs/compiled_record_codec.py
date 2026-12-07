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
from atlas_tectonics._private.codecs.compact_contracts import (
    ContractError,
    LogicalIdentity,
)
from atlas_tectonics._private.codecs.record_views import CompactRecord
from atlas_tectonics._private.integration import width_gate as WG
from atlas_tectonics.integration.resources import MemoryLimitError, WorkBudget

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
_ENTRYPOINTS = (_rehash, _intern_int, _new_scalar_node, _parse_and_pack_step)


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
    n_bytes = len(raw_bytes)
    raw = np.frombuffer(raw_bytes, dtype=np.uint8)
    if raw.flags.writeable:
        raw = raw.view()
        raw.flags.writeable = False

    max_items = T.MAX_ITEMS
    max_edges = T.MAX_EDGES
    max_depth = T.MAX_DEPTH
    max_tok_bytes = T.MAX_TOKEN_BYTES
    max_int_bytes = T.MAX_INTEGER_BYTES
    max_build_bytes = T.MAX_BUILD_BYTES
    max_row_work = T.MAX_ROW_WORK_BYTES
    chunk_bytes = T.CHUNK
    obj_row_base = 3 * T._ARRAY_OBJECT + T._BYTES_OBJECT + 512
    arr_row_base = T._ARRAY_OBJECT + 256

    work_budget = WorkBudget(max_build_bytes, parent=scope.run_budget)
    ba = _BudgetArrays(work_budget)

    est_n = max(1024, min(max_items, n_bytes // 1000))
    est_t = max(512, min(max_items, n_bytes // 1500))
    est_i = max(512, min(max_items, n_bytes // 4000))
    est_e = max(2048, min(max_edges, n_bytes // 80))

    nod_fps, nod_idx, nod_mask, nod_shift, nod_limit = ba.make_table('nod', _next_pow2(est_n * 2))
    tok_fps, tok_idx, tok_mask, tok_shift, tok_limit = ba.make_table('tok', _next_pow2(est_t * 2))
    int_fps, int_idx, int_mask, int_shift, int_limit = ba.make_table('int', _next_pow2(est_i * 2))
    id_fps, id_idx, id_mask, id_shift, id_limit = ba.make_table('id', _next_pow2(max(256, est_i * 2)))
    shp_fps, shp_idx, shp_mask, shp_shift, shp_limit = ba.make_table('shp', 256)
    pair_fps, pair_idx, pair_mask, pair_shift, pair_limit = ba.make_table('pair', _next_pow2(est_i * 2))

    node_kind = ba.alloc_empty('node.kind', est_n, np.uint8)
    node_payload = ba.alloc_empty('node.payload', est_n, np.uint32)
    node_shape = ba.alloc_empty('node.shape', est_n, np.uint32)
    node_length = ba.alloc_empty('node.length', est_n, np.uint64)
    node_charge = ba.alloc_empty('node.charge', est_n, np.uint64)
    node_offset = ba.alloc_zeros('node.offset', est_n + 1, np.uint64)
    wt_node_is_hex = ba.alloc_zeros('wt.node_hex', est_n, np.uint8)
    wt_node_hex_bits = ba.alloc_zeros('wt.node_bits', est_n, np.int64)
    edges = ba.alloc_empty('edge.child', est_e, np.uint32)

    token_offsets = ba.alloc_zeros('token.offset', est_t + 1, np.uint64)
    token_bytes = ba.alloc_empty('token.bytes', max(65536, n_bytes // 24), np.uint8)
    node_of_text = ba.alloc_full('node_of_text', est_t, NONE32, np.uint32)

    id_bytes = ba.alloc_empty('id.bytes', max(4096, est_i * 32), np.uint8)
    node_of_ident = ba.alloc_full('node_of_ident', max(128, est_i), NONE32, np.uint32)

    int_offsets = ba.alloc_zeros('int.offset', est_i + 1, np.uint64)
    int_signs = ba.alloc_empty('int.sign', est_i, np.uint8)
    int_modes = ba.alloc_empty('int.mode', est_i, np.uint8)
    int_exponents = ba.alloc_empty('int.exponent', est_i, np.uint64)
    int_bytes = ba.alloc_empty('int.bytes', max(65536, n_bytes // 40), np.uint8)
    node_of_int = ba.alloc_full('node_of_int', est_i, NONE32, np.uint32)
    node_of_hex = ba.alloc_full('node_of_hex', est_i, NONE32, np.uint32)

    shape_offsets = ba.alloc_zeros('shape.offset', 256 + 1, np.uint64)
    shape_keys = ba.alloc_empty('shape.key', max(4096, est_t), np.uint32)
    q_num = ba.alloc_empty('q.numerator', est_i, np.uint32)
    q_den = ba.alloc_empty('q.denominator', est_i, np.uint32)
    node_of_rat = ba.alloc_full('node_of_rat', est_i, NONE32, np.uint32)

    float_values: list[float] = []
    float_list_booked = sys.getsizeof(float_values)
    float_list_cap = (float_list_booked - T._LIST_OBJECT) // 8
    float_items_booked = 0
    ba.live.take(float_list_booked)
    ba.booked['float.values'] = float_list_booked
    float_map = T._Map(ba.live)
    float_index = float_map.d

    cursor = np.zeros(12, dtype=np.int64)
    cursor[5] = chunk_bytes
    counts = np.zeros(10, dtype=np.int64)
    st_kind = np.empty(max_depth + 1, dtype=np.int64)
    st_start_pos = np.empty(max_depth + 1, dtype=np.int64)
    st_cstart = np.empty(max_depth + 1, dtype=np.int64)
    st_kstart = np.empty(max_depth + 1, dtype=np.int64)
    st_cnt = np.empty(max_depth + 1, dtype=np.int64)
    scratch_ch = ba.alloc_empty('scratch_ch', max(65536, est_e // 4), np.uint32)
    scratch_keys = ba.alloc_empty('scratch_keys', max(4096, est_t), np.uint32)
    mag_buf = ba.alloc_empty('mag_buf', min(max_int_bytes, max(65536, n_bytes // 100)) + 16, np.uint8)
    id_tmp = np.empty(32, dtype=np.uint8)
    fixed_nodes = np.full(4, -1, dtype=np.int64)

    wt_cap = 256
    wt_root_tok = np.full(wt_cap, -1, dtype=np.int64)
    wt_count = np.zeros(wt_cap, dtype=np.int64)
    wt_ints = np.zeros(wt_cap, dtype=np.int64)
    wt_max_n = np.zeros(wt_cap, dtype=np.int64)
    wt_max_d = np.zeros(wt_cap, dtype=np.int64)

    def _grow_node_rows() -> None:
        nonlocal node_kind, node_payload, node_shape, node_length, node_charge, node_offset
        nonlocal wt_node_is_hex, wt_node_hex_bits
        ncap = node_kind.shape[0] * 2
        node_kind = ba.grow('node.kind', node_kind, ncap)
        node_payload = ba.grow('node.payload', node_payload, ncap)
        node_shape = ba.grow('node.shape', node_shape, ncap)
        node_length = ba.grow('node.length', node_length, ncap)
        node_charge = ba.grow('node.charge', node_charge, ncap)
        node_offset = ba.grow('node.offset', node_offset, ncap + 1)
        wt_node_is_hex = ba.grow('wt.node_hex', wt_node_is_hex, ncap)
        wt_node_hex_bits = ba.grow('wt.node_bits', wt_node_hex_bits, ncap)

    numba_cfg: Any = numba.config
    err_ctx = np.errstate(over='ignore') if bool(getattr(numba_cfg, 'DISABLE_JIT', False)) else nullcontext()
    with err_ctx:
        while True:
            rc, aux = _parse_and_pack_step(
                raw, cursor, counts,
                st_kind, st_start_pos, st_cstart, st_kstart, st_cnt,
                scratch_ch, scratch_keys, mag_buf, id_tmp, HEX_VAL,
                tok_fps, tok_idx, tok_mask, tok_shift, tok_limit, token_offsets, token_bytes, node_of_text,
                id_fps, id_idx, id_mask, id_shift, id_limit, id_bytes, node_of_ident,
                int_fps, int_idx, int_mask, int_shift, int_limit, int_offsets, int_signs, int_modes, int_exponents, int_bytes, node_of_int, node_of_hex,
                shp_fps, shp_idx, shp_mask, shp_shift, shp_limit, shape_offsets, shape_keys,
                pair_fps, pair_idx, pair_mask, pair_shift, pair_limit, q_num, q_den, node_of_rat,
                nod_fps, nod_idx, nod_mask, nod_shift, nod_limit, node_kind, node_payload, node_shape, node_length, node_charge, node_offset, edges,
                fixed_nodes,
                wt_root_tok, wt_count, wt_ints, wt_max_n, wt_max_d, wt_node_is_hex, wt_node_hex_bits,
                T.NULL, T.BOOL, T.INTEGER, T.TEXT, T.IDENT, T.HEX, T.ARRAY, T.OBJECT, T.RATIONAL,
                max_items, max_edges, max_depth, max_tok_bytes, max_int_bytes, chunk_bytes,
                max_row_work, obj_row_base, arr_row_base,
            )
            if rc == RC_DONE:
                break
            elif rc == RC_CHECK:
                check()
            elif rc == RC_FLOAT:
                n_start, n_end = int(cursor[0]), int(aux)
                try:
                    val = float(bytes(raw[n_start:n_end]))
                except ValueError as exc:
                    raise ContractError(f'invalid float literal at byte {n_start}') from exc
                if not math.isfinite(val):
                    raise ContractError('non-finite float literal')
                raw_f = struct.pack('<d', val)
                fp = T._U64.unpack(raw_f)[0]
                entry = float_index.get(fp)
                if entry is None:
                    if int(counts[5]) >= max_items:
                        raise ContractError('record count exceeds bound')
                    cnt = int(counts[5])
                    if cnt + 2 > node_offset.shape[0]:
                        _grow_node_rows()
                    fid = len(float_values)
                    val_size = sys.getsizeof(val)
                    next_len = fid + 1
                    grow_list = next_len > float_list_cap
                    if grow_list:
                        new_cap = next_len + (next_len >> 3) + (3 if next_len < 9 else 6)
                        next_list_bytes = T._LIST_OBJECT + new_cap * 8
                        ba.live.take(next_list_bytes + val_size)
                    else:
                        next_list_bytes = 0
                        ba.live.take(val_size)
                    float_values.append(val)
                    actual_list = sys.getsizeof(float_values)
                    if grow_list:
                        if actual_list > next_list_bytes:
                            ba.live.take(actual_list - next_list_bytes)
                            next_list_bytes = actual_list
                        delta = float_list_booked + next_list_bytes - actual_list
                        if delta > 0:
                            ba.live.give(delta)
                        float_list_booked = actual_list
                        float_list_cap = max(float_list_cap, (actual_list - T._LIST_OBJECT) // 8)
                    elif actual_list > float_list_booked:
                        ba.live.take(actual_list - float_list_booked)
                        float_list_booked = actual_list
                        float_list_cap = max(float_list_cap, (actual_list - T._LIST_OBJECT) // 8)
                    float_items_booked += val_size
                    ba.booked['float.values'] = float_list_booked + float_items_booked
                    nid = cnt
                    float_map.put(fp, (fid, nid), sys.getsizeof(fp) + 56 + 2 * T._INT_OBJECT)
                    node_kind[nid] = T.FLOAT
                    node_payload[nid] = fid
                    node_shape[nid] = 0
                    node_length[nid] = n_end - n_start
                    node_charge[nid] = 4096
                    node_offset[nid + 1] = counts[6]
                    wt_node_is_hex[nid] = 0
                    counts[5] = cnt + 1
                else:
                    _, nid = entry
                cs_used = int(cursor[3])
                if cursor[1] > 0:
                    if cs_used >= scratch_ch.shape[0]:
                        scratch_ch = ba.grow('scratch_ch', scratch_ch, scratch_ch.shape[0] * 2)
                    scratch_ch[cs_used] = nid
                    cursor[3] = cs_used + 1
                    st_cnt[cursor[1] - 1] += 1
                else:
                    fixed_nodes[3] = nid
                cursor[0] = n_end
                cursor[4] = 1
            elif rc == RC_BIGINT:
                n_start, n_end = int(cursor[0]), int(aux)
                raw_txt = bytes(raw[n_start:n_end])
                try:
                    val_i = int(raw_txt.decode('ascii'))
                    can = T.canonical(val_i)
                except ValueError as exc:
                    raise ContractError('integer cannot use the unchanged legacy JSON profile') from exc
                if can != raw_txt:
                    raise ContractError('non-canonical integer literal')
                absv = -val_i if val_i < 0 else val_i
                sign = 1 if val_i < 0 else 0
                mag_len = (absv.bit_length() + 7) // 8 if absv else 0
                if mag_len > max_int_bytes:
                    raise ContractError('integer exceeds bound')
                dyadic = mag_len > 8 and (absv & (absv - 1)) == 0
                if dyadic:
                    mode, exp, mag_bytes = 1, absv.bit_length() - 1, b''
                else:
                    mode, exp, mag_bytes = 0, 0, absv.to_bytes(mag_len, 'little')
                if len(mag_bytes) > mag_buf.shape[0]:
                    mag_buf = ba.grow('mag_buf', mag_buf, max(mag_buf.shape[0] * 2, len(mag_bytes) + 16))
                for k, byte_val in enumerate(mag_bytes):
                    mag_buf[k] = byte_val
                while True:
                    iid, _ = _intern_int(
                        sign, mode, exp, mag_buf, len(mag_bytes),
                        int_fps, int_idx, int_mask, int_shift, int_limit,
                        int_offsets, int_signs, int_modes, int_exponents, int_bytes,
                        counts, node_of_int, node_of_hex, max_items,
                    )
                    if iid >= 0:
                        break
                    if iid == -4:
                        raise ContractError('record count exceeds bound')
                    if iid == -1:
                        int_fps, int_idx, int_mask, int_shift, int_limit = ba.grow_table('int', int_fps, int_idx, int_idx.shape[0] * 2)
                    elif iid == -2:
                        icap = node_of_hex.shape[0] * 2
                        int_offsets = ba.grow('int.offset', int_offsets, icap + 1)
                        int_signs = ba.grow('int.sign', int_signs, icap)
                        int_modes = ba.grow('int.mode', int_modes, icap)
                        int_exponents = ba.grow('int.exponent', int_exponents, icap)
                        node_of_int = ba.grow('node_of_int', node_of_int, icap, NONE32)
                        node_of_hex = ba.grow('node_of_hex', node_of_hex, icap, NONE32)
                    else:
                        int_bytes = ba.grow('int.bytes', int_bytes, max(int_bytes.shape[0] * 2, int(int_offsets[counts[2]]) + len(mag_bytes) + 4096))
                nid = int(node_of_int[iid])
                if nid == int(NONE32):
                    while True:
                        nid = _new_scalar_node(
                            T.INTEGER, iid, len(raw_txt), max(4096, 4096 + 32 * len(raw_txt)),
                            node_kind, node_payload, node_shape, node_length, node_charge, node_offset,
                            counts, max_items,
                        )
                        if nid >= 0:
                            break
                        if nid == -4:
                            raise ContractError('record count exceeds bound')
                        _grow_node_rows()
                    node_of_int[iid] = np.uint32(nid)
                    wt_node_is_hex[nid] = 0
                cs_used = int(cursor[3])
                if cursor[1] > 0:
                    if cs_used >= scratch_ch.shape[0]:
                        scratch_ch = ba.grow('scratch_ch', scratch_ch, scratch_ch.shape[0] * 2)
                    scratch_ch[cs_used] = nid
                    cursor[3] = cs_used + 1
                    st_cnt[cursor[1] - 1] += 1
                else:
                    fixed_nodes[3] = nid
                cursor[0] = n_end
                cursor[4] = 1
            elif rc == RC_GROW_NOD_TBL:
                nod_fps, nod_idx, nod_mask, nod_shift, nod_limit = ba.grow_table('nod', nod_fps, nod_idx, nod_idx.shape[0] * 2)
            elif rc == RC_GROW_NOD_ROWS:
                _grow_node_rows()
            elif rc == RC_GROW_EDGES:
                edges = ba.grow('edge.child', edges, max(edges.shape[0] * 2, int(counts[6]) + aux + 1024))
            elif rc == RC_GROW_TOK_TBL:
                tok_fps, tok_idx, tok_mask, tok_shift, tok_limit = ba.grow_table('tok', tok_fps, tok_idx, tok_idx.shape[0] * 2)
            elif rc == RC_GROW_TOK_ROWS:
                tcap = node_of_text.shape[0] * 2
                token_offsets = ba.grow('token.offset', token_offsets, tcap + 1)
                node_of_text = ba.grow('node_of_text', node_of_text, tcap, NONE32)
            elif rc == RC_GROW_TOK_BYTES:
                token_bytes = ba.grow('token.bytes', token_bytes, max(token_bytes.shape[0] * 2, int(token_offsets[counts[0]]) + aux + 4096))
            elif rc == RC_GROW_INT_TBL:
                int_fps, int_idx, int_mask, int_shift, int_limit = ba.grow_table('int', int_fps, int_idx, int_idx.shape[0] * 2)
            elif rc == RC_GROW_INT_ROWS:
                icap = node_of_hex.shape[0] * 2
                int_offsets = ba.grow('int.offset', int_offsets, icap + 1)
                int_signs = ba.grow('int.sign', int_signs, icap)
                int_modes = ba.grow('int.mode', int_modes, icap)
                int_exponents = ba.grow('int.exponent', int_exponents, icap)
                node_of_int = ba.grow('node_of_int', node_of_int, icap, NONE32)
                node_of_hex = ba.grow('node_of_hex', node_of_hex, icap, NONE32)
            elif rc == RC_GROW_INT_BYTES:
                int_bytes = ba.grow('int.bytes', int_bytes, max(int_bytes.shape[0] * 2, int(int_offsets[counts[2]]) + aux + 4096))
            elif rc == RC_GROW_ID_TBL:
                id_fps, id_idx, id_mask, id_shift, id_limit = ba.grow_table('id', id_fps, id_idx, id_idx.shape[0] * 2)
            elif rc == RC_GROW_ID_ROWS:
                new_ic = node_of_ident.shape[0] * 2
                node_of_ident = ba.grow('node_of_ident', node_of_ident, new_ic, NONE32)
                id_bytes = ba.grow('id.bytes', id_bytes, new_ic * 32)
            elif rc == RC_GROW_SHP_TBL:
                shp_fps, shp_idx, shp_mask, shp_shift, shp_limit = ba.grow_table('shp', shp_fps, shp_idx, shp_idx.shape[0] * 2)
            elif rc == RC_GROW_SHP_ROWS:
                shape_offsets = ba.grow('shape.offset', shape_offsets, shape_offsets.shape[0] * 2)
            elif rc == RC_GROW_SHP_KEYS:
                shape_keys = ba.grow('shape.key', shape_keys, max(shape_keys.shape[0] * 2, int(shape_offsets[counts[3]]) + aux + 1024))
            elif rc == RC_GROW_PAIR_TBL:
                pair_fps, pair_idx, pair_mask, pair_shift, pair_limit = ba.grow_table('pair', pair_fps, pair_idx, pair_idx.shape[0] * 2)
            elif rc == RC_GROW_PAIR_ROWS:
                pcap = q_num.shape[0] * 2
                q_num = ba.grow('q.numerator', q_num, pcap)
                q_den = ba.grow('q.denominator', q_den, pcap)
                node_of_rat = ba.grow('node_of_rat', node_of_rat, pcap, NONE32)
            elif rc == RC_GROW_SCRATCH_KEYS:
                scratch_keys = ba.grow('scratch_keys', scratch_keys, scratch_keys.shape[0] * 2)
            elif rc == RC_GROW_SCRATCH_CH:
                scratch_ch = ba.grow('scratch_ch', scratch_ch, scratch_ch.shape[0] * 2)
            elif rc == RC_GROW_MAG_BUF:
                mag_buf = ba.grow('mag_buf', mag_buf, max(mag_buf.shape[0] * 2, aux + 16))
            elif rc == RC_GROW_WT:
                new_wt = max(wt_cap * 2, aux + 16)
                wt_root_tok = np.concatenate((wt_root_tok, np.full(new_wt - wt_cap, -1, dtype=np.int64)))
                wt_count = np.concatenate((wt_count, np.zeros(new_wt - wt_cap, dtype=np.int64)))
                wt_ints = np.concatenate((wt_ints, np.zeros(new_wt - wt_cap, dtype=np.int64)))
                wt_max_n = np.concatenate((wt_max_n, np.zeros(new_wt - wt_cap, dtype=np.int64)))
                wt_max_d = np.concatenate((wt_max_d, np.zeros(new_wt - wt_cap, dtype=np.int64)))
                wt_cap = new_wt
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

    if int(cursor[0]) != n_bytes:
        raise ContractError(f'trailing bytes at byte {int(cursor[0])}')

    n = int(counts[5])
    e = int(counts[6])
    tokens = int(counts[0])
    integers = int(counts[2])
    floats = len(float_values)
    ids = int(counts[1])
    shapes = int(counts[3])
    pairs = int(counts[4])
    tok_bytes_len = int(token_offsets[tokens])
    int_bytes_len = int(int_offsets[integers])
    shape_key_len = int(shape_offsets[shapes])
    root = int(fixed_nodes[3])

    if n > max_items or tokens > max_items or e > max_edges:
        raise ContractError('record count exceeds bound')

    widths = None
    if scan_widths:
        raw_widths: dict[str, dict[str, int]] = {}
        for rk in range(wt_cap):
            c = int(wt_count[rk])
            ints_c = int(wt_ints[rk])
            if c == 0 and ints_c == 0:
                continue
            if rk == 0:
                name = '$'
            else:
                tid = int(wt_root_tok[rk])
                if tid < 0:
                    continue
                ta, tb = int(token_offsets[tid]), int(token_offsets[tid + 1])
                name = json.loads(bytes(token_bytes[ta:tb]))
            mn = int(wt_max_n[rk])
            md = int(wt_max_d[rk])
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
        widths = WG._freeze_fields(raw_widths)

    float_map.clear()
    del nod_fps, nod_idx, tok_fps, tok_idx, int_fps, int_idx, id_fps, id_idx, shp_fps, shp_idx, pair_fps, pair_idx
    del node_of_text, node_of_ident, node_of_int, node_of_hex, node_of_rat
    del scratch_ch, scratch_keys, wt_node_is_hex, wt_node_hex_bits, mag_buf, float_index, float_map
    for drop_name in ('nod.fps', 'nod.idx', 'tok.fps', 'tok.idx', 'int.fps', 'int.idx',
                      'id.fps', 'id.idx', 'shp.fps', 'shp.idx', 'pair.fps', 'pair.idx',
                      'node_of_text', 'node_of_ident', 'node_of_int', 'node_of_hex', 'node_of_rat',
                      'scratch_ch', 'scratch_keys', 'wt.node_hex', 'wt.node_bits', 'mag_buf'):
        ba.drop(drop_name)

    refs_dt = np.dtype(T.narrow(max(n, integers, tokens, floats, ids, pairs, shapes)))
    edge_dt = np.dtype(T.narrow(n))
    shape_dt = np.dtype(T.narrow(shapes))
    key_dt = np.dtype(T.narrow(tokens))
    q_dt = np.dtype(T.narrow(n))

    peak_builder_bytes = work_budget.peak_reserved_bytes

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

    if digest_hex is None:
        digest_hex = sha256(raw_bytes).hexdigest()
    identity = LogicalIdentity(record_schema, digest_hex, n_bytes)
    placeholder = {nm: {'dtype': np.dtype(dtypes[nm]).str, 'shape': [col_counts[nm]], 'sha256': '0' * 64}
                   for nm in dtypes}
    bound = len(T.canonical({'schema': T.SCHEMA, 'profile': T.PROFILE, 'features': [], 'root': root,
                             'identity': identity.to_wire(), 'arrays': placeholder}))
    del placeholder

    bufs: dict[str, Any] = {
        'node.kind': node_kind, 'node.payload': node_payload, 'node.shape': node_shape,
        'node.length': node_length, 'node.charge': node_charge, 'node.offset': node_offset,
        'edge.child': edges, 'shape.offset': shape_offsets, 'shape.key': shape_keys,
        'token.offset': token_offsets, 'token.bytes': token_bytes,
        'int.offset': int_offsets, 'int.bytes': int_bytes, 'int.sign': int_signs,
        'int.mode': int_modes, 'int.exponent': int_exponents, 'float.values': float_values,
        'id.bytes': id_bytes, 'q.numerator': q_num, 'q.denominator': q_den,
    }
    del node_kind, node_payload, node_shape, node_length, node_charge, node_offset
    del edges, shape_offsets, shape_keys, token_offsets, token_bytes
    del int_offsets, int_signs, int_modes, int_exponents, int_bytes, float_values
    del id_bytes, q_num, q_den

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

    def build():
        arrays = {}

        def pack_col(src_arr, dt):
            raw_bytes_col = np.ascontiguousarray(src_arr, dtype=dt).tobytes()
            return np.frombuffer(raw_bytes_col, dtype=dt)

        for col_name, buf_key, limit, dt in col_specs:
            src_arr = bufs.pop(buf_key)
            src_view = src_arr if limit is None else src_arr[:limit]
            arrays[col_name] = pack_col(src_view, dt)
            del src_view
            if limit is None:
                src_arr.clear()
            del src_arr
            ba.drop(buf_key)

        meta_dict = {
            'schema': T.SCHEMA,
            'profile': T.PROFILE,
            'features': [],
            'root': root,
            'identity': identity.to_wire(),
            'arrays': {
                nm: {
                    'dtype': arr.dtype.str,
                    'shape': list(arr.shape),
                    'sha256': sha256(memoryview(arr).cast('B')).hexdigest(),
                }
                for nm, arr in arrays.items()
            },
        }
        return T.canonical(meta_dict), arrays

    try:
        rec = CompactRecord._from_columns(build, total, scope=scope, check=check, metadata_bound=bound)
    except MemoryLimitError as exc:
        raise MemoryLimitError(
            f'compact record columns ({total} bytes) do not fit the retained scope; publish large records '
            'as segments instead of an in-memory CompactRecord') from exc
    bufs.clear()
    ba.release_all()
    try:
        check()
    except BaseException:
        rec.close()
        raise
    return rec, widths, peak_builder_bytes, total


# ---------------------------------------------------------------------------
# Keyed Numba cache provenance, self-test, compilation locking & hook route
# ---------------------------------------------------------------------------

_PROVENANCE_SCHEMA = 'atlas.record-codec.numba-cache-provenance.v1'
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
        scope.close()
    assert budget.reserved_bytes == 0


def _load_cached_entrypoints() -> None:
    """Deserialise all 4 Python-called @njit entrypoints from disk cache with minimal operands."""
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


def uninstall() -> None:
    """Clear ``exchange_record_patch._compiled_pack_bytes`` and route state."""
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
    """Install ``exchange_record_patch._compiled_pack_bytes`` under ``CACHE_LOCK``.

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
