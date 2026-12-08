"""Compiled streaming canonical-JSON exact-width scanner behind width_gate.

Provides a cache-locked Numba implementation of ``width_gate.StreamScanner`` for
both ``OptionalScan`` and ``WidthTable.scan``. Plain import of ``width_gate``
never imports ``numba`` or this module.
"""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path
from typing import Any

import numpy as np
from numba import njit

from atlas_tectonics._private import numba_cache
from atlas_tectonics._private.integration import width_gate as WG

_MODULE_PATH = Path(__file__).resolve()
_CACHE_SCHEMA = 'atlas.width-scan.v1'
_MODULE_PREFIX = 'compiled_width_scan'
_ENV_CACHE_DIR = 'ATLAS_WIDTH_SCAN_CACHE'
_ENV_CACHE_KEY = 'ATLAS_WIDTH_SCAN_CACHE_KEY'
_ENV_CACHE_ROOT = 'ATLAS_WIDTH_SCAN_CACHE_ROOT'
_ENV_SOURCE_ID = 'ATLAS_WIDTH_SCAN_SOURCE_IDENTITY'
_ROUTE_NAME = 'compiled:numba-width-scan'

_ROUTE_LOCK = threading.RLock()
_INSTALLED_INFO: dict[str, Any] | None = None

_QUOTE = 34
_ESCAPE = 92
_MINUS = 45
_ZERO = 48
_X = 120
_LBRACE = 123
_RBRACE = 125
_LBRACK = 91
_RBRACK = 93
_COMMA = 44
_COLON = 58

_ST_START = 0
_ST_MINUS = 1
_ST_ZERO = 2
_ST_X = 3
_ST_DIGITS = 4
_ST_OTHER = 5

_RC_NEED_MORE = 0
_RC_ROOT_KEY = 1
_RC_ERR = -1
_RC_GROW_STACK = -2
_RC_GROW_KEY = -3

_NIBBLE_BITS = np.full(256, -1, dtype=np.int8)
for _ch, _bits in (('0', 0), ('1', 1), ('2', 2), ('3', 2), ('4', 3), ('5', 3), ('6', 3), ('7', 3)):
    _NIBBLE_BITS[ord(_ch)] = _bits
for _ch in b'89abcdef':
    _NIBBLE_BITS[_ch] = 4
_NIBBLE_BITS.flags.writeable = False


@njit(cache=False, inline='always')
def _save_state(
    state,
    in_string,
    str_is_key,
    str_state,
    str_first,
    str_digits,
    str_escape,
    sp,
    scalar,
    cur_field,
    key_len,
):
    state[0] = in_string
    state[1] = str_is_key
    state[2] = str_state
    state[3] = str_first
    state[4] = str_digits
    state[5] = str_escape
    state[6] = sp
    state[7] = scalar
    state[8] = cur_field
    state[9] = key_len


@njit(cache=False)
def _scan_chunk_jit(
    data,
    at,
    end,
    state,
    st_kind,
    st_elems,
    st_f0,
    st_f1,
    st_key_next,
    field_stats,
    lut,
    key_buf,
):
    in_string = state[0]
    str_is_key = state[1]
    str_state = state[2]
    str_first = state[3]
    str_digits = state[4]
    str_escape = state[5]
    sp = state[6]
    scalar = state[7]
    cur_field = state[8]
    key_len = state[9]

    max_depth = st_kind.shape[0]
    max_key_len = key_buf.shape[0]

    while at < end:
        if in_string:
            if str_escape:
                if str_is_key and sp == 1 and key_len >= max_key_len:
                    _save_state(
                        state, in_string, str_is_key, str_state, str_first,
                        str_digits, str_escape, sp, scalar, cur_field, key_len,
                    )
                    return at, _RC_GROW_KEY
                str_escape = 0
                str_state = _ST_OTHER
                if str_is_key and sp == 1:
                    key_buf[key_len] = data[at]
                    key_len += 1
                at += 1
                continue

            if str_state == _ST_OTHER and not (str_is_key and sp == 1):
                while at < end:
                    b = data[at]
                    if b == _QUOTE or b == _ESCAPE:
                        break
                    at += 1
                if at >= end:
                    break

            if str_state == _ST_DIGITS and not (str_is_key and sp == 1):
                while at < end:
                    b = data[at]
                    if lut[b] < 0:
                        break
                    str_digits += 1
                    at += 1
                if at >= end:
                    break

            b = data[at]
            if b == _QUOTE:
                if str_state != _ST_DIGITS and str_state != _ST_OTHER:
                    str_state = _ST_OTHER
                in_string = 0
                if str_is_key:
                    if sp == 1:
                        _save_state(
                            state, in_string, str_is_key, str_state, str_first,
                            str_digits, str_escape, sp, scalar, cur_field, key_len,
                        )
                        return at + 1, _RC_ROOT_KEY
                    at += 1
                    continue
                bits = np.int64(-1)
                if str_state == _ST_DIGITS and str_first >= 0:
                    if str_digits == 1 and str_first == _ZERO:
                        bits = np.int64(0)
                    else:
                        bits = np.int64(4) * (str_digits - 1) + np.int64(lut[str_first])
                if sp == 0:
                    if bits >= 0:
                        field_stats[cur_field, 1] += 1
                        field_stats[cur_field, 4] = 1
                        field_stats[cur_field, 2] = max(field_stats[cur_field, 2], bits)
                else:
                    top = sp - 1
                    e = st_elems[top] + 1
                    st_elems[top] = e
                    if st_kind[top] == 0 and e <= 2:
                        if e == 1:
                            st_f0[top] = bits
                        else:
                            st_f1[top] = bits
                    elif bits >= 0:
                        field_stats[cur_field, 1] += 1
                        field_stats[cur_field, 4] = 1
                        field_stats[cur_field, 2] = max(field_stats[cur_field, 2], bits)
                at += 1
                continue

            if b == _ESCAPE:
                if str_is_key and sp == 1 and key_len >= max_key_len:
                    _save_state(
                        state, in_string, str_is_key, str_state, str_first,
                        str_digits, str_escape, sp, scalar, cur_field, key_len,
                    )
                    return at, _RC_GROW_KEY
                str_escape = 1
                str_state = _ST_OTHER
                if str_is_key and sp == 1:
                    key_buf[key_len] = _ESCAPE
                    key_len += 1
                at += 1
                continue

            if (str_state == _ST_X or str_state == _ST_DIGITS) and lut[b] >= 0:
                if str_state == _ST_X:
                    str_first = np.int64(b)
                    str_state = _ST_DIGITS
                str_digits += 1
                at += 1
                continue
            if str_state == _ST_X or str_state == _ST_DIGITS:
                str_state = _ST_OTHER
                continue

            if str_is_key and sp == 1 and key_len >= max_key_len:
                _save_state(
                    state, in_string, str_is_key, str_state, str_first,
                    str_digits, str_escape, sp, scalar, cur_field, key_len,
                )
                return at, _RC_GROW_KEY

            if str_state == _ST_START:
                if b == _MINUS:
                    str_state = _ST_MINUS
                elif b == _ZERO:
                    str_state = _ST_ZERO
                else:
                    str_state = _ST_OTHER
            elif str_state == _ST_MINUS:
                str_state = _ST_ZERO if b == _ZERO else _ST_OTHER
            elif str_state == _ST_ZERO:
                str_state = _ST_X if b == _X else _ST_OTHER

            if str_is_key and sp == 1:
                key_buf[key_len] = b
                key_len += 1
            at += 1
            continue

        found = 0
        while at < end:
            b = data[at]
            if (
                b == _QUOTE
                or b == _LBRACE
                or b == _RBRACE
                or b == _LBRACK
                or b == _RBRACK
                or b == _COMMA
                or b == _COLON
            ):
                found = 1
                break
            scalar = 1
            at += 1
        if not found:
            break

        b = data[at]
        if (b == _LBRACE or b == _LBRACK) and sp >= max_depth:
            _save_state(
                state, in_string, str_is_key, str_state, str_first,
                str_digits, str_escape, sp, scalar, cur_field, key_len,
            )
            return at, _RC_GROW_STACK
        at += 1
        if b == _QUOTE:
            is_key = 0
            if sp > 0:
                top = sp - 1
                if st_kind[top] == 1 and st_key_next[top] != 0:
                    is_key = 1
                    st_key_next[top] = 0
            in_string = 1
            str_is_key = is_key
            str_state = _ST_START
            str_first = -1
            str_digits = 0
            str_escape = 0
            key_len = 0
        elif b == _LBRACE:
            st_kind[sp] = 1
            st_elems[sp] = 0
            st_f0[sp] = -1
            st_f1[sp] = -1
            st_key_next[sp] = 1
            sp += 1
        elif b == _LBRACK:
            st_kind[sp] = 0
            st_elems[sp] = 0
            st_f0[sp] = -1
            st_f1[sp] = -1
            st_key_next[sp] = 0
            sp += 1
        elif b == _RBRACK or b == _RBRACE:
            if scalar:
                scalar = 0
                if sp > 0:
                    top = sp - 1
                    e = st_elems[top] + 1
                    st_elems[top] = e
                    if st_kind[top] == 0 and e <= 2:
                        if e == 1:
                            st_f0[top] = -1
                        else:
                            st_f1[top] = -1
            if sp <= 0:
                return at, _RC_ERR
            sp -= 1
            if b == _RBRACK:
                elems = st_elems[sp]
                f0 = st_f0[sp]
                f1 = st_f1[sp]
                if elems == 2 and f0 >= 0 and f1 >= 0:
                    field_stats[cur_field, 0] += 1
                    field_stats[cur_field, 4] = 1
                    field_stats[cur_field, 2] = max(field_stats[cur_field, 2], f0)
                    field_stats[cur_field, 3] = max(field_stats[cur_field, 3], f1)
                else:
                    if elems >= 1 and f0 >= 0:
                        field_stats[cur_field, 1] += 1
                        field_stats[cur_field, 4] = 1
                        field_stats[cur_field, 2] = max(field_stats[cur_field, 2], f0)
                    if elems >= 2 and f1 >= 0:
                        field_stats[cur_field, 1] += 1
                        field_stats[cur_field, 4] = 1
                        field_stats[cur_field, 2] = max(field_stats[cur_field, 2], f1)
            if sp == 0:
                cur_field = 0
            if sp > 0:
                top = sp - 1
                e = st_elems[top] + 1
                st_elems[top] = e
                if st_kind[top] == 0 and e <= 2:
                    if e == 1:
                        st_f0[top] = -1
                    else:
                        st_f1[top] = -1
        elif b == _COMMA:
            if scalar:
                scalar = 0
                if sp > 0:
                    top = sp - 1
                    e = st_elems[top] + 1
                    st_elems[top] = e
                    if st_kind[top] == 0 and e <= 2:
                        if e == 1:
                            st_f0[top] = -1
                        else:
                            st_f1[top] = -1
            if sp > 0 and st_kind[sp - 1] == 1:
                st_key_next[sp - 1] = 1

    _save_state(
        state, in_string, str_is_key, str_state, str_first,
        str_digits, str_escape, sp, scalar, cur_field, key_len,
    )
    return at, _RC_NEED_MORE


class CompiledStreamScanner:
    """Compiled equivalent of ``width_gate.StreamScanner``."""

    def __init__(self, max_depth: int = 512, max_fields: int = 256, max_key_bytes: int = 16384):
        depth = max(1, int(max_depth))
        fields = max(1, int(max_fields))
        key_bytes = max(1, int(max_key_bytes))
        self.fields_names = ['$']
        self.field_map = {'$': 0}
        self._state = np.zeros(10, dtype=np.int64)
        self._state[3] = -1
        self._st_kind = np.empty(depth, dtype=np.int64)
        self._st_elems = np.empty(depth, dtype=np.int64)
        self._st_f0 = np.empty(depth, dtype=np.int64)
        self._st_f1 = np.empty(depth, dtype=np.int64)
        self._st_key_next = np.empty(depth, dtype=np.int8)
        self._field_stats = np.zeros((fields, 5), dtype=np.int64)
        self._key_buf = np.empty(key_bytes, dtype=np.uint8)

    def _grow_stack(self) -> None:
        old = self._st_kind.shape[0]
        new = old * 2
        for attr, dt in (
            ('_st_kind', np.int64),
            ('_st_elems', np.int64),
            ('_st_f0', np.int64),
            ('_st_f1', np.int64),
            ('_st_key_next', np.int8),
        ):
            buf = np.empty(new, dtype=dt)
            buf[:old] = getattr(self, attr)
            setattr(self, attr, buf)

    def _grow_fields(self) -> None:
        old = self._field_stats.shape[0]
        buf = np.zeros((old * 2, 5), dtype=np.int64)
        buf[:old] = self._field_stats
        self._field_stats = buf

    def _grow_key(self) -> None:
        old = self._key_buf.shape[0]
        buf = np.empty(old * 2, dtype=np.uint8)
        buf[:old] = self._key_buf
        self._key_buf = buf

    def feed(self, data):
        try:
            mv = memoryview(data)
        except TypeError:
            mv = memoryview(bytes(data))
        if not mv.c_contiguous or mv.ndim != 1 or mv.format != 'B':
            mv = memoryview(bytes(mv))
        arr = np.frombuffer(mv, dtype=np.uint8)
        if arr.flags.writeable:
            ro = arr.view()
            ro.flags.writeable = False
            arr = ro
        at, end = 0, arr.shape[0]
        while at < end:
            at, rc = _scan_chunk_jit(
                arr,
                at,
                end,
                self._state,
                self._st_kind,
                self._st_elems,
                self._st_f0,
                self._st_f1,
                self._st_key_next,
                self._field_stats,
                _NIBBLE_BITS,
                self._key_buf,
            )
            if rc == _RC_NEED_MORE:
                break
            if rc == _RC_ROOT_KEY:
                klen = int(self._state[9])
                name = json.loads(b'"' + bytes(self._key_buf[:klen]) + b'"')
                idx = self.field_map.get(name)
                if idx is None:
                    idx = len(self.fields_names)
                    while idx >= self._field_stats.shape[0]:
                        self._grow_fields()
                    self.fields_names.append(name)
                    self.field_map[name] = idx
                self._state[8] = idx
                self._state[9] = 0
            elif rc == _RC_GROW_STACK:
                self._grow_stack()
            elif rc == _RC_GROW_KEY:
                self._grow_key()
            else:
                raise ValueError('unbalanced canonical JSON container in StreamScanner')
        return self

    def skip_value(self, widths=None):
        """Advance past one complete JSON value without scanning it, merging ``widths``."""
        st = self._state
        if st[0] != 0 or st[7] != 0:
            raise ValueError('skip_value requires a value boundary')
        sp = int(st[6])
        if sp > 0 and self._st_kind[sp - 1] == 1 and self._st_key_next[sp - 1] != 0:
            raise ValueError('skip_value cannot skip an object key')
        if sp > 0:
            top = sp - 1
            e = int(self._st_elems[top]) + 1
            self._st_elems[top] = e
            if self._st_kind[top] == 0 and e <= 2:
                if e == 1:
                    self._st_f0[top] = -1
                else:
                    self._st_f1[top] = -1
        if widths is not None:
            cf = int(st[8])
            while cf >= self._field_stats.shape[0]:
                self._grow_fields()
            row = self._field_stats[cf]
            row[0] += widths['count']
            row[1] += widths['integers']
            row[4] = 1
            row[2] = max(row[2], widths['max_numerator_bits'])
            row[3] = max(row[3], widths['max_denominator_bits'])
        return self

    def finish(self):
        st = self._state
        if st[7]:
            st[7] = 0
            sp = int(st[6])
            if sp > 0:
                top = sp - 1
                e = int(self._st_elems[top]) + 1
                self._st_elems[top] = e
                if self._st_kind[top] == 0 and e <= 2:
                    if e == 1:
                        self._st_f0[top] = -1
                    else:
                        self._st_f1[top] = -1
        fs = self._field_stats
        out = {}
        for idx, name in enumerate(self.fields_names):
            if fs[idx, 4]:
                out[name] = {
                    'count': int(fs[idx, 0]),
                    'integers': int(fs[idx, 1]),
                    'max_numerator_bits': int(fs[idx, 2]),
                    'max_denominator_bits': int(fs[idx, 3]),
                }
        return dict(sorted(out.items()))


def _ensure_compiled():
    return _scan_chunk_jit, CompiledStreamScanner


def _warm_signature() -> None:
    _, scanner_cls = _ensure_compiled()
    samples = (
        b'{"a":["0x0","0x1"],"b":"-0x10","k\\"1":{"n":"0xdeadbeef","x":[]},"s":',
        b'"0x0"',
        b'}',
    )
    got = scanner_cls()
    ref = WG.StreamScanner()
    for part in samples:
        for chunk in (part[:3], part[3:]):
            got.feed(bytes(chunk))
            ref.feed(bytes(chunk))
    got2, ref2 = scanner_cls(), WG.StreamScanner()
    for sc in (got2, ref2):
        sc.feed(b'{"kept":')
        sc.skip_value({'count': 2, 'integers': 1, 'max_numerator_bits': 64, 'max_denominator_bits': 12})
        sc.feed(b',"z":["0x1","0x2"]}')
    if got.finish() != ref.finish() or got2.finish() != ref2.finish():
        raise RuntimeError('compiled width scanner warmup parity failed')


def default_cache_root() -> Path:
    return numba_cache.default_cache_root('width-scan-cache', env_var=_ENV_CACHE_ROOT)


def prewarm_cache(
    cache_root: str | os.PathLike[str],
    *,
    lock: bool = False,
    source_identity: str | None = None,
) -> tuple[str, dict[str, Any]]:
    jit_fn, _ = _ensure_compiled()
    return numba_cache.prewarm_cache(
        cache_root,
        schema=_CACHE_SCHEMA,
        source_paths=(_MODULE_PATH,),
        module_prefix=_MODULE_PREFIX,
        dispatchers=(jit_fn,),
        entrypoints=(jit_fn,),
        self_test=_warm_signature,
        label='width scan',
        staging_prefix='width-scan',
        lock=lock,
        source_identity=source_identity,
    )


def ensure_warm_cache(
    cache_root: str | os.PathLike[str] | None = None,
    *,
    source_identity: str | None = None,
) -> tuple[str, str]:
    root = default_cache_root() if cache_root is None else cache_root
    return numba_cache.ensure_warm_cache(
        root,
        schema=_CACHE_SCHEMA,
        source_paths=(_MODULE_PATH,),
        prewarm_module=__name__,
        label='width scan',
        source_identity=source_identity,
        env_source_identity=_ENV_SOURCE_ID,
    )


def _set_hook(enabled: bool) -> None:
    WG._compiled_scanner_factory = CompiledStreamScanner if enabled else None


def uninstall() -> None:
    """Clear ``width_gate._compiled_scanner_factory`` and active route state."""
    global _INSTALLED_INFO
    with _ROUTE_LOCK:
        _set_hook(False)
        _INSTALLED_INFO = None


def installed_generation() -> str | None:
    """Return the active immutable cache generation identifier, if installed."""
    with _ROUTE_LOCK:
        return None if _INSTALLED_INFO is None else _INSTALLED_INFO['generation']


def install(
    cache_dir: str | os.PathLike[str] | None = None,
    *,
    cache_root: str | os.PathLike[str] | None = None,
    lock: bool = True,
    source_identity: str | None = None,
) -> dict[str, Any]:
    global _INSTALLED_INFO
    jit_fn, _ = _ensure_compiled()
    target = cache_dir
    if target is None and not os.environ.get(_ENV_CACHE_DIR):
        target, _ = ensure_warm_cache(cache_root, source_identity=source_identity)

    def _apply() -> None:
        _set_hook(True)

    def _clear() -> None:
        global _INSTALLED_INFO
        _set_hook(False)
        _INSTALLED_INFO = None

    with _ROUTE_LOCK:
        info = numba_cache.install_cached_route(
            cache_dir=target,
            env_cache_var=_ENV_CACHE_DIR,
            env_key_var=_ENV_CACHE_KEY,
            dispatchers=(jit_fn,),
            entrypoints=(jit_fn,),
            load_entrypoints=_warm_signature,
            label='width scan',
            route_name=_ROUTE_NAME,
            lock=lock,
            require_cache_dir=True,
            apply_hook=_apply,
            clear_hook=_clear,
        )
        _INSTALLED_INFO = info
        return {'route': info['route'], 'generation': info['generation']}
