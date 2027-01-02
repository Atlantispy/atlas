"""Step 8 native storage admission and bounded live publication boundary.

Applied to reviewed sources at composition time. No frozen source is edited,
no scientific issuer is replaced, and cold readers retain full validation.
"""
import json
from contextlib import ExitStack, contextmanager, nullcontext
from importlib.resources import files
import os
from pathlib import Path
import stat
import sys
import threading

# WP16, capture-digest generation 2026-10-16: the pre-advance bounds operand is
# written as an atlas.diagnostic-capture.v1 file (exact bytes, zstd level 3) instead
# of gzip level 1. raw_bytes/raw_sha256 remain the codec-independent logical
# identity; container_sha256 only authenticates one file against its own receipt
# and is never compared across runs. The mesh and closed-graph captures had no reader.
CAPTURE_FORMAT = 'atlas.diagnostic-capture.v1'
CAPTURE_KINDS = {'bounds': 'bounds'}
CAPTURE_CHUNK = 65536
CAPTURE_LIBRARY_SHA256 = 'a40c24ad328da37a42c7f69e434c576254f11fde4097cd5de7416f8f78444f28'


def native_library(name):
    """Resolve the selected package's on-disk native component."""
    return Path(files('atlas_tectonics._private')) / 'native' / name


def load_native_library(path, digest, label, refusal, *, optional=False):
    """Bind a plain installed component. Only absence permits optional fallback."""
    import ctypes
    import hashlib
    from atlas_shared.exact.exact_arithmetic import _mapped_file

    for part in (*reversed(path.parents), path):
        try:
            info = part.lstat()
        except FileNotFoundError:
            if optional:
                return None
            raise
        # Reuse lstat for junctions on every ancestor. Other reparse tags can represent ordinary cloud files.
        if stat.S_ISLNK(info.st_mode) or (os.name == 'nt' and info.st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT):
            raise refusal(f'{label} path contains a link or junction')
    if not stat.S_ISREG(info.st_mode):
        raise refusal(f'{label} is not a regular file')
    with path.open('rb') as stream:
        if hashlib.file_digest(stream, 'sha256').hexdigest() != digest:
            raise refusal(f'{label} SHA-256 mismatch')
    mapped = _mapped_file(path.name, refusal)
    if mapped and not os.path.samefile(mapped, path):
        raise refusal(f'different {label} already mapped')
    dll = ctypes.CDLL(str(path), winmode=0x00000800)
    mapped = _mapped_file(path.name, refusal)
    if mapped is not None and (not mapped or not os.path.samefile(mapped, path)):
        raise refusal(f'{label} mapping mismatch')
    return dll


# Explicit capture ceilings: capture_store's 4 GiB default would stop a run at its
# pre-advance step once the streamed mesh outgrows it (the gzip route had no ceiling).
# 16 GiB is the run's existing logical ceiling; capture streams 64 KiB at a time.
CAPTURE_MAX_BYTES = 16 << 30
class _CaptureBackendState:
    from typing import TYPE_CHECKING

    if TYPE_CHECKING:
        from atlas_tectonics._private.codecs.storage_zstd_backend import ZstdBackend

    __slots__ = ('backend',)
    backend: 'ZstdBackend | None'

    def __init__(self):
        self.backend = None


_CAPTURE_BACKEND = _CaptureBackendState()


def capture_backend():
    """One pinned ZstdBackend per process."""
    global _CAPTURE_BACKEND
    if _CAPTURE_BACKEND.backend is None:
        from atlas_tectonics._private.codecs.storage_zstd_backend import ZstdBackend
        _CAPTURE_BACKEND.backend = ZstdBackend(
            native_library('wp10_zstd.dll'), expected_sha256=CAPTURE_LIBRARY_SHA256)
    return _CAPTURE_BACKEND.backend


def require_capture_route(store):
    """Refuse at run start, not after the advance, when a compact run cannot write its captures.

    Every entry point that reaches inspect_compact_preadvance calls this before any
    physical work: fresh_interval_driver's advance_first_interval and
    advance_successor_interval, and prepared_interval_driver's advance_prepared_interval.
    The two capture modules are imported, not only found, so inside the selected
    runtime its Loader runs their pin check now; capture_backend() then loads the pinned
    library and checks its sha256. This module itself imports without the capture route,
    so compositions without it still import. Returns the library's sha256 for a compact
    store, else None.

    The store's own class decides which: a store whose class is not named
    CompactRestartStore is another route's store, returns None and imports nothing (a
    legacy run may have no compact store module at all). A store whose class is so named
    is a compact store.
    """
    if type(store).__qualname__ != 'CompactRestartStore':
        return None
    # Import statements, not module-name strings: a fold's import rewriting covers them, and a missed rewrite
    # fails its bare-import gate instead of checking another copy of the module.
    try:
        from atlas_tectonics._private.codecs import capture_store  # noqa: F401
        from atlas_tectonics._private.codecs import storage_zstd_backend  # noqa: F401
    except ImportError as error:
        raise ImportError('WP16 pre-advance capture route incomplete: '+str(error)) from error
    return capture_backend().library_sha256


def _capture_parts(blocks, check):
    """bytes parts of at most 64 KiB, as write_capture requires.

    Producers must supply one-dimensional buffers of single-byte items. Slicing counts items,
    so wider buffers could exceed the 64 KiB byte limit.
    A larger block is sliced through a view, so one 64 KiB slice is copied at a time. The view and
    the block are released before the next block is produced, so one item and one slice copy are
    held here at most.
    """
    for block in blocks:
        check()
        if type(block) is bytes and len(block) <= CAPTURE_CHUNK:
            yield block
        else:
            with memoryview(block) as view:
                for start in range(0, len(view), CAPTURE_CHUNK):
                    yield bytes(view[start:start+CAPTURE_CHUNK])
        del block


def capture_operand(artifacts, name, blocks, *, budget, check):
    """Publish one operand capture exclusively and atomically; returns its receipt row."""
    from atlas_tectonics._private.codecs.capture_store import write_capture
    path = Path(artifacts)/('preadvance-'+name+'.capture')
    result = write_capture(path, _capture_parts(blocks, check), kind=CAPTURE_KINDS[name],
                           representation='exact-bytes', budget=budget, codec='zstd', level=3,
                           backend=capture_backend(), check=check,
                           max_logical_bytes=CAPTURE_MAX_BYTES, max_stored_bytes=CAPTURE_MAX_BYTES)
    return dict(path=path.name, raw_bytes=result['raw_bytes'], stored_bytes=result['stored_bytes'],
                raw_sha256=result['raw_sha256'], container_sha256=result['container_sha256'],
                format=CAPTURE_FORMAT)


def capture_operands(artifacts, *, budget, check, **operands):
    """Capture counterpart of the coverage helper's save_operands, same order and checks."""
    result = {}
    for name, blob in operands.items():
        result[name] = capture_operand(artifacts, name, (blob,), budget=budget, check=check)
    return result


@contextmanager
def coverage_projection(mesh, *, budget, check):
    """Only the counts, required faces and endpoint header consumed by the unchanged coverage gate."""
    from atlas_tectonics._private.integration.geometry.exterior_mesh_patch import _view
    from atlas_tectonics._private.integration.native_transfer import _Allocation
    view = _view(mesh)
    required = view._arrays['required.face']
    owner = _Allocation(budget, 65536, category='compact-coverage-projection')      # the header copy
    header = view.header()
    names = ('funding_id', 'support_id', 'grid_id', 'trajectory_id', 'time_s',
             'booked_cell_rule')
    projected = {name: header.value[name] for name in names}
    # Counted only, like the cells and faces; an index outside the faces is refused as its lookup was.
    if max(map(int, required), default=-1) >= view.face_count:
        raise IndexError('required thermal boundary face is not a face of this mesh')
    projected['required_thermal_boundary_faces'] = range(len(required))
    # The gate uses the cells and faces only for how many there are, and every row of an issued
    # compact mesh has its identifier column, so no row or identifier is issued.
    projected['cells'], projected['faces'] = range(view.cell_count), range(view.face_count)
    for index in range(view.cell_count):
        check()
        if not int(view._arrays['c.mask'][index]) & 1:       # refused as when its row was read for it
            raise KeyError('logical_cell_id')
    yield projected
    del projected, header, owner


_MAX_SCAN_DEPTH = 1024
_CHECK_CHUNK = 1 << 20
_JIT_MIN_BYTES = 1_048_576
_SCAN_LOCK = threading.Lock()
_COMPILED_SCANNER: list[object] = [None]

# Byte class LUT inside JSON strings: 0=plain ASCII (0x20..0x7F except " and \), 1=", 2=\, 3=ctrl, 4=UTF-8 (>=0x80).
_STR_LUT_BYTES = bytes(
    3 if b < 0x20 else (1 if b == 34 else (2 if b == 92 else (0 if b < 0x80 else 4)))
    for b in range(256)
)


def _scan_json_object(
    data,
    limit,
    at_eof,
    state,
    st_kind,
    st_state,
    out_spans,
    found_flags,
    req_buf,
    req_offs,
    req_lens,
    str_lut,
):
    """Early-exit RFC 8259 JSON object scanner; identical logic runs under @njit and pure Python."""
    phase = state[0]
    pos = state[1]
    sp = state[2]
    top_ks = state[3]
    top_ke = state[4]
    top_vs = state[5]
    top_k_esc = state[6]
    str_top_k = state[7]
    str_top_v = state[8]
    str_esc = state[9]
    str_has_esc = state[10]
    utf8_rem = state[11]
    utf8_lo = state[12]
    utf8_hi = state[13]
    num_st = state[14]
    num_top_v = state[15]
    lit_kind = state[16]
    lit_idx = state[17]
    lit_top_v = state[18]
    cur_match = state[19]
    has_pend = state[20]
    pend_ve = state[21]
    remaining = state[22]
    k_count = state[23]
    max_stack = len(st_kind)
    rc = 1

    while True:
        if pos >= limit:
            break

        if phase == 1:
            b = data[pos]
            while b == 32 or b == 9 or b == 10 or b == 13:
                pos += 1
                if pos >= limit:
                    break
                b = data[pos]
            if pos >= limit:
                break
            top_st = st_state[sp - 1]
            if top_st <= 1:
                if b == 34:
                    if sp == 1:
                        top_ks = pos
                        str_top_k = 1
                    else:
                        str_top_k = 0
                    str_top_v = 0
                    str_esc = 0
                    str_has_esc = 0
                    utf8_rem = 0
                    st_state[sp - 1] = 2
                    pos += 1
                    if not str_top_k:
                        while pos < limit and str_lut[data[pos]] == 0:
                            pos += 1
                        if pos < limit and data[pos] == 34:
                            pos += 1
                            continue
                    phase = 2
                    continue
                if b == 125 and top_st == 0:
                    sp -= 1
                    pos += 1
                    if sp == 0:
                        phase = 6
                        rc = 0
                        break
                    if sp == 1:
                        has_pend = 1
                        pend_ve = pos
                    continue
                rc = -1
                break
            if top_st == 2:
                if b == 58:
                    st_state[sp - 1] = 3
                    pos += 1
                    continue
                rc = -1
                break
            if top_st == 4:
                if b == 44 or b == 125:
                    if has_pend:
                        has_pend = 0
                        if cur_match >= 0:
                            base = cur_match * 2
                            out_spans[base] = top_vs
                            out_spans[base + 1] = pend_ve
                            if found_flags[cur_match] == 0:
                                found_flags[cur_match] = 1
                                remaining -= 1
                            cur_match = -1
                            if remaining == 0:
                                phase = 6
                                rc = 0
                                break
                if b == 44:
                    st_state[sp - 1] = 1
                    pos += 1
                    continue
                if b == 125:
                    sp -= 1
                    pos += 1
                    if sp == 0:
                        phase = 6
                        rc = 0
                        break
                    if sp == 1:
                        has_pend = 1
                        pend_ve = pos
                    continue
                rc = -1
                break
            if top_st == 7:
                if b == 44:
                    st_state[sp - 1] = 6
                    pos += 1
                    continue
                if b == 93:
                    sp -= 1
                    pos += 1
                    if sp == 1:
                        has_pend = 1
                        pend_ve = pos
                    continue
                rc = -1
                break
            if b == 93 and top_st == 5:
                sp -= 1
                pos += 1
                if sp == 1:
                    has_pend = 1
                    pend_ve = pos
                continue
            if sp == 1:
                top_vs = pos
            if b == 123 or b == 91:
                if sp >= max_stack:
                    rc = 2
                    break
                st_state[sp - 1] = 4 if st_kind[sp - 1] == 1 else 7
                st_kind[sp] = 1 if b == 123 else 0
                st_state[sp] = 0 if b == 123 else 5
                sp += 1
                pos += 1
                continue
            st_state[sp - 1] = 4 if st_kind[sp - 1] == 1 else 7
            if b == 34:
                str_top_k = 0
                str_top_v = 1 if sp == 1 else 0
                str_esc = 0
                str_has_esc = 0
                utf8_rem = 0
                pos += 1
                if not str_top_v:
                    while pos < limit and str_lut[data[pos]] == 0:
                        pos += 1
                    if pos < limit and data[pos] == 34:
                        pos += 1
                        continue
                phase = 2
                continue
            if b == 45 or (48 <= b <= 57):
                num_top_v = 1 if sp == 1 else 0
                num_st = 0 if b == 45 else (1 if b == 48 else 2)
                pos += 1
                phase = 3
                continue
            if b == 116:
                lit_top_v = 1 if sp == 1 else 0
                lit_kind = 0
                lit_idx = 1
                pos += 1
                phase = 4
                continue
            if b == 102:
                lit_top_v = 1 if sp == 1 else 0
                lit_kind = 1
                lit_idx = 1
                pos += 1
                phase = 4
                continue
            if b == 110:
                lit_top_v = 1 if sp == 1 else 0
                lit_kind = 2
                lit_idx = 1
                pos += 1
                phase = 4
                continue
            rc = -1
            break
        elif phase == 2:
            if str_esc == 0 and utf8_rem == 0:
                while pos < limit and str_lut[data[pos]] == 0:
                    pos += 1
                if pos >= limit:
                    break
                b = data[pos]
                if b == 34:
                    pos += 1
                    if str_top_k:
                        top_ke = pos
                        top_k_esc = str_has_esc
                        if str_has_esc or k_count < 0:
                            phase = 1
                            rc = 4
                            break
                        top_ks_inner = top_ks + 1
                        klen = (pos - 1) - top_ks_inner
                        matched = -1
                        for j in range(k_count):
                            if req_lens[j] == klen:
                                off = req_offs[j]
                                eq = 1
                                for m in range(klen):
                                    if data[top_ks_inner + m] != req_buf[off + m]:
                                        eq = 0
                                        break
                                if eq:
                                    matched = j
                                    break
                        cur_match = matched
                    elif str_top_v:
                        has_pend = 1
                        pend_ve = pos
                    phase = 1
                    continue
                if b == 92:
                    str_esc = 1
                    str_has_esc = 1
                    pos += 1
                    continue
                if b < 0x20:
                    rc = -1
                    break
                if 0xC2 <= b <= 0xDF:
                    utf8_rem = 1
                    utf8_lo = 0x80
                    utf8_hi = 0xBF
                elif b == 0xE0:
                    utf8_rem = 2
                    utf8_lo = 0xA0
                    utf8_hi = 0xBF
                elif (0xE1 <= b <= 0xEC) or (0xEE <= b <= 0xEF):
                    utf8_rem = 2
                    utf8_lo = 0x80
                    utf8_hi = 0xBF
                elif b == 0xED:
                    utf8_rem = 2
                    utf8_lo = 0x80
                    utf8_hi = 0x9F
                elif b == 0xF0:
                    utf8_rem = 3
                    utf8_lo = 0x90
                    utf8_hi = 0xBF
                elif 0xF1 <= b <= 0xF3:
                    utf8_rem = 3
                    utf8_lo = 0x80
                    utf8_hi = 0xBF
                elif b == 0xF4:
                    utf8_rem = 3
                    utf8_lo = 0x80
                    utf8_hi = 0x8F
                else:
                    rc = -1
                    break
                pos += 1
                continue
            if utf8_rem > 0:
                b = data[pos]
                if b < utf8_lo or b > utf8_hi:
                    rc = -1
                    break
                utf8_rem -= 1
                utf8_lo = 0x80
                utf8_hi = 0xBF
                pos += 1
                continue
            b = data[pos]
            if str_esc == 1:
                if b == 34 or b == 92 or b == 47 or b == 98 or b == 102 or b == 110 or b == 114 or b == 116:
                    str_esc = 0
                    pos += 1
                    continue
                if b == 117:
                    str_esc = 2
                    pos += 1
                    continue
                rc = -1
                break
            if not ((48 <= b <= 57) or (65 <= b <= 70) or (97 <= b <= 102)):
                rc = -1
                break
            str_esc += 1
            if str_esc == 6:
                str_esc = 0
            pos += 1
            continue
        elif phase == 3:
            while pos < limit:
                b = data[pos]
                if num_st == 0:
                    if b == 48:
                        num_st = 1
                        pos += 1
                    elif 49 <= b <= 57:
                        num_st = 2
                        pos += 1
                    else:
                        rc = -1
                        break
                elif num_st == 1:
                    if b == 46:
                        num_st = 3
                        pos += 1
                    elif b == 101 or b == 69:
                        num_st = 5
                        pos += 1
                    else:
                        if num_top_v:
                            has_pend = 1
                            pend_ve = pos
                        phase = 1
                        break
                elif num_st == 2:
                    if 48 <= b <= 57:
                        pos += 1
                    elif b == 46:
                        num_st = 3
                        pos += 1
                    elif b == 101 or b == 69:
                        num_st = 5
                        pos += 1
                    else:
                        if num_top_v:
                            has_pend = 1
                            pend_ve = pos
                        phase = 1
                        break
                elif num_st == 3:
                    if 48 <= b <= 57:
                        num_st = 4
                        pos += 1
                    else:
                        rc = -1
                        break
                elif num_st == 4:
                    if 48 <= b <= 57:
                        pos += 1
                    elif b == 101 or b == 69:
                        num_st = 5
                        pos += 1
                    else:
                        if num_top_v:
                            has_pend = 1
                            pend_ve = pos
                        phase = 1
                        break
                elif num_st == 5:
                    if b == 43 or b == 45:
                        num_st = 6
                        pos += 1
                    elif 48 <= b <= 57:
                        num_st = 7
                        pos += 1
                    else:
                        rc = -1
                        break
                elif num_st == 6:
                    if 48 <= b <= 57:
                        num_st = 7
                        pos += 1
                    else:
                        rc = -1
                        break
                else:
                    if 48 <= b <= 57:
                        pos += 1
                    else:
                        if num_top_v:
                            has_pend = 1
                            pend_ve = pos
                        phase = 1
                        break
            if rc < 0:
                break
        elif phase == 4:
            while pos < limit:
                b = data[pos]
                if lit_kind == 0:
                    want = 114 if lit_idx == 1 else (117 if lit_idx == 2 else 101)
                    tlen = 4
                elif lit_kind == 1:
                    want = 97 if lit_idx == 1 else (108 if lit_idx == 2 else (115 if lit_idx == 3 else 101))
                    tlen = 5
                else:
                    want = 117 if lit_idx == 1 else 108
                    tlen = 4
                if b != want:
                    rc = -1
                    break
                pos += 1
                lit_idx += 1
                if lit_idx == tlen:
                    if lit_top_v:
                        has_pend = 1
                        pend_ve = pos
                    phase = 1
                    break
            if rc < 0:
                break
        elif phase == 0:
            while pos < limit:
                b = data[pos]
                if b == 32 or b == 9 or b == 10 or b == 13:
                    pos += 1
                else:
                    break
            if pos >= limit:
                break
            b = data[pos]
            if b == 123:
                st_kind[0] = 1
                st_state[0] = 0
                sp = 1
                pos += 1
                if remaining == 0:
                    phase = 6
                    rc = 0
                    break
                phase = 1
            elif b == 91 or b == 34 or b == 45 or (48 <= b <= 57) or b == 116 or b == 102 or b == 110:
                rc = -2
                break
            else:
                rc = -1
                break
        else:
            rc = 0
            break

    if rc == 1 and pos == limit and at_eof:
        if phase != 6:
            rc = -1

    state[0] = phase
    state[1] = pos
    state[2] = sp
    state[3] = top_ks
    state[4] = top_ke
    state[5] = top_vs
    state[6] = top_k_esc
    state[7] = str_top_k
    state[8] = str_top_v
    state[9] = str_esc
    state[10] = str_has_esc
    state[11] = utf8_rem
    state[12] = utf8_lo
    state[13] = utf8_hi
    state[14] = num_st
    state[15] = num_top_v
    state[16] = lit_kind
    state[17] = lit_idx
    state[18] = lit_top_v
    state[19] = cur_match
    state[20] = has_pend
    state[21] = pend_ve
    state[22] = remaining
    return rc


def _disk_scanner(numba, np, lut, cache):
    compiled = numba.njit(cache=False)(_scan_json_object)
    key, meta = cache.cache_provenance(schema='atlas.json-member-scanner.v1', source_paths=(__file__,))

    def warm():
        state = np.zeros(24, dtype=np.int64)
        state[19] = -1
        state[22:24] = 1
        compiled(np.frombuffer(b'{"a":1}', dtype=np.uint8), 7, 1, state,
                 np.empty(64, dtype=np.uint8), np.empty(64, dtype=np.uint8),
                 np.empty(2, dtype=np.int64), np.zeros(1, dtype=np.uint8),
                 np.frombuffer(b'a', dtype=np.uint8), np.asarray((0,), dtype=np.int64),
                 np.asarray((1,), dtype=np.int64), lut)

    cache.populate_cached_route(
        cache.default_cache_root('json-member-scanner-cache'), cache_key=key, meta=meta,
        dispatchers=(compiled,), entrypoints=(compiled,), compile_entrypoints=warm,
        label='json_member_scanner', staging_prefix='json-member-scanner')
    return compiled


def _compiled_scanner():
    cached = _COMPILED_SCANNER[0]
    if cached is not None:
        return cached
    with _SCAN_LOCK:
        cached = _COMPILED_SCANNER[0]
        if cached is not None:
            return cached
        from atlas_tectonics._private import numba_cache
        try:
            import numba
            import numpy as np
        except ImportError as error:
            numba_cache.raise_fatal(error)
            _COMPILED_SCANNER[0] = False
            return False
        if bool(getattr(numba.config, 'DISABLE_JIT', False)):
            _COMPILED_SCANNER[0] = False
            return False
        lut = np.frombuffer(_STR_LUT_BYTES, dtype=np.uint8)
        with numba_cache.CACHE_LOCK:
            try:
                compiled = _disk_scanner(numba, np, lut, numba_cache)
            except Exception as error:
                numba_cache.raise_fatal(error)
                # A partially bound or locked dispatcher cannot be reused.
                compiled = numba.njit(cache=False)(_scan_json_object)
        _COMPILED_SCANNER[0] = (compiled, np, lut)
        return _COMPILED_SCANNER[0]


def _nonfinite_json(value):
    raise json.JSONDecodeError('Out of range float values are not JSON compliant: ' + value, '', 0)


def _byte_view(blob):
    view = memoryview(blob)
    try:
        if view.ndim != 1 or view.itemsize != 1 or not view.c_contiguous:
            raise TypeError('contiguous 1-D single-byte buffer required')
        if view.format == 'B':
            return view
        casted = view.cast('B')
        view.release()
        return casted
    except BaseException:
        view.release()
        raise


def _member_spans_impl(blob, names, check=None, *, start=0, budget=None, use_jit=None, optional=False):
    requested = tuple(dict.fromkeys(names))
    for name in requested:
        if not isinstance(name, str):
            raise TypeError('JSON member names must be strings')
    with _byte_view(blob) as octets:
        total = len(octets)
        if type(start) is not int or start < 0 or start > total:
            raise ValueError('invalid JSON scan start offset')
        if start == total:
            raise json.JSONDecodeError('Expecting value', '', start)

        k_count = len(requested)
        key_bound = 4 * sum(len(n) for n in requested)
        should_jit = (total >= _JIT_MIN_BYTES) if use_jit is None else bool(use_jit)
        stack_cap = 64

        with ExitStack() as held:
            if budget is not None:
                held.enter_context(
                    budget.reserve(
                        65536 + 128 * k_count + 4 * key_bound,
                        category='selective-bounds-scan',
                    )
                )
            if check is not None:
                check()
            backend = _compiled_scanner() if should_jit else False
            data = None
            req_buf = None
            try:
                req_parts = []
                req_offs_list = []
                req_lens_list = []
                buf_len = 0
                for name in requested:
                    try:
                        raw_key = name.encode('utf-8')
                    except UnicodeEncodeError:
                        raw_key = None
                    if raw_key is None:
                        req_offs_list.append(0)
                        req_lens_list.append(-1)
                    else:
                        req_offs_list.append(buf_len)
                        req_lens_list.append(len(raw_key))
                        req_parts.append(raw_key)
                        buf_len += len(raw_key)
                req_buf_bytes = b''.join(req_parts)
                wanted_idx = {name: i for i, name in enumerate(requested)}
                slot_count = max(1, k_count)

                if backend:
                    scanner, np, str_lut = backend
                    data = np.frombuffer(octets, dtype=np.uint8)
                    data.flags.writeable = False
                    state = np.zeros(24, dtype=np.int64)
                    st_kind = np.empty(stack_cap, dtype=np.uint8)
                    st_state = np.empty(stack_cap, dtype=np.uint8)
                    out_spans = np.empty(slot_count * 2, dtype=np.int64)
                    found_flags = np.zeros(slot_count, dtype=np.uint8)
                    req_buf = np.frombuffer(req_buf_bytes if req_buf_bytes else b'\x00', dtype=np.uint8)
                    req_offs = np.asarray(req_offs_list if k_count else (0,), dtype=np.int64)
                    req_lens = np.asarray(req_lens_list if k_count else (0,), dtype=np.int64)
                else:
                    scanner = _scan_json_object
                    data = octets
                    str_lut = _STR_LUT_BYTES
                    state = [0] * 24
                    st_kind = bytearray(stack_cap)
                    st_state = bytearray(stack_cap)
                    out_spans = [0] * (slot_count * 2)
                    found_flags = bytearray(slot_count)
                    req_buf = req_buf_bytes if req_buf_bytes else b'\x00'
                    req_offs = req_offs_list if k_count else [0]
                    req_lens = req_lens_list if k_count else [0]
                state[1] = start
                state[19] = -1
                state[22] = k_count
                # Sparse certificate sets use the caller's dictionary for every key, including
                # unescaped keys. Comparing each one to all requested names is quadratic.
                state[23] = -1 if optional else k_count

                while True:
                    pos = int(state[1])
                    if check is not None and pos != start:
                        check()
                    limit = total if check is None else min(total, pos + _CHECK_CHUNK)
                    at_eof = 1 if limit == total else 0
                    rc = scanner(
                        data,
                        limit,
                        at_eof,
                        state,
                        st_kind,
                        st_state,
                        out_spans,
                        found_flags,
                        req_buf,
                        req_offs,
                        req_lens,
                        str_lut,
                    )
                    if rc == 0:
                        break
                    if rc == 1:
                        continue
                    if rc == 2:
                        if stack_cap >= _MAX_SCAN_DEPTH:
                            raise ValueError('JSON nesting depth exceeds %d' % _MAX_SCAN_DEPTH)
                        new_stack = min(_MAX_SCAN_DEPTH, stack_cap * 2)
                        if backend:
                            nk = np.empty(new_stack, dtype=np.uint8)
                            ns = np.empty(new_stack, dtype=np.uint8)
                            nk[:stack_cap] = st_kind
                            ns[:stack_cap] = st_state
                            st_kind, st_state = nk, ns
                        else:
                            st_kind.extend(bytearray(new_stack - stack_cap))
                            st_state.extend(bytearray(new_stack - stack_cap))
                        stack_cap = new_stack
                        continue
                    if rc == 4:
                        ks, ke = int(state[3]), int(state[4])
                        lease = (
                            nullcontext()
                            if budget is None
                            else budget.reserve(4096 + 6 * (ke - ks), category='selective-bounds-key-decode')
                        )
                        with lease:
                            key = (json.loads(bytes(octets[ks:ke])) if state[6] else
                                   bytes(octets[ks+1:ke-1]).decode('utf-8'))
                            idx = wanted_idx.get(key, -1)
                            del key
                        state[19] = idx
                        continue
                    if rc == -2:
                        raise ValueError('expected a JSON object at byte %d' % int(state[1]))
                    raise json.JSONDecodeError('malformed JSON', '', int(state[1]))

                for i in range(k_count):
                    if not optional and not found_flags[i]:
                        raise KeyError(requested[i])
                return {
                    requested[i]: (int(out_spans[i * 2]), int(out_spans[i * 2 + 1]))
                    for i in range(k_count) if found_flags[i]
                }
            finally:
                data = None
                req_buf = None


def optional_member_spans(blob, names, *, budget):
    """One scan for a sparse set of object keys. Missing members have no span."""
    return _member_spans_impl(blob, names, budget=budget, optional=True) if names else {}


def member_span(blob, name, check=None, *, start=0, budget=None):
    """Where the value of top-level member ``name`` lies in one JSON object's bytes: (start, end)."""
    return member_spans(blob, (name,), check, start=start, budget=budget)[name]


def member_spans(blob, names, check=None, *, start=0, budget=None):
    """Where the values of top-level members ``names`` lie in one JSON object's bytes: {name: (start, end)}.

    For a reader that needs a few members of a large program-issued record, found in one pass
    whatever their order and stopping immediately once all requested names are found. Uses pure
    Python below ``_JIT_MIN_BYTES`` (1 MiB) and lazy ``@njit`` at or above it. ``KeyError`` if any
    requested name is absent.
    ``check`` is called periodically as the scan proceeds so a caller can cancel it.
    ``start``: where the object opens in ``blob``, for one nested in a larger record.
    """
    return _member_spans_impl(blob, names, check=check, start=start, budget=budget, use_jit=None)


def read_object_members(blob, names, *, budget=None, check=None, start=0):
    """Decode only top-level ``names`` from a JSON object buffer, skipping unselected members.

    Stops scanning once all requested ``names`` are found (leaving trailing/unselected members such
    as ``physical_measure_receipts`` unparsed) while charging ``budget`` before copying or decoding
    selected member slices and rejecting non-finite constants.
    """
    requested = tuple(dict.fromkeys(names))
    for name in requested:
        if not isinstance(name, str):
            raise TypeError('JSON member names must be strings')
    spans = member_spans(blob, requested, check=check, start=start, budget=budget)
    if not requested:
        return {}
    from atlas_tectonics._private.codecs.mesh_tables import _decode_charge_funded
    with _byte_view(blob) as octets, ExitStack() as held:
        result = {}
        for name in requested:
            if check is not None:
                check()
            s, e = spans[name]
            span_len = e - s
            with octets[s:e] as span_view:
                if budget is not None:
                    charge = _decode_charge_funded(span_view, budget)
                    with budget.reserve(65536 + span_len, category='selective-bounds-span-copy'):
                        part = bytes(span_view)
                        held.enter_context(budget.reserve(charge, category='selective-bounds-decode'))
                        result[name] = json.loads(part, parse_constant=_nonfinite_json)
                        del part
                else:
                    part = bytes(span_view)
                    result[name] = json.loads(part, parse_constant=_nonfinite_json)
                    del part
        return result


@contextmanager
def decoded_member(blob, name, resources, budget, cancel, *, category):
    """``{name: value}`` decoded from one member of a JSON record, leaving the rest as the bytes it is."""
    start, end = member_span(blob, name, lambda: resources.check(cancel))
    with ExitStack() as held:
        with resources.workspace(budget, 65536+end-start, cancel=cancel, category=category):
            # One allocation: the lease covers a single copy of the span, and ends with that copy.
            part = b''.join((json.dumps(name).encode('ascii').join((b'{', b':')), memoryview(blob)[start:end], b'}'))
            decoded = held.enter_context(resources.decoded(part, budget=budget, cancel=cancel))
            del part
        yield decoded


def inspect_compact_preadvance(coverage, mesh, graph, bounds, resources, budget,
                               cancel, artifacts, record, save):
    """Report counts and minimum positive volume with bounded projection and streamed capture."""
    from atlas_shared.execution.profiling import diagnostic_captures_enabled
    from atlas_tectonics.integration.heat.mimetic_heat import _q
    check = lambda: resources.check(cancel)
    if diagnostic_captures_enabled():
        record['preadvance_operands'] = capture_operands(artifacts, budget=budget, check=check,
                                                         bounds=bounds._json)
        save()
    with coverage_projection(mesh, budget=budget, check=check) as projected:
        record['observed_preadvance_counts'] = dict(cells=len(projected['cells']), faces=len(projected['faces']))
        save()
        # The report uses only the closed graph's cell end volumes. Decode that member
        # and leave the rest, most of which is measure receipts, as the bytes it already is.
        with decoded_member(graph._json, 'cells', resources, budget, cancel,
                            category='private-original-coverage-cells') as decoded:
            with resources.workspace(budget, 65536+4096*sys.getrecursionlimit(),
                    cancel=cancel, category='private-original-coverage-sizing'):
                size = coverage._coverage_bytes(projected, decoded.value, resources, cancel)
            with resources.workspace(budget, size, cancel=cancel, category='private-original-coverage-check'):
                def decode(pair):
                    check()
                    return _q(pair)
                result = coverage.physical_coverage(projected, decoded.value, decode)
                result['minimum_positive_booked_volume_m3'] = coverage._copy_value(
                    result['minimum_positive_booked_volume_m3'], check)
                check()
    record['current_physical_coverage'] = result
    save()
    return result


def postpublication(workflow):
    """Adopt the compact store's change token so the unchanged live result avoids redundant restore."""
    from atlas_tectonics._private.codecs.compact_restart_store import is_compact_restart_store
    store = workflow._store
    if not is_compact_restart_store(store):
        return
    token = store.change_token()
    # The live result was scientifically admitted before publication. Only a
    # proven, unchanged storage token can suppress its redundant cold restore.
    workflow._token = token

