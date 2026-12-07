"""Stream canonical JSON from immutable in-memory Atlas columns in bounded chunks."""

from pathlib import Path

import numpy as np
from numba import njit

from atlas_tectonics._private import numba_cache
from atlas_tectonics._private.codecs import record_tables as T
from atlas_tectonics._private.codecs import record_views as V
from atlas_tectonics.integration.resources import MemoryLimitError

HEX_LUT = np.frombuffer(b"0123456789abcdef", dtype=np.uint8)
DYADIC_LUT = np.frombuffer(b"1248", dtype=np.uint8)
NODE_CHECK_INTERVAL = 4096

RC_DONE = 0
RC_FLUSH = 1
RC_BIGINT = 2
RC_FLOAT = 3
RC_YIELD_CHECK = 4


@njit(inline="always")
def _index(column, row):
    """Decode a little-endian 1-, 2- or 4-byte index from the original storage."""
    value = np.int64(column[row, 0])
    if column.shape[1] >= 2:
        value |= np.int64(column[row, 1]) << 8
    if column.shape[1] == 4:
        value |= np.int64(column[row, 2]) << 16
        value |= np.int64(column[row, 3]) << 24
    return value


@njit(cache=False)
def _emit_chunk(
    root_node,
    out,
    cursor,  # int64[8]: [phase, cur_node, cur_a, cur_b, cur_aux, depth, sp, init_done]
    st_kind,
    st_payload,
    st_size,
    st_edge,
    st_key,
    st_pos,
    kinds,
    payloads,
    shapes,
    node_offsets,
    edges,
    shape_offsets,
    shape_keys,
    token_offsets,
    token_bytes,
    int_offsets,
    int_signs,
    int_modes,
    int_exponents,
    int_bytes,
    id_bytes,
    numerators,
    denominators,
    hex_lut,
    dyadic_lut,
    k_null,
    k_bool,
    k_int,
    k_float,
    k_text,
    k_ident,
    k_hex,
    k_array,
    k_object,
    k_rat,
    node_check_interval,
):
    limit = np.int64(out.shape[0])
    pos = np.int64(0)
    phase = np.int64(cursor[0])
    cur_node = np.int64(cursor[1])
    cur_a = np.int64(cursor[2])
    cur_b = np.int64(cursor[3])
    cur_aux = np.int64(cursor[4])
    sp = np.int64(cursor[6])
    if cursor[7] == 0:
        cur_node = np.int64(root_node)
        cursor[7] = 1
    nodes_left = np.int64(node_check_interval)

    while True:
        if phase == 1:
            rem = cur_b - cur_a
            avail = limit - pos
            if rem > avail:
                if avail > 0:
                    out[pos:limit] = token_bytes[cur_a : cur_a + avail]
                    cur_a += avail
                    pos = limit
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    phase,
                    cur_node,
                    cur_a,
                    cur_b,
                    cur_aux,
                    sp,
                )
                return pos, RC_FLUSH, 0
            if rem > 0:
                out[pos : pos + rem] = token_bytes[cur_a:cur_b]
                pos += rem
            phase = cur_aux
            if phase == 6:
                if pos + 1 > limit:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                        6,
                        cur_node,
                        0,
                        0,
                        0,
                        sp,
                    )
                    return pos, RC_FLUSH, 0
                out[pos] = 58
                pos += 1
                phase = 0
            else:
                continue

        if phase == 6:
            if pos + 1 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    phase,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 58
            pos += 1
            phase = 0

        if phase == 2:
            while cur_b > cur_a:
                if cur_aux == 1:
                    if pos + 2 > limit:
                        (
                            cursor[0],
                            cursor[1],
                            cursor[2],
                            cursor[3],
                            cursor[4],
                            cursor[6],
                        ) = 2, cur_node, cur_a, cur_b, 1, sp
                        return pos, RC_FLUSH, 0
                    cur_b -= 1
                    bval = int_bytes[cur_b]
                    hi = bval >> 4
                    lo = bval & 0xF
                    if hi != 0:
                        out[pos] = hex_lut[hi]
                        pos += 1
                    out[pos] = hex_lut[lo]
                    pos += 1
                    cur_aux = 0
                else:
                    bytes_rem = cur_b - cur_a
                    slots = (limit - pos) >> 1
                    if slots == 0:
                        (
                            cursor[0],
                            cursor[1],
                            cursor[2],
                            cursor[3],
                            cursor[4],
                            cursor[6],
                        ) = 2, cur_node, cur_a, cur_b, 0, sp
                        return pos, RC_FLUSH, 0
                    take = min(bytes_rem, slots)
                    for _ in range(take):
                        cur_b -= 1
                        bval = int_bytes[cur_b]
                        out[pos] = hex_lut[bval >> 4]
                        out[pos + 1] = hex_lut[bval & 0xF]
                        pos += 2
            if pos + 1 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    4,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 34
            pos += 1
            phase = 5
            continue

        if phase == 3:
            avail = limit - pos
            if cur_a > avail:
                for k in range(avail):
                    out[pos + k] = 48
                cur_a -= avail
                pos = limit
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    3,
                    cur_node,
                    cur_a,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            for k in range(cur_a):
                out[pos + k] = 48
            pos += cur_a
            if pos + 1 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    4,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 34
            pos += 1
            phase = 5
            continue

        if phase == 4:
            if pos + 1 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    4,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 34
            pos += 1
            phase = 5
            continue

        if phase == 5:
            while sp > 0:
                top = sp - 1
                nxt = st_pos[top] + 1
                st_pos[top] = nxt
                if nxt < st_size[top]:
                    if pos + 1 > limit:
                        st_pos[top] = nxt - 1
                        (
                            cursor[0],
                            cursor[1],
                            cursor[2],
                            cursor[3],
                            cursor[4],
                            cursor[6],
                        ) = 5, cur_node, 0, 0, 0, sp
                        return pos, RC_FLUSH, 0
                    out[pos] = 44
                    pos += 1
                    phase = 7
                    break
                if pos + 1 > limit:
                    st_pos[top] = nxt - 1
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                        5,
                        cur_node,
                        0,
                        0,
                        0,
                        sp,
                    )
                    return pos, RC_FLUSH, 0
                out[pos] = 125 if st_kind[top] == k_object else 93
                pos += 1
                sp = top
            else:
                cursor[0], cursor[6], cursor[7] = 5, 0, 1
                return pos, RC_DONE, 0
            if phase != 7:
                continue

        if phase == 7:
            top = sp - 1
            fk = st_kind[top]
            i = st_pos[top]
            if fk == k_object:
                key_tok = np.int64(_index(shape_keys, st_key[top] + i))
                ka = np.int64(token_offsets[key_tok])
                kb = np.int64(token_offsets[key_tok + 1])
                klen = kb - ka
                if pos + klen + 1 <= limit:
                    out[pos : pos + klen] = token_bytes[ka:kb]
                    pos += klen
                    out[pos] = 58
                    pos += 1
                    cur_node = np.int64(_index(edges, st_edge[top] + i))
                    phase = 0
                else:
                    cur_node = np.int64(_index(edges, st_edge[top] + i))
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                        1,
                        cur_node,
                        ka,
                        kb,
                        6,
                        sp,
                    )
                    phase = 1
                    cur_a, cur_b, cur_aux = ka, kb, 6
                    continue
            elif fk == k_rat:
                pl = st_payload[top]
                cur_node = np.int64(_index(numerators, pl) if i == 0 else _index(denominators, pl))
                phase = 0
            else:
                cur_node = np.int64(_index(edges, st_edge[top] + i))
                phase = 0

        # Phase 0: bounded cooperative node check before emitting cur_node
        nodes_left -= 1
        if nodes_left < 0:
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                0,
                cur_node,
                0,
                0,
                0,
                sp,
            )
            return pos, RC_YIELD_CHECK, 0

        kind = np.int64(kinds[cur_node])
        payload = np.int64(_index(payloads, cur_node))

        if kind == k_object or kind == k_array or kind == k_rat:
            if kind == k_rat:
                c0 = np.int64(_index(numerators, payload))
                c1 = np.int64(_index(denominators, payload))
                if kinds[c0] == k_hex and kinds[c1] == k_hex:
                    p0 = np.int64(_index(payloads, c0))
                    p1 = np.int64(_index(payloads, c1))
                    if int_modes[p0] == 0 and int_modes[p1] == 0:
                        a0 = np.int64(int_offsets[p0])
                        b0 = np.int64(int_offsets[p0 + 1])
                        a1 = np.int64(int_offsets[p1])
                        b1 = np.int64(int_offsets[p1 + 1])
                        n0, n1 = b0 - a0, b1 - a1
                        if (
                            nodes_left >= 2
                            and n0 <= 64
                            and n1 <= 64
                            and pos + 16 + 2 * (n0 + n1) <= limit
                        ):
                            nodes_left -= 2
                            out[pos] = 91
                            pos += 1
                            out[pos] = 34
                            pos += 1
                            if int_signs[p0]:
                                out[pos] = 45
                                pos += 1
                            out[pos] = 48
                            out[pos + 1] = 120
                            pos += 2
                            if a0 == b0:
                                out[pos] = 48
                                pos += 1
                            else:
                                kb = b0 - 1
                                bval = int_bytes[kb]
                                hi = bval >> 4
                                if hi != 0:
                                    out[pos] = hex_lut[hi]
                                    pos += 1
                                out[pos] = hex_lut[bval & 0xF]
                                pos += 1
                                while kb > a0:
                                    kb -= 1
                                    bval = int_bytes[kb]
                                    out[pos] = hex_lut[bval >> 4]
                                    out[pos + 1] = hex_lut[bval & 0xF]
                                    pos += 2
                            out[pos] = 34
                            out[pos + 1] = 44
                            out[pos + 2] = 34
                            pos += 3
                            if int_signs[p1]:
                                out[pos] = 45
                                pos += 1
                            out[pos] = 48
                            out[pos + 1] = 120
                            pos += 2
                            if a1 == b1:
                                out[pos] = 48
                                pos += 1
                            else:
                                kb = b1 - 1
                                bval = int_bytes[kb]
                                hi = bval >> 4
                                if hi != 0:
                                    out[pos] = hex_lut[hi]
                                    pos += 1
                                out[pos] = hex_lut[bval & 0xF]
                                pos += 1
                                while kb > a1:
                                    kb -= 1
                                    bval = int_bytes[kb]
                                    out[pos] = hex_lut[bval >> 4]
                                    out[pos + 1] = hex_lut[bval & 0xF]
                                    pos += 2
                            out[pos] = 34
                            out[pos + 1] = 93
                            pos += 2
                            phase = 5
                            continue
            if kind == k_rat:
                size = np.int64(2)
                ea = np.int64(0)
            else:
                ea = np.int64(node_offsets[cur_node])
                size = np.int64(node_offsets[cur_node + 1]) - ea
            if size == 0:
                if pos + 2 > limit:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                        0,
                        cur_node,
                        0,
                        0,
                        0,
                        sp,
                    )
                    return pos, RC_FLUSH, 0
                if kind == k_object:
                    out[pos] = 123
                    out[pos + 1] = 125
                else:
                    out[pos] = 91
                    out[pos + 1] = 93
                pos += 2
                phase = 5
                continue
            if pos + 1 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    0,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 123 if kind == k_object else 91
            pos += 1
            st_kind[sp] = kind
            st_payload[sp] = payload
            st_size[sp] = size
            st_edge[sp] = ea
            st_key[sp] = (
                np.int64(shape_offsets[_index(shapes, cur_node)])
                if kind == k_object
                else np.int64(0)
            )
            st_pos[sp] = 0
            sp += 1
            phase = 7
            continue

        if kind == k_text:
            ta = np.int64(token_offsets[payload])
            tb = np.int64(token_offsets[payload + 1])
            tlen = tb - ta
            if pos + tlen <= limit:
                out[pos : pos + tlen] = token_bytes[ta:tb]
                pos += tlen
                phase = 5
                continue
            cur_a, cur_b, cur_aux, phase = ta, tb, 5, 1
            continue

        if kind == k_hex:
            sign = int_signs[payload]
            mode = int_modes[payload]
            if pos + 5 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    0,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 34
            pos += 1
            if sign:
                out[pos] = 45
                pos += 1
            out[pos] = 48
            out[pos + 1] = 120
            pos += 2
            if mode:
                exp = np.int64(int_exponents[payload])
                out[pos] = dyadic_lut[exp & 3]
                pos += 1
                cur_a, phase = exp >> 2, 3
                continue
            ia = np.int64(int_offsets[payload])
            ib = np.int64(int_offsets[payload + 1])
            if ia == ib:
                out[pos] = 48
                out[pos + 1] = 34
                pos += 2
                phase = 5
                continue
            cur_a, cur_b, cur_aux, phase = ia, ib, 1, 2
            continue

        if kind == k_ident:
            if pos + 66 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    0,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 34
            pos += 1
            base = 32 * payload
            for j in range(32):
                bval = id_bytes[base + j]
                out[pos] = hex_lut[bval >> 4]
                out[pos + 1] = hex_lut[bval & 0xF]
                pos += 2
            out[pos] = 34
            pos += 1
            phase = 5
            continue

        if kind == k_null:
            if pos + 4 > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    0,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            out[pos] = 110
            out[pos + 1] = 117
            out[pos + 2] = 108
            out[pos + 3] = 108
            pos += 4
            phase = 5
            continue

        if kind == k_bool:
            need = 4 if payload else 5
            if pos + need > limit:
                cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                    0,
                    cur_node,
                    0,
                    0,
                    0,
                    sp,
                )
                return pos, RC_FLUSH, 0
            if payload:
                out[pos] = 116
                out[pos + 1] = 114
                out[pos + 2] = 117
                out[pos + 3] = 101
                pos += 4
            else:
                out[pos] = 102
                out[pos + 1] = 97
                out[pos + 2] = 108
                out[pos + 3] = 115
                out[pos + 4] = 101
                pos += 5
            phase = 5
            continue

        if kind == k_int:
            ia = np.int64(int_offsets[payload])
            ib = np.int64(int_offsets[payload + 1])
            if int_modes[payload] == 0 and ib - ia <= 7:
                if pos + 24 > limit:
                    cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                        0,
                        cur_node,
                        0,
                        0,
                        0,
                        sp,
                    )
                    return pos, RC_FLUSH, 0
                val = np.int64(0)
                for k in range(ia, ib):
                    val |= np.int64(int_bytes[k]) << (8 * (k - ia))
                if val == 0:
                    out[pos] = 48
                    pos += 1
                else:
                    if int_signs[payload]:
                        out[pos] = 45
                        pos += 1
                    dstart = pos
                    while val > 0:
                        out[pos] = 48 + (val % 10)
                        val //= 10
                        pos += 1
                    lo, hi = dstart, pos - 1
                    while lo < hi:
                        tmp = out[lo]
                        out[lo] = out[hi]
                        out[hi] = tmp
                        lo += 1
                        hi -= 1
                phase = 5
                continue
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                5,
                cur_node,
                0,
                0,
                0,
                sp,
            )
            return pos, RC_BIGINT, cur_node

        if kind == k_float:
            cursor[0], cursor[1], cursor[2], cursor[3], cursor[4], cursor[6] = (
                5,
                cur_node,
                0,
                0,
                0,
                sp,
            )
            return pos, RC_FLOAT, payload

        return pos, -1, cur_node


_INDEX_COLUMNS = ("node.payload", "node.shape", "edge.child", "shape.key", "q.numerator", "q.denominator")


def _index_bytes(arr):
    return _ro(arr.view(np.uint8).reshape(arr.size, arr.itemsize))


def _ro(arr):
    if arr.flags.writeable:
        v = arr.view()
        v.flags.writeable = False
        return v
    return arr


def emit_memory_record_to_sink(view, node_index, out, limit, write, check):
    """Pre-first-byte admission, then stream via compiled emitter.

    Returns True if compiled emitter handled the stream (zero fallback allowed once first byte
    is emitted), or False ONLY before any byte leaves so caller can fall back to Python _renderer.
    """
    if not isinstance(view._columns, V._Memory) or limit < 256:
        return False

    limit = min(limit, T.CHUNK)
    arrays = view._columns.arrays
    # Composite seals feed individual graph fields. Rendering a small child must
    # not allocate a full output chunk per field.
    if node_index != view._root and int(arrays["node.length"][node_index]) < limit:
        return False
    if any(arrays[name].itemsize > 4 or not arrays[name].flags.c_contiguous for name in _INDEX_COLUMNS):
        return False
    # Admission must finish before the sink sees the pending prefix.
    scratches = []
    try:
        scratches.append(T.Scratch(view.scope.run_budget, limit + 16384))
        kinds = _ro(arrays["node.kind"])
        payloads = _index_bytes(arrays["node.payload"])
        shapes = _index_bytes(arrays["node.shape"])
        node_offsets = _ro(arrays["node.offset"])
        edges = _index_bytes(arrays["edge.child"])
        shape_offsets = _ro(arrays["shape.offset"])
        shape_keys = _index_bytes(arrays["shape.key"])
        token_offsets = _ro(arrays["token.offset"])
        token_bytes = _ro(arrays["token.bytes"])
        int_offsets = _ro(arrays["int.offset"])
        int_signs = _ro(arrays["int.sign"])
        int_modes = _ro(arrays["int.mode"])
        int_exponents = _ro(arrays["int.exponent"])
        int_bytes = _ro(arrays["int.bytes"])
        id_bytes = _ro(arrays["id.bytes"])
        numerators = _index_bytes(arrays["q.numerator"])
        denominators = _index_bytes(arrays["q.denominator"])
        float_values = arrays["float.value"]

        depth_slots = T.MAX_DEPTH + 1
        buf = np.empty(limit, dtype=np.uint8)
        buf_mv = memoryview(buf)
        cursor = np.zeros(8, dtype=np.int64)
        st_kind = np.empty(depth_slots, dtype=np.int64)
        st_payload = np.empty(depth_slots, dtype=np.int64)
        st_size = np.empty(depth_slots, dtype=np.int64)
        st_edge = np.empty(depth_slots, dtype=np.int64)
        st_key = np.empty(depth_slots, dtype=np.int64)
        st_pos = np.empty(depth_slots, dtype=np.int64)
    except MemoryLimitError:
        del scratches
        return False

    if out:
        view._check()
        check()
        write(out)
        out.clear()

    while True:
        pos, rc, extra = _emit_chunk(
            node_index,
            buf,
            cursor,
            st_kind,
            st_payload,
            st_size,
            st_edge,
            st_key,
            st_pos,
            kinds,
            payloads,
            shapes,
            node_offsets,
            edges,
            shape_offsets,
            shape_keys,
            token_offsets,
            token_bytes,
            int_offsets,
            int_signs,
            int_modes,
            int_exponents,
            int_bytes,
            id_bytes,
            numerators,
            denominators,
            HEX_LUT,
            DYADIC_LUT,
            T.NULL,
            T.BOOL,
            T.INTEGER,
            T.FLOAT,
            T.TEXT,
            T.IDENT,
            T.HEX,
            T.ARRAY,
            T.OBJECT,
            T.RATIONAL,
            NODE_CHECK_INTERVAL,
        )
        view._check()
        check()
        if pos > 0:
            write(buf_mv[:pos])
        if rc == RC_DONE:
            break
        elif rc in (RC_FLUSH, RC_YIELD_CHECK):
            continue
        elif rc == RC_BIGINT:
            val = view._int(int(arrays["node.payload"][extra]))
            raw = T.canonical(val)
            if len(raw) <= limit:
                write(raw)
            else:
                mv = memoryview(raw)
                for at in range(0, len(raw), limit):
                    view._check()
                    check()
                    write(mv[at : at + limit])
        elif rc == RC_FLOAT:
            raw = T.canonical(float(float_values[extra]))
            write(raw)
        else:
            raise RuntimeError(f"unexpected record emitter result {rc}")
    del scratches
    return True


def warm_signature():
    """Exercise the production signature, including readonly byte views of packed indices, before locking dispatch."""
    from atlas_tectonics._private.codecs.content_cache import create_retained_scope
    from atlas_tectonics.integration.resources import WorkBudget

    scope = create_retained_scope(
        WorkBudget(8 << 20), process_epoch="record-emitter-warm"
    )
    value = {"a": [1, 0.5, ["0x1", "0x2"]]}
    try:
        record = T.RecordCodec().pack_record(
            value, record_schema="record-emitter-warm", scope=scope, check=lambda: None
        )
        try:
            raw = bytearray()
            emit_memory_record_to_sink(
                record, record._root, bytearray(), T.CHUNK, raw.extend, lambda: None
            )
            if raw != T.canonical(value):
                raise RuntimeError(
                    "record emitter warmup produced different canonical bytes"
                )
        finally:
            record.close()
    finally:
        scope.close()


_CACHE_SCHEMA = "atlas.record-emitter.v1"
_SOURCE_PATHS = (Path(__file__),)


def prewarm_cache(cache_root, *, lock=False, source_identity=None):
    return numba_cache.prewarm_cache(
        cache_root,
        schema=_CACHE_SCHEMA,
        source_paths=_SOURCE_PATHS,
        module_prefix="compiled_record_emitter",
        dispatchers=(_emit_chunk,),
        entrypoints=(_emit_chunk,),
        self_test=warm_signature,
        label="record emitter",
        staging_prefix="record-emitter",
        lock=lock,
        source_identity=source_identity,
    )


def install(cache_dir, *, cache_root=None, source_identity=None):
    if cache_dir is None:
        if cache_root is None:
            cache_root = numba_cache.default_cache_root("record-emitter-cache")
        cache_dir, _ = numba_cache.ensure_warm_cache(
            cache_root,
            schema=_CACHE_SCHEMA,
            source_paths=_SOURCE_PATHS,
            prewarm_module=__name__,
            label="record emitter",
            source_identity=source_identity,
        )
    info = numba_cache.install_cached_route(
        cache_dir=cache_dir,
        env_cache_var="ATLAS_RECORD_EMITTER_CACHE",
        env_key_var="ATLAS_RECORD_EMITTER_CACHE_KEY",
        dispatchers=(_emit_chunk,),
        entrypoints=(_emit_chunk,),
        load_entrypoints=warm_signature,
        label="record emitter",
        route_name="compiled:numba-record-emitter",
        require_cache_dir=True,
        apply_hook=lambda: setattr(
            V, "_compiled_memory_emitter", emit_memory_record_to_sink
        ),
        clear_hook=lambda: setattr(V, "_compiled_memory_emitter", None),
    )
    return {"route": info["route"], "generation": info["generation"]}
