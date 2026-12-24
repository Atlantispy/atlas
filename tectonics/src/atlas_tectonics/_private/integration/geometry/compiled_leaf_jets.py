"""External compiled J-3 leaf evaluator behind moving_interface_moments._compiled_leaf_factory.

Keeps ``moving_interface_moments.integrate`` as the single integration driver (geometry setup,
exact-rational closures, priority queue, certified event splitting, fallback, and WorkBudget order)
while accelerating only the five leaf-interior Taylor/geometry routines that run on owning
``(13, 2, 11)`` base-``10^9`` ``int64`` limb arrays via ``compiled_leaf_limbs`` ``@njit`` kernels:

1. ``_limb_rotated`` / ``_limb_ray`` / ``_limb_normal`` / ``_limb_chart``
2. ``_fast_active_intersection``
3. ``_fast_clip``
4. ``fast_limb_annular_first_moments`` (plus ``_fast_rectangle_coordinate_jets`` & ``_fast_disk_first_moments``)
5. ``eval_leaf`` / ``enclose_leaf`` (returned by ``make_leaf_evaluator``)

Why a separate limb-array leaf control path is needed: each coefficient endpoint is an ``int64[11]``
vector rather than a scalar ``Decimal``, so arithmetic, zero checks, and sign guards cannot use Python
scalar operators without converting 26 ``Decimal`` objects per operation. Rare straddling predicate
refinements convert only that single ambiguous jet back to ``Decimal`` and delegate to existing
``moving_interface_moments`` / ``moving_face_moments`` helpers.

Offline build/qualification (``prewarm_cache``, ``ensure_warm_cache``, ``verify_cache_dir``,
``_self_test``) live separately from worker runtime ``install()``, which only validates the cheap
immutable selection boundary (non-empty safe directory outside package trees, matching generation
name, non-empty ``.nbi``/``.nbc`` cache files, disabled-compile lock) with zero file hashing or
numerical self-tests.
"""
from __future__ import annotations

from collections.abc import Set as AbstractSet
from contextlib import ExitStack, contextmanager
import ctypes
from decimal import Decimal, Overflow as DecimalOverflow
import functools
from fractions import Fraction as Q
import hashlib
from itertools import combinations
import json
import os
from pathlib import Path
import platform
import shutil
import sys
import threading
from typing import Any, Callable
import uuid

import numpy as np

from atlas_tectonics.integration.coupling.q2_directed import _Branch
from atlas_tectonics.integration.geometry import (
    differential_geometry as D,
    moving_face_moments as T,
    moving_interface_moments as IM,
    rigid_intersection as RI,
    volume as V,
    volume_bounds as B,
    volume_overlap as O,
    wall_measures as W,
)
from atlas_tectonics._private import numba_cache as _NUMBA_CACHE
from atlas_tectonics._private.integration.geometry import compiled_leaf_limbs as _LIMBS
from atlas_tectonics._private.integration.geometry import mi_native_loader as MI

ORDER = T.ORDER  # 12
N1 = ORDER + 1   # 13
NL = 9
R = 2 + NL       # 11
LIMB_SHAPE = (N1, 2, R)
PREC = 80
BASE = 1_000_000_000
EMAX = 999_999
EMIN = -999_999
ETINY = EMIN - PREC + 1

OK = 0
OVERFLOW = 1
FALLBACK = 2
BRANCH = 3
_Q0 = Q(0)
_Q1 = Q(1)


def _snap_cache_entry_bytes(name: Any, vector: Any, offset: Any, cnts: tuple[int, ...]) -> int:
    """Conservative retained-RAM charge for a distinct snapshot-pose cache entry."""
    values = (*(q for pair in vector for q in pair), offset, *cnts)
    key_bytes = 4 * len(name) if isinstance(name, str) else (64 + 16 * len(name) if isinstance(name, tuple) else 64)
    return V._keep_bytes(values, objects=7) + key_bytes

def new_owning_jet() -> np.ndarray:
    """Allocate a zeroed owning (13, 2, 11) int64 array."""
    return np.zeros(LIMB_SHAPE, dtype=np.int64)


def clone_owning_jet(src: np.ndarray) -> np.ndarray:
    """Return a fresh independent owning (13, 2, 11) int64 copy of ``src``."""
    out = np.empty(LIMB_SHAPE, dtype=np.int64)
    np.copyto(out, src)
    return out


def is_owning_jet(arr: Any) -> bool:
    """True iff ``arr`` is an independent owning (13, 2, 11) int64 array."""
    return (
        isinstance(arr, np.ndarray)
        and arr.shape == LIMB_SHAPE
        and arr.dtype == np.int64
        and bool(arr.flags.owndata)
        and arr.base is None
    )


def assert_owning_cache_payload(value: Any) -> None:
    """Verify recursively that every ndarray inside a G._ROTATION_TABLE payload owns its buffer."""
    if isinstance(value, np.ndarray):
        if not is_owning_jet(value):
            raise AssertionError(
                f'Cache ndarray must be owning (13, 2, 11) int64; got shape={value.shape}, '
                f'dtype={value.dtype}, owndata={value.flags.owndata}, base={type(value.base)}'
            )
    elif isinstance(value, (tuple, list)):
        for item in value:
            assert_owning_cache_payload(item)
    elif isinstance(value, dict):
        for k, v in value.items():
            assert_owning_cache_payload(k)
            assert_owning_cache_payload(v)


_UNSET = object()


def _v4_dll(backend: LimbBackend, dll: Any = _UNSET) -> Any:
    resolved = MI.selected() if dll is _UNSET else dll
    if resolved is None:
        return None
    if type(backend) is FastLimbBackend and not backend.hooks and backend.mod is _LIMBS:
        return resolved
    return None


def _try_point_iv(backend: LimbBackend, q: int | Q, out: np.ndarray | None = None) -> np.ndarray | None:
    try:
        return backend.point_q(q, out=out)
    except (OverflowError, DecimalOverflow):
        return None


def _try_pair_iv(backend: LimbBackend, lo: int | Q, hi: int | Q, out: np.ndarray) -> bool:
    try:
        if lo == hi:
            backend.point_q(lo, out=out)
            return True
        ep_fn = getattr(backend, '_q_endpoint_fn', None) if type(backend) is FastLimbBackend and not backend.hooks else None
        if ep_fn is not None:
            lo_q = lo if type(lo) is Q else Q(lo)
            cached = backend._q_iv_cache.get(lo_q)
            if cached is not None:
                np.copyto(out[0], cached[0])
            elif ep_fn(lo_q, True, out[0]) != OK:
                np.copyto(out[0], backend.point_q(lo_q)[0])
            hi_q = hi if type(hi) is Q else Q(hi)
            cached = backend._q_iv_cache.get(hi_q)
            if cached is not None:
                np.copyto(out[1], cached[1])
            elif ep_fn(hi_q, False, out[1]) != OK:
                np.copyto(out[1], backend.point_q(hi_q)[1])
            return True
        np.copyto(out[0], backend.point_q(lo)[0])
        np.copyto(out[1], backend.point_q(hi)[1])
        return True
    except (OverflowError, DecimalOverflow):
        return False


def _try_vec_iv(backend: LimbBackend, vec: tuple, out: np.ndarray | None = None) -> np.ndarray | None:
    buf = np.zeros((3, 2, R), dtype=np.int64) if out is None else out
    for j, q in enumerate(vec):
        if _try_point_iv(backend, q, out=buf[j]) is None:
            return None
    return buf


def _try_constant_vec(backend: LimbBackend, vec: tuple) -> tuple[np.ndarray, ...] | None:
    try:
        return tuple(backend.constant_q(q) if q else backend._zero_jet for q in vec)
    except (OverflowError, DecimalOverflow):
        return None


def _fast_cross3(
    backend: LimbBackend,
    a: tuple[np.ndarray, ...],
    b: tuple[np.ndarray, ...],
    *,
    dll: Any = _UNSET,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    v4 = _v4_dll(backend, dll)
    if v4 is not None:
        a0, a1, a2 = a
        b0, b1, b2 = b
        if (
            a0.flags.c_contiguous and a1.flags.c_contiguous and a2.flags.c_contiguous
            and b0.flags.c_contiguous and b1.flags.c_contiguous and b2.flags.c_contiguous
        ):
            jp = MI.P(MI.AtlasJet80)
            o0, o1, o2 = new_owning_jet(), new_owning_jet(), new_owning_jet()
            st = v4.atlas_mi_cross3(
                a0.ctypes.data_as(jp), a1.ctypes.data_as(jp), a2.ctypes.data_as(jp),
                b0.ctypes.data_as(jp), b1.ctypes.data_as(jp), b2.ctypes.data_as(jp),
                o0.ctypes.data_as(jp), o1.ctypes.data_as(jp), o2.ctypes.data_as(jp),
            )
            if st == OK:
                return o0, o1, o2
            if st != FALLBACK:
                _native_status(st)
    return backend.cross3((a[0], a[1], a[2]), (b[0], b[1], b[2]))


_J3RouteError = _NUMBA_CACHE.RouteError
fallback_route_reason = _NUMBA_CACHE.fallback_route_reason


def _limb_interval_key(J: Any) -> tuple | None:
    """Separate key namespace inside G._ROTATION_TABLE for limb payloads."""
    ikey = T._interval_key(J)
    if ikey is None or ikey[0] != 'decimal':
        return None
    return ('decimal-limb', *ikey[1:])


def _py_to_rec(d: Decimal, out: np.ndarray) -> bool:
    s, digits, e = d.as_tuple()
    if type(e) is not int or len(digits) > PREC:
        return False
    cc = 0
    for dig in digits:
        cc = cc * 10 + dig
    out[0] = s
    out[1] = e
    for i in range(NL):
        out[2 + i] = cc % BASE
        cc //= BASE
    return True


def _py_from_rec(r: np.ndarray) -> Decimal:
    cc = 0
    for i in range(NL - 1, -1, -1):
        cc = cc * BASE + int(r[2 + i])
    return Decimal(('-' if int(r[0]) else '') + str(cc) + 'E' + str(int(r[1])))


def _py_rec_is_zero(r: np.ndarray) -> bool:
    for i in range(NL):
        if int(r[2 + i]) != 0:
            return False
    return True


def _py_rec_to_q(r: np.ndarray) -> Q:
    cc = 0
    for i in range(NL - 1, -1, -1):
        cc = cc * BASE + int(r[2 + i])
    if cc == 0:
        return Q(0)
    if int(r[0]):
        cc = -cc
    exp = int(r[1])
    if exp >= 0:
        return Q(cc * (10 ** exp))
    return Q(cc, 10 ** (-exp))


def _py_rec_cmp_q(r: np.ndarray, q: Q) -> int:
    """Exact comparison between 80-digit limb record ``r`` and Fraction ``q`` (-1, 0, 1)."""
    if _py_rec_is_zero(r):
        return 0 if q == 0 else (-1 if q > 0 else 1)
    r_neg = bool(int(r[0]))
    if q == 0:
        return -1 if r_neg else 1
    q_neg = q < 0
    if r_neg != q_neg:
        return -1 if r_neg else 1
    exp = int(r[1])
    # Guard against huge decimal exponents before computing 10**|exp|
    if exp > 4000 or exp < -4000:
        val = _py_from_rec(r)
        return -1 if val < q else (1 if val > q else 0)
    cc = 0
    for i in range(NL - 1, -1, -1):
        cc = cc * BASE + int(r[2 + i])
    if r_neg:
        cc = -cc
    num, den = q.numerator, q.denominator
    if exp >= 0:
        lhs = cc * (10 ** exp) * den
        rhs = num
    else:
        lhs = cc * den
        rhs = num * (10 ** (-exp))
    return -1 if lhs < rhs else (1 if lhs > rhs else 0)

class LimbBackend:
    """Unified limb kernel adapter supporting compiled_leaf_limbs or Decimal fallback.

    Expected optional attributes on ``compiled_leaf_limbs`` (all optional;
    any omitted op falls back to ``limbs.py`` or ``DecimalIntervals``):
      - Constants & conversions: ``R``, ``W``, ``N1``, ``OK``, ``OVERFLOW``, ``FALLBACK``,
        ``BRANCH``, ``work()``, ``to_rec(d, out)``, ``from_rec(r)``,
        ``jet_to_arr(jet, out)``, ``arr_to_jet(arr)``
      - Scalar interval ``(2, 11)`` / record ``(11,)`` ops:
        ``mul(a, b, floor, out, c)``, ``add(a, b, floor, out, c, t)``, ``cmp(a, b, wa, wb)``,
        ``add_interval``/``iv_add``, ``sub_interval``/``iv_sub``, ``neg_interval``/``iv_neg``,
        ``mul_interval``/``iv_mul``, ``div_interval``/``iv_div``, ``iv_sqrt``,
        ``q_to_limb_point_into``/``iv_point_q``, ``limb_hi_le_fraction``/``rec_le_q``
      - Jet ``(13, 2, 11)`` ops:
        ``jet_mul(a, b, out, ws, iws)``, ``jet_div(a, b, out, ws, iws)``,
        ``jet_sqrt(a, out, ws, iws)``, ``jet_add(a, b, out, ws)``,
        ``jet_sub(a, b, out, ws)``, ``jet_neg(a, out)``,
        ``jet_scale_pair``/``jet_scale_iv(a, iv, out, ws)``,
        ``rotated_limb_jets``/``jet_rotated(posed, omega, ws=...)``
    """

    def __init__(
        self,
        *,
        name: str = 'decimal-fallback',
        mod: Any = None,
        intervals: Any = None,
        hooks: dict[str, Callable[..., Any]] | None = None,
    ):
        self.name = name
        self.mod = mod
        self.I = T._Intervals() if intervals is None else intervals
        self.hooks = dict(hooks or {})
        self._BRANCH = int(getattr(mod, 'BRANCH', BRANCH)) if mod is not None else BRANCH

        # Preallocated workspace for limbs / Numba kernels (at least (16, 20) and (8, N1))
        if mod is not None and hasattr(mod, 'work'):
            ws_mod, iws_mod = mod.work()
            self.ws = ws_mod if ws_mod.shape[0] >= 16 and ws_mod.shape[1] >= 20 else np.zeros(
                (max(16, int(ws_mod.shape[0])), max(20, int(ws_mod.shape[1]))), dtype=np.int64
            )
            self.iws = iws_mod if iws_mod.shape[0] >= 8 and iws_mod.shape[1] >= N1 else np.zeros(
                (max(8, int(iws_mod.shape[0])), max(N1, int(iws_mod.shape[1]))), dtype=np.int64
            )
        else:
            self.ws = np.zeros((16, 20), dtype=np.int64)
            self.iws = np.zeros((8, N1), dtype=np.int64)
        self._cmp_wa = np.zeros(self.ws.shape[1], dtype=np.int64)
        self._cmp_wb = np.zeros(self.ws.shape[1], dtype=np.int64)

        # Bind base record conversions & primitives from module if present
        self._to_rec = self._resolve('to_rec', _py_to_rec)
        self._from_rec = self._resolve('from_rec', _py_from_rec)
        self._jet_to_arr = self._resolve('jet_to_arr', self._py_jet_to_arr)
        self._arr_to_jet = self._resolve('arr_to_jet', self._py_arr_to_jet)

        self._rec_mul = self._resolve('mul', None)
        self._rec_add = self._resolve('add', None)
        self._rec_cmp = self._resolve('cmp', None)
        self._rec_le_q = self._resolve_any(('rec_le_q', 'limb_hi_le_fraction'), None)

        self._iv_add = self._resolve_any(('iv_add', 'add_interval'), None)
        self._iv_sub = self._resolve_any(('iv_sub', 'sub_interval'), None)
        self._iv_neg = self._resolve_any(('iv_neg', 'neg_interval'), None)
        self._iv_mul = self._resolve_any(('iv_mul', 'mul_interval'), None)
        self._iv_div = self._resolve_any(('iv_div', 'div_interval'), None)
        self._iv_sqrt = self._resolve('iv_sqrt', None)
        self._iv_point_q = self._resolve_any(('iv_point_q', 'q_to_limb_point_into'), None)

        self._jet_mul = self._resolve('jet_mul', None)
        self._jet_div = self._resolve('jet_div', None)
        self._jet_sqrt = self._resolve('jet_sqrt', None)
        self._jet_add = self._resolve('jet_add', None)
        self._jet_sub = self._resolve('jet_sub', None)
        self._jet_neg = self._resolve('jet_neg', None)
        self._jet_scale_iv = self._resolve_any(('jet_scale_iv', 'jet_scale_pair'), None)
        self._rotated_limb_jets = self._resolve_any(('rotated_limb_jets', 'jet_rotated'), None)

        # Small Q -> (2, 11) cache for common exact rationals (0, 1, -1, 1/k, 2, 1/6, 1/3, ...)
        self._q_iv_cache: dict[Q, np.ndarray] = {}
        self._one_iv = self.point_q(Q(1))
        self._zero_iv = self.point_q(Q(0))
        self._zero_jet = new_owning_jet()
        self._one_jet = self.constant_q(Q(1))

    def _resolve(self, attr: str, default: Any) -> Any:
        if attr in self.hooks:
            return self.hooks[attr]
        if self.mod is not None and hasattr(self.mod, attr):
            return getattr(self.mod, attr)
        return default

    def _resolve_any(self, attrs: tuple[str, ...], default: Any) -> Any:
        for attr in attrs:
            if attr in self.hooks:
                return self.hooks[attr]
        for attr in attrs:
            if self.mod is not None and hasattr(self.mod, attr):
                return getattr(self.mod, attr)
        return default


    @classmethod
    def from_module(cls, mod: Any, *, name: str | None = None, hooks: dict[str, Callable[..., Any]] | None = None) -> 'LimbBackend':
        return cls(name=name or getattr(mod, '__name__', 'custom-limbs'), mod=mod, hooks=hooks)

    @classmethod
    def decimal_fallback(cls, *, hooks: dict[str, Callable[..., Any]] | None = None) -> 'LimbBackend':
        return cls(name='decimal-fallback', mod=None, hooks=hooks)

    # --- Conversions ---

    def _py_jet_to_arr(self, jet: tuple, out: np.ndarray) -> bool:
        for k in range(N1):
            for e in range(2):
                if not self._to_rec(jet[k][e], out[k, e]):
                    return False
        return True

    def _py_arr_to_jet(self, arr: np.ndarray) -> tuple:
        return tuple((self._from_rec(arr[k, 0]), self._from_rec(arr[k, 1])) for k in range(N1))

    def to_rec(self, d: Decimal, out: np.ndarray) -> bool:
        return bool(self._to_rec(d, out))

    def from_rec(self, r: np.ndarray) -> Decimal:
        return self._from_rec(r)

    def jet_to_arr(self, jet: tuple, out: np.ndarray | None = None) -> np.ndarray | None:
        buf = new_owning_jet() if out is None else out
        if not self._jet_to_arr(jet, buf):
            return None
        return buf

    def require_jet_arr(self, jet: tuple) -> np.ndarray:
        arr = self.jet_to_arr(jet)
        if arr is None:
            raise OverflowError('Decimal jet exceeds 80-digit limb capacity')
        return arr

    def arr_to_jet(self, arr: np.ndarray) -> tuple:
        return self._arr_to_jet(arr)

    def rec_to_q(self, r: np.ndarray) -> Q:
        return _py_rec_to_q(r)

    def arr_to_q_tuple(self, arr: np.ndarray) -> tuple[Q, ...]:
        return tuple(_py_rec_to_q(arr[k, e]) for k in range(N1) for e in range(2))

    def point_q(self, q: int | Q, out: np.ndarray | None = None) -> np.ndarray:
        qf = q if type(q) is Q else Q(q)
        cached = self._q_iv_cache.get(qf)
        if cached is not None:
            if out is None:
                return cached
            np.copyto(out, cached)
            return out
        buf = np.zeros((2, R), dtype=np.int64) if out is None else out
        ok = False
        if self._iv_point_q is not None:
            ok = self._iv_point_q(qf, buf) == OK
        if not ok:
            lo, hi = self.I.point(qf)
            if not (self._to_rec(lo, buf[0]) and self._to_rec(hi, buf[1])):
                raise OverflowError(f'Fraction {qf!r} cannot be represented in 80-digit limb bounds')
        if out is None and len(self._q_iv_cache) < 4096:
            owned = np.empty((2, R), dtype=np.int64)
            np.copyto(owned, buf)
            self._q_iv_cache[qf] = owned
            return owned
        return buf

    # --- Predicates & comparisons ---

    def rec_is_zero(self, r: np.ndarray) -> bool:
        return _py_rec_is_zero(r)

    def rec_cmp(self, a: np.ndarray, b: np.ndarray) -> int:
        if self._rec_cmp is not None:
            return int(self._rec_cmp(a, b, self._cmp_wa, self._cmp_wb))
        da, db = self._from_rec(a), self._from_rec(b)
        return -1 if da < db else (1 if da > db else 0)

    def rec_sgn(self, r: np.ndarray) -> int:
        if _py_rec_is_zero(r):
            return 0
        return -1 if int(r[0]) else 1

    def rec_le_q(self, r: np.ndarray, q: Q) -> bool:
        if self._rec_le_q is not None:
            return bool(self._rec_le_q(r, q))
        return _py_rec_cmp_q(r, q) <= 0

    def iv_is_zero(self, iv: np.ndarray) -> bool:
        return _py_rec_is_zero(iv[0]) and _py_rec_is_zero(iv[1])

    def iv_equal(self, a: np.ndarray, b: np.ndarray) -> bool:
        return self.rec_cmp(a[0], b[0]) == 0 and self.rec_cmp(a[1], b[1]) == 0

    def iv_sgn_pair(self, iv: np.ndarray) -> tuple[int, int]:
        return self.rec_sgn(iv[0]), self.rec_sgn(iv[1])

    def iv_is_pos(self, iv: np.ndarray) -> bool:
        return not _py_rec_is_zero(iv[0]) and int(iv[0, 0]) == 0

    def iv_is_neg(self, iv: np.ndarray) -> bool:
        return not _py_rec_is_zero(iv[1]) and int(iv[1, 0]) == 1

    def iv_straddles_zero(self, iv: np.ndarray) -> bool:
        s0, s1 = self.iv_sgn_pair(iv)
        return s0 <= 0 <= s1

    def rec_min(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        src = b if self.rec_cmp(b, a) < 0 else a
        np.copyto(out, src)

    def rec_max(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        src = b if self.rec_cmp(b, a) > 0 else a
        np.copyto(out, src)

    def iv_intersect(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        self.rec_max(a[0], b[0], out[0])
        self.rec_min(a[1], b[1], out[1])

    def jet_is_zero(self, a: np.ndarray) -> bool:
        for k in range(N1):
            if not (_py_rec_is_zero(a[k, 0]) and _py_rec_is_zero(a[k, 1])):
                return False
        return True

    def jet_equal(self, a: np.ndarray, b: np.ndarray) -> bool:
        for k in range(N1):
            if self.rec_cmp(a[k, 0], b[k, 0]) != 0 or self.rec_cmp(a[k, 1], b[k, 1]) != 0:
                return False
        return True

    # --- Scalar interval (2, 11) operations with Decimal exact parity fallback ---

    def _iv_dec_fallback(self, op: Callable[[tuple, tuple], tuple], a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        da = (self._from_rec(a[0]), self._from_rec(a[1]))
        db = (self._from_rec(b[0]), self._from_rec(b[1]))
        res = op(da, db)
        if not (self._to_rec(res[0], out[0]) and self._to_rec(res[1], out[1])):
            raise OverflowError(f'Decimal interval {res!r} exceeds 80-digit limb capacity')

    def iv_neg(self, a: np.ndarray, out: np.ndarray) -> None:
        if self._iv_neg is not None:
            src = a.copy() if out is a else a
            self._iv_neg(src, out)
            return
        # Match DecimalIntervals.neg(a) = (a[1].copy_negate(), a[0].copy_negate()).
        if a is out:
            tmp0 = a[0].copy()
            np.copyto(out[0], a[1])
            np.copyto(out[1], tmp0)
        else:
            np.copyto(out[0], a[1])
            np.copyto(out[1], a[0])
        out[0, 0] ^= 1
        out[1, 0] ^= 1

    def iv_add(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        if self._iv_add is not None:
            st = self._iv_add(a, b, out, self.ws)
            if st == OK:
                return
        elif self._rec_add is not None:
            c, t = self.ws[0], self.ws[1]
            # Handle potential aliasing with out
            a0, a1 = (a[0].copy(), a[1].copy()) if out is a else (a[0], a[1])
            b0, b1 = (b[0].copy(), b[1].copy()) if out is b else (b[0], b[1])
            st0 = self._rec_add(a0, b0, True, out[0], c, t)
            if st0 == OK:
                st1 = self._rec_add(a1, b1, False, out[1], c, t)
                if st1 == OK:
                    return
        self._iv_dec_fallback(self.I.add, a, b, out)

    def iv_sub(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        if self._iv_sub is not None:
            st = self._iv_sub(a, b, out, self.ws)
            if st == OK:
                return
        elif self._rec_add is not None:
            neg_b = self.ws[4:6, :R]
            self.iv_neg(b, neg_b)
            a0, a1 = (a[0].copy(), a[1].copy()) if out is a else (a[0], a[1])
            c, t = self.ws[0], self.ws[1]
            if self._rec_add(a0, neg_b[0], True, out[0], c, t) == OK and self._rec_add(a1, neg_b[1], False, out[1], c, t) == OK:
                return
        self._iv_dec_fallback(self.I.sub, a, b, out)

    def _iv_mul_via_rec(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> int:
        mul_fn, cmp_fn = self._rec_mul, self._rec_cmp
        c, wa, wb = self.ws[0], self.ws[2], self.ws[3]
        p0, p1, tmp = self.ws[4, :R], self.ws[5, :R], self.ws[6, :R]
        za0, za1 = _py_rec_is_zero(a[0]), _py_rec_is_zero(a[1])
        zb0, zb1 = _py_rec_is_zero(b[0]), _py_rec_is_zero(b[1])
        pt_a = cmp_fn(a[0], a[1], wa, wb) == 0
        pt_b = cmp_fn(b[0], b[1], wa, wb) == 0
        if pt_a and pt_b:
            s = mul_fn(a[0], b[0], True, p0, c)
            if s:
                return s
            s = mul_fn(a[0], b[0], False, p1, c)
            if s:
                return s
        elif za0 or za1 or zb0 or zb1:
            s = mul_fn(a[0], b[0], True, p0, c)
            if s:
                return s
            for i, j in ((0, 1), (1, 0), (1, 1)):
                s = mul_fn(a[i], b[j], True, tmp, c)
                if s:
                    return s
                if cmp_fn(tmp, p0, wa, wb) < 0:
                    np.copyto(p0, tmp)
            s = mul_fn(a[0], b[0], False, p1, c)
            if s:
                return s
            for i, j in ((0, 1), (1, 0), (1, 1)):
                s = mul_fn(a[i], b[j], False, tmp, c)
                if s:
                    return s
                if cmp_fn(tmp, p1, wa, wb) > 0:
                    np.copyto(p1, tmp)
        else:
            ca = 1 if int(a[0, 0]) == 0 else (2 if int(a[1, 0]) == 1 else 3)
            cb = 1 if int(b[0, 0]) == 0 else (2 if int(b[1, 0]) == 1 else 3)
            if ca == 3 and cb == 3:
                s = mul_fn(a[0], b[1], True, p0, c)
                if s:
                    return s
                s = mul_fn(a[1], b[0], True, tmp, c)
                if s:
                    return s
                if cmp_fn(tmp, p0, wa, wb) < 0:
                    np.copyto(p0, tmp)
                s = mul_fn(a[0], b[0], False, p1, c)
                if s:
                    return s
                s = mul_fn(a[1], b[1], False, tmp, c)
                if s:
                    return s
                if cmp_fn(tmp, p1, wa, wb) > 0:
                    np.copyto(p1, tmp)
            else:
                corners = {
                    (1, 1): (0, 0, 1, 1), (1, 2): (1, 0, 0, 1), (1, 3): (1, 0, 1, 1),
                    (2, 1): (0, 1, 1, 0), (2, 2): (1, 1, 0, 0), (2, 3): (0, 1, 0, 0),
                    (3, 1): (0, 1, 1, 1), (3, 2): (1, 0, 0, 0),
                }
                li, lj, hi, hj = corners[ca, cb]
                s = mul_fn(a[li], b[lj], True, p0, c)
                if s:
                    return s
                s = mul_fn(a[hi], b[hj], False, p1, c)
                if s:
                    return s
        np.copyto(out[0], p0)
        np.copyto(out[1], p1)
        return OK

    def iv_mul(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        if self._iv_mul is not None:
            if self._iv_mul(a, b, out, self.ws) == OK:
                return
        elif self._rec_mul is not None and self._rec_cmp is not None:
            if self._iv_mul_via_rec(a, b, out) == OK:
                return
        self._iv_dec_fallback(self.I.mul, a, b, out)

    def iv_div(self, a: np.ndarray, b: np.ndarray, out: np.ndarray) -> None:
        if self.iv_straddles_zero(b):
            raise _Branch()
        if self._iv_div is not None:
            st = self._iv_div(a, b, out, self.ws)
            if st == OK:
                return
            if st == self._BRANCH:
                raise _Branch()
        self._iv_dec_fallback(self.I.div, a, b, out)

    def iv_sqrt(self, a: np.ndarray, out: np.ndarray) -> None:
        if not self.iv_is_pos(a):
            raise _Branch()
        if self._iv_sqrt is not None:
            st = self._iv_sqrt(a, out, self.ws)
            if st == OK:
                return
        da = (self._from_rec(a[0]), self._from_rec(a[1]))
        res = self.I.sqrt(da)
        if not (self._to_rec(res[0], out[0]) and self._to_rec(res[1], out[1])):
            raise OverflowError(f'Decimal sqrt {res!r} exceeds 80-digit limb capacity')

    # --- Jet (13, 2, 11) operations ---

    def jet_constant_iv(self, iv: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = new_owning_jet() if out is None else out
        buf.fill(0)
        np.copyto(buf[0], iv)
        return buf

    def constant_q(self, q: int | Q, out: np.ndarray | None = None) -> np.ndarray:
        buf = new_owning_jet() if out is None else out
        buf.fill(0)
        self.point_q(q, buf[0])
        return buf

    def jet_neg(self, a: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = new_owning_jet() if out is None else out
        if self._jet_neg is not None:
            src = a.copy() if buf is a else a
            self._jet_neg(src, buf)
            return buf
        if buf is not a:
            np.copyto(buf[:, 0], a[:, 1])
            np.copyto(buf[:, 1], a[:, 0])
        else:
            tmp = a[:, 0].copy()
            np.copyto(buf[:, 0], a[:, 1])
            np.copyto(buf[:, 1], tmp)
        buf[:, :, 0] ^= 1
        return buf

    def jet_add(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if self.jet_is_zero(a):
            if out is None:
                return b
            np.copyto(out, b)
            return out
        if self.jet_is_zero(b):
            if out is None:
                return a
            np.copyto(out, a)
            return out
        buf = new_owning_jet() if out is None else out
        if self._jet_add is not None and self._jet_add(a, b, buf, self.ws) == OK:
            return buf
        for k in range(N1):
            self.iv_add(a[k], b[k], buf[k])
        return buf

    def jet_sub(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        # Match _arithmetic_sub: self.add(a, self.neg(b)) / jet_sub
        if self.jet_is_zero(a):
            return self.jet_neg(b, out=out)
        if self.jet_is_zero(b):
            if out is None:
                return a
            np.copyto(out, a)
            return out
        buf = new_owning_jet() if out is None else out
        if self._jet_sub is not None and self._jet_sub(a, b, buf, self.ws) == OK:
            return buf
        neg_b = self.jet_neg(b)
        return self.jet_add(a, neg_b, out=buf)

    def jet_scale_iv(self, a: np.ndarray, iv_factor: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if self.iv_is_zero(iv_factor):
            if out is None:
                return new_owning_jet()
            out.fill(0)
            return out
        if self.iv_equal(iv_factor, self._one_iv):
            if out is None:
                return a
            np.copyto(out, a)
            return out
        buf = new_owning_jet() if out is None else out
        if self._jet_scale_iv is not None and self._jet_scale_iv(a, iv_factor, buf, self.ws) == OK:
            return buf
        for k in range(N1):
            self.iv_mul(a[k], iv_factor, buf[k])
        return buf

    def jet_scale_q(self, a: np.ndarray, q: int | Q, out: np.ndarray | None = None) -> np.ndarray:
        if not q:
            if out is None:
                return new_owning_jet()
            out.fill(0)
            return out
        if q == 1:
            if out is None:
                return a
            np.copyto(out, a)
            return out
        iv = self.point_q(q)
        return self.jet_scale_iv(a, iv, out=out)

    def jet_mul(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if self.jet_is_zero(a) or self.jet_is_zero(b):
            if out is None:
                return new_owning_jet()
            out.fill(0)
            return out
        buf = new_owning_jet() if out is None else out
        if self._jet_mul is not None:
            # Handle potential aliasing with buf
            aa = a.copy() if buf is a else a
            bb = b.copy() if buf is b else b
            if self._jet_mul(aa, bb, buf, self.ws, self.iws) == OK:
                return buf
        # Decimal fallback for OVERFLOW / FALLBACK or no compiled jet_mul
        da = self.arr_to_jet(a)
        db = self.arr_to_jet(b)
        J_tmp = T._Jets(self.I)
        dres = J_tmp.mul(da, db)
        if not self._jet_to_arr(dres, buf):
            raise OverflowError('Decimal jet_mul result exceeds 80-digit limb capacity')
        return buf

    def jet_div(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if self.iv_straddles_zero(b[0]):
            raise _Branch()
        buf = new_owning_jet() if out is None else out
        if self._jet_div is not None:
            aa = a.copy() if buf is a else a
            bb = b.copy() if buf is b else b
            st = self._jet_div(aa, bb, buf, self.ws, self.iws)
            if st == OK:
                return buf
            if st == self._BRANCH:
                raise _Branch()
        # Compute via _gpy_div-equivalent recurrence using iv_mul/iv_add/iv_sub/iv_div
        aa = a.copy() if buf is a else a
        bb = b.copy() if buf is b else b
        prod = np.zeros((2, R), dtype=np.int64)
        tail = np.zeros((2, R), dtype=np.int64)
        diff = np.zeros((2, R), dtype=np.int64)
        for k in range(N1):
            tail.fill(0)
            for i in range(1, k + 1):
                self.iv_mul(bb[i], buf[k - i], prod)
                self.iv_add(tail, prod, tail)
            self.iv_sub(aa[k], tail, diff)
            self.iv_div(diff, bb[0], buf[k])
        return buf

    def jet_sqrt(self, a: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if self.jet_is_zero(a):
            if out is None:
                return new_owning_jet()
            out.fill(0)
            return out
        if not self.iv_is_pos(a[0]):
            raise _Branch()
        buf = new_owning_jet() if out is None else out
        if self._jet_sqrt is not None:
            aa = a.copy() if buf is a else a
            st = self._jet_sqrt(aa, buf, self.ws, self.iws)
            if st == OK:
                return buf
            if st == self._BRANCH:
                raise _Branch()
        aa = a.copy() if buf is a else a
        buf.fill(0)
        self.iv_sqrt(aa[0], buf[0])
        two_iv = self.point_q(2)
        denom = np.zeros((2, R), dtype=np.int64)
        self.iv_mul(two_iv, buf[0], denom)
        tail = np.zeros((2, R), dtype=np.int64)
        prod = np.zeros((2, R), dtype=np.int64)
        diff = np.zeros((2, R), dtype=np.int64)
        for k in range(1, N1):
            tail.fill(0)
            for i in range(1, k):
                self.iv_mul(buf[i], buf[k - i], prod)
                self.iv_add(tail, prod, tail)
            self.iv_sub(aa[k], tail, diff)
            self.iv_div(diff, denom, buf[k])
        return buf

    def jet_intersect(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = new_owning_jet() if out is None else out
        for k in range(N1):
            self.iv_intersect(a[k], b[k], buf[k])
        return buf

    def dot2(self, a: tuple[np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
        return self.jet_add(self.jet_mul(a[0], b[0]), self.jet_mul(a[1], b[1]))

    def dot3(self, a: tuple[np.ndarray, np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray, np.ndarray]) -> np.ndarray:
        val = new_owning_jet()
        for x, y in zip(a, b, strict=True):
            val = self.jet_add(val, self.jet_mul(x, y))
        return val

    def cross3(
        self,
        a: tuple[np.ndarray, np.ndarray, np.ndarray],
        b: tuple[np.ndarray, np.ndarray, np.ndarray],
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        return tuple(
            self.jet_sub(
                self.jet_mul(a[(j + 1) % 3], b[(j + 2) % 3]),
                self.jet_mul(a[(j + 2) % 3], b[(j + 1) % 3]),
            )
            for j in range(3)
        )

class _CutPrep:
    __slots__ = (
        'ckey', 'edge_rays', 'fixed_normal_jets', 'fixed_offset', 'kind',
        'moving_cut_slot', 'path', 'path_any_theta', 'path_omega_iv',
        'path_theta_key', 'path_vec', 'snap_at', 'snap_inner', 'snap_omega',
        'snap_omega_iv', 'snap_rot_key',
    )

    def __init__(self, backend: LimbBackend, constraint: dict[str, Any]):
        self.kind = kind = constraint['kind']
        self.path = D._rigid_plane_path(constraint)
        ckey: tuple[Any, ...] = T._constraint_key(constraint)
        self.ckey = ckey
        self.moving_cut_slot: int | None = None
        self.path_vec = self.path_any_theta = self.path_omega_iv = None
        self.path_theta_key: tuple[Any, ...] | None = None
        self.fixed_normal_jets = self.fixed_offset = None
        self.snap_at = self.snap_inner = self.snap_omega = self.snap_omega_iv = None
        self.snap_rot_key: tuple[Any, ...] | None = None
        self.edge_rays = None
        if self.path is not None:
            normal, theta, omega = self.path
            self.path_vec = tuple((q, q) for q in normal)
            self.path_any_theta = any(theta)
            if self.path_any_theta:
                self.path_theta_key = (self.path_vec, theta, _Q1, _Q1, T.POSE_LEVEL)
            self.path_omega_iv = _try_vec_iv(backend, omega)
        if kind == 'fixed-plane':
            self.fixed_normal_jets = _try_constant_vec(backend, D._load_vec(constraint['normal']))
            self.fixed_offset = W._decode(constraint['offset'])
        elif kind == 'snapshot-rotated':
            self.snap_at = snap_at = ckey[1]
            self.snap_inner = constraint['constraint']
            self.snap_omega = ckey[2]
            self.snap_omega_iv = _try_vec_iv(backend, self.snap_omega)
            inner_key = ckey[3]
            if self.path is None and inner_key[0] == 1:
                inner_norm, inner_omega = inner_key[1:3]
                self.snap_rot_key = (tuple((q, q) for q in inner_norm), inner_omega, snap_at, snap_at, T.POSE_LEVEL)
        elif kind == 'moving-ray-edge':
            prepared = []
            for ray in constraint['rays']:
                vec_q = D._load_vec(ray['direction'])
                omega_ray = D._load_vec(ray['angular_velocity_rad_s'])
                hist = D._history(ray.get('prior_rotations', ()))
                prepared.append((tuple((q, q) for q in vec_q), hist, omega_ray, _try_vec_iv(backend, omega_ray)))
            self.edge_rays = tuple(prepared)


class _ChartPrep:
    __slots__ = (
        'a_const', 'dot_values', 'jc_const_slot', 'orig_dot', 'orig_dot_iv',
        'orig_vec', 'other_dot', 'other_vec', 'outward_iv', 'outward_mode',
        'r1', 'r1_omega_iv', 'r2', 'r2_omega_iv', 'rel_a_iv', 'rel_a_q',
        'rel_b_iv', 'rel_b_q',
    )

    def __init__(self, backend: LimbBackend, first, second, omega, outward_sign):
        self.r1 = D._ray_key(first)
        self.r2 = D._ray_key(second)
        self.dot_values = (*self.r1[0], *self.r2[0], *self.r1[1], *self.r2[1])
        self.orig_vec = orig_vec = self.r1[0]
        self.other_vec = other_vec = self.r2[0]
        self.orig_dot = orig_dot = O._dot(orig_vec, orig_vec)
        self.other_dot = O._dot(other_vec, other_vec)
        self.orig_dot_iv = _try_point_iv(backend, orig_dot)
        self.r1_omega_iv = _try_vec_iv(backend, self.r1[1])
        self.r2_omega_iv = _try_vec_iv(backend, self.r2[1])
        self.rel_a_q = tuple(Q(x) - y for x, y in zip(omega, self.r1[1], strict=True))
        self.rel_b_q = tuple(Q(x) - y for x, y in zip(omega, self.r2[1], strict=True))
        self.rel_a_iv = _try_vec_iv(backend, self.rel_a_q)
        self.rel_b_iv = _try_vec_iv(backend, self.rel_b_q)
        outward_q = Q(outward_sign)
        if outward_q == 0:
            self.outward_mode, self.outward_iv = MI.CHART_OUTWARD_ZERO, None
        elif outward_q == 1:
            self.outward_mode, self.outward_iv = MI.CHART_OUTWARD_POS_ONE, None
        elif outward_q == -1:
            self.outward_mode, self.outward_iv = MI.CHART_OUTWARD_NEG_ONE, None
        else:
            self.outward_mode = MI.CHART_OUTWARD_IV
            self.outward_iv = _try_point_iv(backend, outward_q)
        self.a_const: np.ndarray | None = None
        self.jc_const_slot: tuple[Any, np.ndarray, np.ndarray, np.ndarray] | None = None

    def match_jc_slot(self, invariant_dot: Any) -> tuple[Any, np.ndarray, np.ndarray, np.ndarray] | None:
        slot = self.jc_const_slot
        return slot if (invariant_dot is not None and slot is not None and invariant_dot == slot[0]) else None


def _limb_rotated_from_posed(backend: LimbBackend, posed, omega):
    if backend._rotated_limb_jets is not None:
        st, fast_cols = backend._rotated_limb_jets(posed, omega, ws=backend.ws)
        if st == OK and fast_cols is not None:
            return fast_cols
    cols = (new_owning_jet(), new_owning_jet(), new_owning_jet())
    for j, (lo, hi) in enumerate(posed):
        lo_iv = backend.point_q(lo)
        hi_iv = backend.point_q(hi)
        np.copyto(cols[j][0, 0], lo_iv[0])
        np.copyto(cols[j][0, 1], hi_iv[1])

    rates = tuple(backend.point_q(w) for w in omega)
    tmp_p1 = np.zeros((2, R), dtype=np.int64)
    tmp_p2 = np.zeros((2, R), dtype=np.int64)
    tmp_deriv = np.zeros((2, R), dtype=np.int64)
    for k in range(1, N1):
        inv_k = backend.point_q(Q(1, k))
        for j in range(3):
            prev1 = cols[(j + 2) % 3][k - 1]
            prev2 = cols[(j + 1) % 3][k - 1]
            backend.iv_mul(rates[(j + 1) % 3], prev1, tmp_p1)
            backend.iv_mul(rates[(j + 2) % 3], prev2, tmp_p2)
            backend.iv_sub(tmp_p1, tmp_p2, tmp_deriv)
            backend.iv_mul(tmp_deriv, inv_k, cols[j][k])
    return cols


def _limb_rotated(
    backend: LimbBackend,
    vector,
    omega,
    bounds,
    J,
    arena,
    *,
    ikey=_UNSET,
    rates_iv=None,
    dll=_UNSET,
    use_table: bool = True,
):
    """Exact limb counterpart of moving_face_moments._rotated, caching 3 owning (13, 2, 11) arrays in G._ROTATION_TABLE['b']."""
    posed = D._rotation_boxes(vector, omega, *bounds, T.POSE_LEVEL, arena)
    return _limb_rotated_posed(
        backend, posed, omega, J, ikey=ikey, rates_iv=rates_iv, dll=dll, use_table=use_table
    )


def _limb_rotated_posed(
    backend: LimbBackend,
    posed,
    omega,
    J,
    *,
    ikey=_UNSET,
    rates_iv=None,
    dll=_UNSET,
    use_table: bool = True,
):
    key = None
    if use_table:
        local_hoist = (
            (type(J.I) is T._Intervals or type(J.I) is T._RationalIntervals)
            and type(omega) is tuple and len(omega) == 3 and all(type(w) is Q for w in omega)
        )
        resolved_ikey = (_limb_interval_key(J) if ikey is _UNSET else ikey) if local_hoist else None
        key = (posed, omega, ORDER, resolved_ikey) if resolved_ikey is not None else None
        if key is not None:
            entry = D._ROTATION_TABLE.get('b', key)
            if entry is not None:
                return entry

    cols = None
    v4 = _v4_dll(backend, dll)
    if v4 is not None and isinstance(backend, FastLimbBackend):
        posed_arr = backend._rot_posed_buf
        posed_ok = all(_try_pair_iv(backend, lo, hi, posed_arr[j]) for j, (lo, hi) in enumerate(posed))
        rates_arr = rates_iv if rates_iv is not None else (_try_vec_iv(backend, omega, out=backend._rot_rates_buf) if posed_ok else None)
        if posed_ok and rates_arr is not None:
            ivp = MI.P(MI.AtlasDecIv80)
            jp = MI.P(MI.AtlasJet80)
            c0, c1, c2 = new_owning_jet(), new_owning_jet(), new_owning_jet()
            st = v4.atlas_mi_rotated_jets(
                posed_arr.ctypes.data_as(ivp),
                rates_arr.ctypes.data_as(ivp),
                c0.ctypes.data_as(jp),
                c1.ctypes.data_as(jp),
                c2.ctypes.data_as(jp),
            )
            if st == OK:
                cols = (c0, c1, c2)
            elif st != FALLBACK:
                _native_status(st)

    if cols is None:
        cols = _limb_rotated_from_posed(backend, posed, omega)

    if key is not None:
        D._ROTATION_TABLE.put('b', key, cols)
    return cols


def _limb_ray_posed(ray, bounds, arena, *, rot_calls=None, preposed=None):
    if preposed is not None:
        (vector, omega_ray, prior_charges, prior_rot_calls), replay = preposed
        if replay and prior_charges:
            D._replay(arena, prior_charges)
        if rot_calls is not None and prior_rot_calls:
            rot_calls.extend(prior_rot_calls)
    else:
        vector = tuple((q, q) for q in D._load_vec(ray['direction']))
        for omega, duration in D._history(ray.get('prior_rotations', ())):
            if rot_calls is not None:
                rot_calls.append((vector, omega, duration, duration, T.POSE_LEVEL))
            vector = D._rotation_boxes(vector, omega, duration, duration, T.POSE_LEVEL, arena)
        omega_ray = D._load_vec(ray['angular_velocity_rad_s'])
    if rot_calls is not None:
        rot_calls.append((vector, omega_ray, bounds[0], bounds[1], T.POSE_LEVEL))
    return D._rotation_boxes(vector, omega_ray, bounds[0], bounds[1], T.POSE_LEVEL, arena), omega_ray


def _limb_ray(backend: LimbBackend, ray, bounds, J, arena, *, rot_calls=None, preposed=None, ikey=_UNSET, dll=_UNSET, use_table: bool = True):
    posed, omega_ray = _limb_ray_posed(ray, bounds, arena, rot_calls=rot_calls, preposed=preposed)
    return _limb_rotated_posed(backend, posed, omega_ray, J, ikey=ikey, dll=dll, use_table=use_table)


def _limb_normal(
    backend: LimbBackend,
    constraint,
    bounds,
    J,
    arena,
    *,
    path=T._undecoded_path,
    preposed_rays=None,
    ikey=_UNSET,
    ckey=_UNSET,
    prep: _CutPrep | None = None,
    dll=_UNSET,
    use_table: bool = True,
):
    """Exact limb counterpart of moving_face_moments._normal, caching 3 owning (13, 2, 11) arrays in G._ROTATION_TABLE['normal']."""
    kind = prep.kind if prep is not None else constraint['kind']
    resolved_path = (prep.path if prep is not None else D._rigid_plane_path(constraint)) if path is T._undecoded_path else path
    resolved_ikey = (_limb_interval_key(J) if ikey is _UNSET else ikey) if use_table else None
    cache_kind = (
        use_table
        and kind != 'fixed-plane'
        and resolved_ikey is not None
        and (resolved_path is not None or kind == 'moving-ray-edge')
        and type(bounds) is tuple and len(bounds) == 2
        and type(bounds[0]) is Q and type(bounds[1]) is Q
        and kind in ('rotated-normal', 'snapshot-rotated', 'moving-ray-edge')
    )
    resolved_ckey = (prep.ckey if prep is not None else T._constraint_key(constraint)) if (cache_kind and ckey is _UNSET) else ckey
    key = (resolved_ckey, resolved_path, bounds, ORDER, resolved_ikey) if cache_kind else None
    if key is not None:
        hit = D._ROTATION_TABLE.get('normal', key)
        if hit is not None:
            result, rot_calls = hit
            for vector, omega, a, b, level in rot_calls:
                D._rotation_boxes(vector, omega, a, b, level, arena)
            return result
    if resolved_path is not None:
        normal, theta, omega = resolved_path
        vector = prep.path_vec if (prep is not None and prep.path_vec is not None) else tuple((q, q) for q in normal)
        any_theta = prep.path_any_theta if prep is not None else any(theta)
        rot_calls = [] if key is not None else None
        if any_theta:
            if rot_calls is not None:
                rot_calls.append((vector, theta, Q(1), Q(1), T.POSE_LEVEL))
            vector = D._rotation_boxes(vector, theta, Q(1), Q(1), T.POSE_LEVEL, arena)
        if rot_calls is not None:
            rot_calls.append((vector, omega, bounds[0], bounds[1], T.POSE_LEVEL))
        rates_iv = prep.path_omega_iv if prep is not None else None
        result = _limb_rotated(
            backend, vector, omega, bounds, J, arena,
            ikey=resolved_ikey, rates_iv=rates_iv, dll=dll, use_table=use_table,
        ), Q(0)
        if key is not None and rot_calls is not None:
            D._ROTATION_TABLE.put('normal', key, (result, tuple(rot_calls)))
        return result
    if kind == 'fixed-plane':
        if prep is not None and prep.fixed_normal_jets is not None:
            return prep.fixed_normal_jets, prep.fixed_offset
        return tuple(backend.constant_q(q) for q in D._load_vec(constraint['normal'])), (
            prep.fixed_offset if prep is not None else W._decode(constraint['offset'])
        )
    if kind == 'snapshot-rotated':
        at = prep.snap_at if prep is not None else W._decode(constraint['snapshot_offset_s'])
        inner = prep.snap_inner if prep is not None else constraint['constraint']
        snap_omega = prep.snap_omega if prep is not None else D._load_vec(constraint['angular_velocity_rad_s'])
        rates_iv = prep.snap_omega_iv if prep is not None else None
        vector, offset = D._constraint_boxes(inner, at, at, T.POSE_LEVEL, arena)
        return _limb_rotated(
            backend, vector, snap_omega, bounds, J, arena,
            ikey=resolved_ikey, rates_iv=rates_iv, dll=dll, use_table=use_table,
        ), offset
    if kind == 'moving-ray-edge':
        rays = []
        rot_calls = [] if key is not None else None
        for index, ray in enumerate(constraint['rays']):
            rates_iv = None
            if preposed_rays is not None:
                (vector, omega_ray, prior_charges, prior_rot_calls), replay = preposed_rays(index)
                if replay and prior_charges:
                    D._replay(arena, prior_charges)
                if rot_calls is not None and prior_rot_calls:
                    rot_calls.extend(prior_rot_calls)
            elif prep is not None and prep.edge_rays is not None:
                vector, hist, omega_ray, rates_iv = prep.edge_rays[index]
                for w, dt in hist:
                    if rot_calls is not None:
                        rot_calls.append((vector, w, dt, dt, T.POSE_LEVEL))
                    vector = D._rotation_boxes(vector, w, dt, dt, T.POSE_LEVEL, arena)
            else:
                vector = tuple((q, q) for q in D._load_vec(ray['direction']))
                for w, dt in D._history(ray.get('prior_rotations', ())):
                    if rot_calls is not None:
                        rot_calls.append((vector, w, dt, dt, T.POSE_LEVEL))
                    vector = D._rotation_boxes(vector, w, dt, dt, T.POSE_LEVEL, arena)
                omega_ray = D._load_vec(ray['angular_velocity_rad_s'])
            if rot_calls is not None:
                rot_calls.append((vector, omega_ray, bounds[0], bounds[1], T.POSE_LEVEL))
            rays.append(_limb_rotated(
                backend, vector, omega_ray, bounds, J, arena,
                ikey=resolved_ikey, rates_iv=rates_iv, dll=dll, use_table=use_table,
            ))
        result = _fast_cross3(backend, rays[0], rays[1], dll=dll), Q(0)
        if key is not None and rot_calls is not None:
            D._ROTATION_TABLE.put('normal', key, (result, tuple(rot_calls)))
        return result
    raise V.VolumeError('unsupported physical moving-plane record')


def _limb_chart_post_wp23(
    backend: LimbBackend,
    first,
    second,
    outward_sign,
    a,
    b,
    arena,
    *,
    prep: _ChartPrep,
    precomputed=None,
    rot_calls=None,
    key=None,
    use_table: bool = True,
):
    if precomputed is None:
        A = prep.a_const
        if A is None:
            A = backend.jet_sqrt(backend.constant_q(prep.orig_dot))
            if not is_owning_jet(A):
                A = clone_owning_jet(A)
            prep.a_const = A
        normal = backend.cross3(a, b)
        invariant_dot = IM._constant_ray_dot(first, second, arena)
    else:
        A, normal, invariant_dot = precomputed

    cached_jc = prep.match_jc_slot(invariant_dot)
    if invariant_dot is None:
        Jc = backend.jet_sqrt(backend.dot3((normal[0], normal[1], normal[2]), (normal[0], normal[1], normal[2])))
    elif cached_jc is not None:
        Jc = cached_jc[1]
    else:
        Jc = backend.jet_sqrt(backend.constant_q(prep.orig_dot * prep.other_dot - invariant_dot ** 2))
    e1 = tuple(backend.jet_div(x, A) for x in a)
    e3 = tuple(backend.jet_div(x, Jc) for x in normal)
    e2 = backend.cross3((e3[0], e3[1], e3[2]), (e1[0], e1[1], e1[2]))
    if invariant_dot is None:
        b1 = backend.dot3((b[0], b[1], b[2]), (e1[0], e1[1], e1[2]))
        b2 = backend.jet_div(Jc, A)
    elif cached_jc is not None:
        b1, b2 = cached_jc[2], cached_jc[3]
    else:
        b1 = backend.jet_div(backend.constant_q(invariant_dot), A)
        b2 = backend.jet_div(Jc, A)
    if invariant_dot is not None and cached_jc is None:
        prep.jc_const_slot = (
            invariant_dot,
            clone_owning_jet(Jc) if not is_owning_jet(Jc) else Jc,
            clone_owning_jet(b1) if not is_owning_jet(b1) else b1,
            clone_owning_jet(b2) if not is_owning_jet(b2) else b2,
        )
    rel_a_vec = tuple(backend.constant_q(q) for q in prep.rel_a_q)
    rel_b_vec = tuple(backend.constant_q(q) for q in prep.rel_b_q)
    n3 = (normal[0], normal[1], normal[2])
    ca = backend.dot3(backend.cross3((rel_a_vec[0], rel_a_vec[1], rel_a_vec[2]), (a[0], a[1], a[2])), n3)
    cb = backend.dot3(backend.cross3((rel_b_vec[0], rel_b_vec[1], rel_b_vec[2]), (b[0], b[1], b[2])), n3)
    cu = backend.jet_div(ca, backend.jet_mul(A, Jc))
    cv = backend.jet_div(
        backend.jet_sub(backend.jet_mul(A, cb), backend.jet_mul(ca, b1)),
        backend.jet_mul(Jc, Jc),
    )
    # Every array stored in payload MUST be an independent owning (13, 2, 11) ndarray.
    payload = (
        tuple(clone_owning_jet(x) if not is_owning_jet(x) else x for x in e1),
        tuple(clone_owning_jet(x) if not is_owning_jet(x) else x for x in e2),
        (clone_owning_jet(b2), clone_owning_jet(backend.jet_neg(b1)), new_owning_jet()),
        (clone_owning_jet(cu), clone_owning_jet(cv)),
        (clone_owning_jet(A), clone_owning_jet(Jc)),
    )
    if use_table and key is not None and rot_calls is not None:
        D._ROTATION_TABLE.put('chart', key, (tuple(rot_calls), payload))
    scaled_vel = tuple(backend.jet_scale_q(x, outward_sign) for x in payload[3])
    return payload[0], payload[1], payload[2], scaled_vel, payload[4]


def _limb_chart(
    backend: LimbBackend,
    first,
    second,
    omega,
    outward_sign,
    bounds,
    J,
    arena,
    *,
    preposed=None,
    ikey=_UNSET,
    chart_prep: _ChartPrep | None = None,
    chart_in=None,
    chart_out=None,
    dll=_UNSET,
    use_table: bool = True,
    clone_outputs: bool = True,
):
    """Exact limb counterpart of moving_interface_moments._chart, caching 13 owning (13, 2, 11) arrays in G._ROTATION_TABLE['chart']."""
    resolved_ikey = (_limb_interval_key(J) if ikey is _UNSET else ikey) if use_table else None
    key = None
    prep = chart_prep
    if (
        use_table
        and resolved_ikey is not None
        and type(omega) is tuple and len(omega) == 3 and all(type(w) is Q for w in omega)
        and type(bounds) is tuple and len(bounds) == 2 and type(bounds[0]) is Q and type(bounds[1]) is Q
    ):
        if prep is None:
            r1, r2 = D._ray_key(first), D._ray_key(second)
            dot_values = (*r1[0], *r2[0], *r1[1], *r2[1])
        else:
            r1, r2, dot_values = prep.r1, prep.r2, prep.dot_values
        key = (r1, r2, omega, bounds, ORDER, resolved_ikey)
        hit = D._ROTATION_TABLE.get('chart', key)
        if hit is not None:
            rot_calls, payload = hit
            for vector, rate, t0, t1, level in rot_calls:
                D._rotation_boxes(vector, rate, t0, t1, level, arena)
            with V._work(dot_values, arena.resource, convert_values=False):
                arena.work(128)
            e1, e2, cone, vel, scales = payload
            scaled_vel = tuple(backend.jet_scale_q(x, outward_sign) for x in vel)
            return e1, e2, cone, scaled_vel, scales

    if prep is None:
        prep = _ChartPrep(backend, first, second, omega, outward_sign)
    v5 = _v4_dll(backend, dll)
    rot_calls = [] if (use_table and key is not None) else None

    if v5 is None:
        a, b = (
            _limb_ray(backend, ray, bounds, J, arena, rot_calls=rot_calls,
                      preposed=None if preposed is None else preposed(index), ikey=resolved_ikey, dll=None, use_table=use_table)
            for index, ray in enumerate((first, second))
        )
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a, b, arena,
            prep=prep, precomputed=None, rot_calls=rot_calls, key=key, use_table=use_table,
        )

    (posed_a, omega_a), (posed_b, omega_b) = (
        _limb_ray_posed(ray, bounds, arena, rot_calls=rot_calls, preposed=None if preposed is None else preposed(index))
        for index, ray in enumerate((first, second))
    )

    def _fallback_rays():
        fa = _limb_rotated_posed(
            backend, posed_a, omega_a, J,
            ikey=resolved_ikey, rates_iv=prep.r1_omega_iv, dll=v5, use_table=use_table,
        )
        fb = _limb_rotated_posed(
            backend, posed_b, omega_b, J,
            ikey=resolved_ikey, rates_iv=prep.r2_omega_iv, dll=v5, use_table=use_table,
        )
        return fa, fb

    cin = MI.AtlasChartIn() if chart_in is None else chart_in
    cout = MI.AtlasChartOut() if chart_out is None else chart_out
    pa_view = _native_view(cin.posed_a, (3, 2, R))
    pb_view = _native_view(cin.posed_b, (3, 2, R))
    r1_iv, r2_iv, orig_dot_iv = prep.r1_omega_iv, prep.r2_omega_iv, prep.orig_dot_iv
    if (
        r1_iv is None
        or r2_iv is None
        or not all(_try_pair_iv(backend, lo, hi, pa_view[j]) for j, (lo, hi) in enumerate(posed_a))
        or not all(_try_pair_iv(backend, lo, hi, pb_view[j]) for j, (lo, hi) in enumerate(posed_b))
        or (prep.a_const is None and orig_dot_iv is None)
    ):
        a, b = _fallback_rays()
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a, b, arena,
            prep=prep, precomputed=None, rot_calls=rot_calls, key=key, use_table=use_table,
        )
    np.copyto(_native_view(cin.rates_a, (3, 2, R)), r1_iv)
    np.copyto(_native_view(cin.rates_b, (3, 2, R)), r2_iv)
    if prep.a_const is not None:
        cin.flags = MI.CHART_HAS_A_CONST
        np.copyto(_native_view(cin.a_const_in), prep.a_const)
    elif orig_dot_iv is not None:
        cin.flags = 0
        np.copyto(_native_view(cin.orig_dot_iv, (2, R)), orig_dot_iv)
    else:
        a, b = _fallback_rays()
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a, b, arena,
            prep=prep, precomputed=None, rot_calls=rot_calls, key=key, use_table=use_table,
        )

    st_pre = v5.atlas_mi_limb_chart_pre(cin, cout)
    if st_pre == FALLBACK:
        a, b = _fallback_rays()
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a, b, arena,
            prep=prep, precomputed=None, rot_calls=rot_calls, key=key, use_table=use_table,
        )
    _native_status(st_pre)
    if prep.a_const is None:
        prep.a_const = clone_owning_jet(_native_view(cout.scales[0]))

    invariant_dot = IM._constant_ray_dot(first, second, arena)
    cached_jc = prep.match_jc_slot(invariant_dot)

    def _fallback_post_args():
        a_jets = tuple(clone_owning_jet(_native_view(x)) for x in cout.ray_a)
        b_jets = tuple(clone_owning_jet(_native_view(x)) for x in cout.ray_b)
        a_jet = clone_owning_jet(_native_view(cout.scales[0]))
        norm_jets = tuple(clone_owning_jet(_native_view(x)) for x in cout.normal)
        return a_jets, b_jets, (a_jet, norm_jets, invariant_dot)

    post_flags = 0
    if invariant_dot is not None:
        post_flags = MI.CHART_HAS_INV_DOT
        if cached_jc is not None:
            post_flags |= MI.CHART_HAS_JC_CONST | MI.CHART_HAS_B1_B2_CONST
            np.copyto(_native_view(cin.jc_const_in), cached_jc[1])
            np.copyto(_native_view(cin.b1_const_in), cached_jc[2])
            np.copyto(_native_view(cin.b2_const_in), cached_jc[3])
        else:
            inv_dot_iv = _try_point_iv(backend, invariant_dot)
            jc_arg_iv = _try_point_iv(backend, prep.orig_dot * prep.other_dot - invariant_dot ** 2)
            if inv_dot_iv is None or jc_arg_iv is None:
                a_jets, b_jets, pre = _fallback_post_args()
                return _limb_chart_post_wp23(
                    backend, first, second, outward_sign, a_jets, b_jets, arena,
                    prep=prep, precomputed=pre, rot_calls=rot_calls, key=key, use_table=use_table,
                )
            np.copyto(_native_view(cin.inv_dot_iv, (2, R)), inv_dot_iv)
            np.copyto(_native_view(cin.jc_arg_iv, (2, R)), jc_arg_iv)

    if (
        prep.rel_a_iv is None
        or prep.rel_b_iv is None
        or (prep.outward_mode == MI.CHART_OUTWARD_IV and prep.outward_iv is None)
    ):
        a_jets, b_jets, pre = _fallback_post_args()
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a_jets, b_jets, arena,
            prep=prep, precomputed=pre, rot_calls=rot_calls, key=key, use_table=use_table,
        )

    np.copyto(_native_view(cin.rel_a, (3, 2, R)), prep.rel_a_iv)
    np.copyto(_native_view(cin.rel_b, (3, 2, R)), prep.rel_b_iv)
    cin.outward_mode = prep.outward_mode
    if prep.outward_mode == MI.CHART_OUTWARD_IV and prep.outward_iv is not None:
        np.copyto(_native_view(cin.outward_sign_iv, (2, R)), prep.outward_iv)
    cin.flags = post_flags

    st_post = v5.atlas_mi_limb_chart_post(cin, cout)
    if st_post == FALLBACK:
        a_jets, b_jets, pre = _fallback_post_args()
        return _limb_chart_post_wp23(
            backend, first, second, outward_sign, a_jets, b_jets, arena,
            prep=prep, precomputed=pre, rot_calls=rot_calls, key=key, use_table=use_table,
        )
    _native_status(st_post)

    if use_table and key is not None and rot_calls is not None:
        payload = (
            tuple(clone_owning_jet(_native_view(x)) for x in cout.e1),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.e2),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.cone),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.vel),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.scales),
        )
        if invariant_dot is not None and cached_jc is None:
            prep.jc_const_slot = (
                invariant_dot,
                clone_owning_jet(payload[4][1]),
                clone_owning_jet(_native_view(cout.b1)),
                clone_owning_jet(payload[2][0]),
            )
        D._ROTATION_TABLE.put('chart', key, (tuple(rot_calls), payload))
        scaled_vel = tuple(clone_owning_jet(_native_view(x)) for x in cout.scaled_vel)
        return payload[0], payload[1], payload[2], scaled_vel, payload[4]

    if invariant_dot is not None and cached_jc is None:
        prep.jc_const_slot = (
            invariant_dot,
            clone_owning_jet(_native_view(cout.scales[1])),
            clone_owning_jet(_native_view(cout.b1)),
            clone_owning_jet(_native_view(cout.cone[0])),
        )
    if clone_outputs:
        return (
            tuple(clone_owning_jet(_native_view(x)) for x in cout.e1),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.e2),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.cone),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.scaled_vel),
            tuple(clone_owning_jet(_native_view(x)) for x in cout.scales),
        )
    return (
        tuple(_native_view(x) for x in cout.e1),
        tuple(_native_view(x) for x in cout.e2),
        tuple(_native_view(x) for x in cout.cone),
        tuple(_native_view(x) for x in cout.scaled_vel),
        tuple(_native_view(x) for x in cout.scales),
    )


# ---------------------------------------------------------------------------
# Connected limb clipping & circular_moments (Option A & Option B shared core)
# ---------------------------------------------------------------------------

def _limb_incidence_constant(backend: LimbBackend, a, b) -> np.ndarray:
    """Exact counterpart of moving_interface_moments._incidence_constant on coeff[0] of limb jets."""
    p, q, r, s = a[0][0], b[1][0], a[1][0], b[0][0]
    if not (backend.iv_is_zero(p) or backend.iv_is_zero(q) or backend.iv_is_zero(r) or backend.iv_is_zero(s)):
        left = np.zeros((2, R), dtype=np.int64)
        right = np.zeros((2, R), dtype=np.int64)
        backend.iv_mul(p, q, left)
        backend.iv_mul(r, s, right)
        if not (backend.iv_is_zero(left) or backend.iv_is_zero(right)):
            neg_r = np.zeros((2, R), dtype=np.int64)
            out = np.zeros((2, R), dtype=np.int64)
            backend.iv_neg(right, neg_r)
            backend.iv_add(left, neg_r, out)
            return out
    det = backend.jet_sub(backend.jet_mul(a[0], b[1]), backend.jet_mul(a[1], b[0]))
    return det[0].copy()


def _limb_segment_box_outside(backend: LimbBackend, a, b, r2: Q, arena) -> bool:
    """Exact limb counterpart of circular_moments._segment_box_outside."""
    bounds = []
    for x, y in zip(a, b, strict=True):
        lo_rec = y[0, 0] if backend.rec_cmp(y[0, 0], x[0, 0]) < 0 else x[0, 0]
        hi_rec = y[0, 1] if backend.rec_cmp(y[0, 1], x[0, 1]) > 0 else x[0, 1]
        bounds.append((backend.rec_to_q(lo_rec), backend.rec_to_q(hi_rec)))
    bounds_t = tuple(bounds)
    with V._work((r2, *(q for pair in bounds_t for q in pair)), arena.resource, pairs=8, convert_values=False):
        arena.work(32)
        lower = sum((lo * lo if lo > 0 else hi * hi if hi < 0 else Q(0) for lo, hi in bounds_t), Q(0))
        return r2 > 0 and lower >= r2


def _limb_squared_norm_value(backend: LimbBackend, point) -> np.ndarray:
    """Exact limb counterpart of circular_moments._squared_norm_value."""
    total = np.zeros((2, R), dtype=np.int64)
    left = np.zeros((2, R), dtype=np.int64)
    right = np.zeros((2, R), dtype=np.int64)
    tmp = np.zeros((2, R), dtype=np.int64)
    lo_pair = np.zeros((2, R), dtype=np.int64)
    hi_pair = np.zeros((2, R), dtype=np.int64)
    for coordinate in point:
        np.copyto(lo_pair[0], coordinate[0, 0])
        np.copyto(lo_pair[1], coordinate[0, 0])
        np.copyto(hi_pair[0], coordinate[0, 1])
        np.copyto(hi_pair[1], coordinate[0, 1])
        backend.iv_mul(lo_pair, lo_pair, left)
        backend.iv_mul(hi_pair, hi_pair, right)
        s0, s1 = backend.iv_sgn_pair(coordinate[0])
        if s0 <= 0 <= s1:
            np.copyto(tmp[0], backend._zero_iv[0])
        else:
            backend.rec_min(left[0], right[0], tmp[0])
        backend.rec_max(left[1], right[1], tmp[1])
        backend.iv_add(total, tmp, total)
    return total


def _limb_endpoint_root_positions(backend: LimbBackend, a, b, r2: Q, roots):
    """Exact limb counterpart of circular_moments._endpoint_root_positions."""
    delta = tuple(backend.jet_sub(y, x) for x, y in zip(a, b, strict=True))
    if not backend.iv_is_pos(_limb_squared_norm_value(backend, delta)):
        return None
    r2_iv = backend.point_q(r2)
    start = np.zeros((2, R), dtype=np.int64)
    end = np.zeros((2, R), dtype=np.int64)
    backend.iv_sub(_limb_squared_norm_value(backend, a), r2_iv, start)
    backend.iv_sub(_limb_squared_norm_value(backend, b), r2_iv, end)
    if backend.iv_is_neg(start) and backend.rec_sgn(end[0]) >= 0:
        interior = 1
    elif backend.rec_sgn(start[0]) >= 0 and backend.iv_is_neg(end):
        interior = 0
    else:
        return None
    root = roots[interior]
    bounded = clone_owning_jet(root)
    backend.rec_max(root[0, 0], backend._zero_iv[0], bounded[0, 0])
    backend.rec_min(root[0, 1], backend._one_iv[1], bounded[0, 1])
    if interior == 1:
        return (new_owning_jet(), False, bounded, True)
    return (bounded, True, clone_owning_jet(backend._one_jet), False)


def _limb_roots(backend: LimbBackend, a, b, r2: Q, edge, dot_a, dot_b):
    """Exact limb counterpart of circular_moments._roots."""
    if not edge:
        d = tuple(backend.jet_sub(y, x) for x, y in zip(a, b, strict=True))
        edge += (d, backend.dot2(d, d))
    d, A = edge[:2]
    if backend.jet_is_zero(A):
        return None
    if not backend.iv_is_pos(A[0]):
        raise _Branch()
    if len(edge) == 2:
        edge.append(backend.jet_scale_q(backend.dot2(a, d), 2))
    B = edge[2]
    r2_jet = backend.constant_q(r2)
    C_val = backend.jet_sub(dot_a(), r2_jet)
    D_val = backend.jet_sub(backend.jet_mul(B, B), backend.jet_scale_q(backend.jet_mul(A, C_val), 4))
    if backend.jet_is_zero(D_val) or backend.iv_is_neg(D_val[0]):
        return None
    if not backend.iv_is_pos(D_val[0]):
        raise _Branch()
    if backend.jet_is_zero(C_val):
        other = backend.jet_div(backend.jet_neg(B), A)
        diff = backend.jet_sub(other, backend._zero_jet)
        if backend.jet_is_zero(diff) or backend.iv_is_pos(diff[0]):
            return new_owning_jet(), other
        if backend.iv_is_neg(diff[0]):
            return other, new_owning_jet()
        raise _Branch()
    if backend.jet_is_zero(backend.jet_sub(dot_b(), r2_jet)):
        other = backend.jet_div(C_val, A)
        diff = backend.jet_sub(other, backend._one_jet)
        if backend.jet_is_zero(diff) or backend.iv_is_pos(diff[0]):
            return clone_owning_jet(backend._one_jet), other
        if backend.iv_is_neg(diff[0]):
            return other, clone_owning_jet(backend._one_jet)
        raise _Branch()
    root = backend.jet_sqrt(D_val)
    denom = backend.jet_scale_q(A, 2)
    neg_B = backend.jet_neg(B)
    return (
        backend.jet_div(backend.jet_sub(neg_B, root), denom),
        backend.jet_div(backend.jet_add(neg_B, root), denom),
    )


def _limb_clamp_root(backend: LimbBackend, root):
    if backend.jet_is_zero(root) or backend.iv_is_neg(root[0]):
        return new_owning_jet(), False
    if backend.jet_equal(root, backend._one_jet) or backend.rec_cmp(root[0, 0], backend._one_iv[0]) > 0:
        return clone_owning_jet(backend._one_jet), False
    if backend.iv_is_pos(root[0]) and backend.rec_cmp(root[0, 1], backend._one_iv[0]) < 0:
        return root, True
    raise _Branch()

def fast_empty_jet() -> np.ndarray:
    return np.empty(LIMB_SHAPE, dtype=np.int64)

class FastLimbBackend(LimbBackend):
    """Low-overhead LimbBackend calling compiled_leaf_limbs @njit kernels directly."""

    def __init__(self, *, mod: Any = None):
        if mod is None:
            mod = _LIMBS
        super().__init__(name='fast_j3_leaf_limbs', mod=mod)
        self._njit_is_zero = mod._jet_is_zero
        self._njit_zero_jet = mod._zero_jet
        self._njit_copy_jet = mod._copy_jet
        self._njit_rec_eq = mod._rec_eq
        self._njit_iszero_rec = mod._iszero
        self._njit_jet_mul = mod.jet_mul
        self._njit_jet_div = mod.jet_div
        self._njit_jet_add = mod.jet_add
        self._njit_jet_sub = mod.jet_sub
        self._njit_jet_neg = mod.jet_neg
        self._njit_jet_scale = mod.jet_scale_pair
        self._njit_jet_sqrt = mod.jet_sqrt
        self._njit_hi_le_q = mod.limb_hi_le_fraction
        self._arr_to_jet_fn = mod.arr_to_jet
        self._jet_to_arr_fn = mod.jet_to_arr
        self._rec_to_q_fn = mod._rec_to_q
        self._iv_add_fn = mod.add_interval
        self._iv_sub_fn = mod.sub_interval
        self._iv_mul_fn = mod.mul_interval
        self._iv_div_fn = mod.div_interval
        self._iv_neg_fn = mod.neg_interval
        self._rec_cmp_fn = mod.cmp
        self._q_to_pt_into = mod.q_to_limb_point_into
        self._q_endpoint_fn = getattr(mod, 'q_endpoint_to_rec', None)

        self._tmp_dot0 = fast_empty_jet()
        self._tmp_dot1 = fast_empty_jet()
        self._tmp_dot2 = fast_empty_jet()
        self._tmp_clip0 = fast_empty_jet()
        self._tmp_clip1 = fast_empty_jet()
        self._rot_posed_buf = np.zeros((3, 2, R), dtype=np.int64)
        self._rot_rates_buf = np.zeros((3, 2, R), dtype=np.int64)

    def rec_is_zero(self, r: np.ndarray) -> bool:
        return bool(self._njit_iszero_rec(r))

    def rec_cmp(self, a: np.ndarray, b: np.ndarray) -> int:
        return int(self._rec_cmp_fn(a, b, self._cmp_wa, self._cmp_wb))

    def rec_le_q(self, r: np.ndarray, q: Q) -> bool:
        return bool(self._njit_hi_le_q(r, q))

    def rec_to_q(self, r: np.ndarray) -> Q:
        return self._rec_to_q_fn(r)

    def jet_is_zero(self, a: np.ndarray) -> bool:
        if a is self._zero_jet:
            return True
        if int(a[0, 0, 2]) or int(a[0, 1, 2]):
            return False
        return bool(self._njit_is_zero(a))

    def jet_equal(self, a: np.ndarray, b: np.ndarray) -> bool:
        if a is b:
            return True
        if np.array_equal(a, b):
            return True
        for k in range(N1):
            if self._rec_cmp_fn(a[k, 0], b[k, 0], self._cmp_wa, self._cmp_wb) != 0:
                return False
            if self._rec_cmp_fn(a[k, 1], b[k, 1], self._cmp_wa, self._cmp_wb) != 0:
                return False
        return True

    def jet_neg(self, a: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        self._njit_jet_neg(aa, buf)
        return buf

    def jet_add(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        z = self._zero_jet
        if a is z or self.jet_is_zero(a):
            if out is None:
                return b
            if out is not b:
                self._njit_copy_jet(out, b)
            return out
        if b is z or self.jet_is_zero(b):
            if out is None:
                return a
            if out is not a:
                self._njit_copy_jet(out, a)
            return out
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        bb = clone_owning_jet(b) if buf is b else b
        if self._njit_jet_add(aa, bb, buf, self.ws) == OK:
            return buf
        return super().jet_add(aa, bb, out=buf)

    def jet_sub(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        z = self._zero_jet
        if a is z or self.jet_is_zero(a):
            return self.jet_neg(b, out=out)
        if b is z or self.jet_is_zero(b):
            if out is None:
                return a
            if out is not a:
                self._njit_copy_jet(out, a)
            return out
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        bb = clone_owning_jet(b) if buf is b else b
        if self._njit_jet_sub(aa, bb, buf, self.ws) == OK:
            return buf
        return super().jet_sub(aa, bb, out=buf)

    def jet_scale_iv(self, a: np.ndarray, iv_factor: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        if self._njit_jet_scale(aa, iv_factor, buf, self.ws) == OK:
            return buf
        return super().jet_scale_iv(aa, iv_factor, out=buf)

    def jet_scale_q(self, a: np.ndarray, q: int | Q, out: np.ndarray | None = None) -> np.ndarray:
        if not q:
            if out is None:
                return new_owning_jet()
            self._njit_zero_jet(out)
            return out
        if q == 1:
            if out is None:
                return a
            if out is not a:
                self._njit_copy_jet(out, a)
            return out
        iv = self.point_q(q)
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        if self._njit_jet_scale(aa, iv, buf, self.ws) == OK:
            return buf
        return super().jet_scale_iv(aa, iv, out=buf)

    def jet_mul(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if a is self._zero_jet or b is self._zero_jet:
            if out is None:
                return new_owning_jet()
            self._njit_zero_jet(out)
            return out
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        bb = clone_owning_jet(b) if buf is b else b
        if self._njit_jet_mul(aa, bb, buf, self.ws, self.iws) == OK:
            return buf
        return super().jet_mul(aa, bb, out=buf)

    def jet_div(self, a: np.ndarray, b: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        bb = clone_owning_jet(b) if buf is b else b
        st = self._njit_jet_div(aa, bb, buf, self.ws, self.iws)
        if st == OK:
            return buf
        if st == self._BRANCH:
            raise _Branch()
        return super().jet_div(aa, bb, out=buf)

    def jet_sqrt(self, a: np.ndarray, out: np.ndarray | None = None) -> np.ndarray:
        if a is self._zero_jet:
            if out is None:
                return new_owning_jet()
            self._njit_zero_jet(out)
            return out
        buf = fast_empty_jet() if out is None else out
        aa = clone_owning_jet(a) if buf is a else a
        st = self._njit_jet_sqrt(aa, buf, self.ws, self.iws)
        if st == OK:
            return buf
        if st == self._BRANCH:
            raise _Branch()
        return super().jet_sqrt(aa, out=buf)
    def dot2(self, a: tuple[np.ndarray, np.ndarray], b: tuple[np.ndarray, np.ndarray]) -> np.ndarray:
        p0 = self.jet_mul(a[0], b[0], out=self._tmp_dot0)
        p1 = self.jet_mul(a[1], b[1], out=self._tmp_dot1)
        out = fast_empty_jet()
        if self._njit_jet_add(p0, p1, out, self.ws) != OK:
            return super().jet_add(p0, p1, out=out)
        return out

    def dot3(
        self,
        a: tuple[np.ndarray, np.ndarray, np.ndarray],
        b: tuple[np.ndarray, np.ndarray, np.ndarray],
    ) -> np.ndarray:
        # Must match J.add(J.add(J.add(J.z, a0*b0), a1*b1), a2*b2) exactly.
        p0 = self._tmp_dot0
        p1 = self._tmp_dot1
        acc = self._tmp_dot2
        out = fast_empty_jet()
        self.jet_mul(a[0], b[0], out=p0)
        self.jet_mul(a[1], b[1], out=p1)
        # J.add(J.z, p0) -> p0 (note: add(zero, x) in DecimalIntervals preserves exact x, and jet_add copies x!)
        self.jet_add(p0, p1, out=acc)
        self.jet_mul(a[2], b[2], out=p0)
        self.jet_add(acc, p0, out=out)
        return out

def _fast_active_intersection(
    backend: FastLimbBackend,
    line,
    active,
    line_for,
    removable=None,
    *,
    order,
    ordered_all=None,
    ordered_rank=None,
):
    if removable is not None:
        regular = removable()
        if regular is not None:
            return regular
    if ordered_rank is not None:
        n_act = len(active)
        if n_act == 0:
            names = ()
        elif n_act == 1:
            a = next(iter(active))
            names = (a,) if a in ordered_rank else ()
        elif n_act == 2:
            a, b = active
            ra, rb = ordered_rank.get(a), ordered_rank.get(b)
            if ra is not None and rb is not None:
                names = (a, b) if ra < rb else (b, a)
            elif ra is not None:
                names = (a,)
            elif rb is not None:
                names = (b,)
            else:
                names = ()
        else:
            names = sorted((n for n in active if n in ordered_rank), key=ordered_rank.__getitem__)
    elif ordered_all is not None:
        names = (n for n in ordered_all if n in active)
    else:
        names = sorted(active, key=order)

    l0, l1, l2 = line[0], line[1], line[2]
    is_zero = backend.jet_is_zero
    l0_z = is_zero(l0)
    l1_z = is_zero(l1)
    l2_z = is_zero(l2)
    jz = backend._zero_jet
    j_mul, j_sub, j_neg, j_div = backend.jet_mul, backend.jet_sub, backend.jet_neg, backend.jet_div

    for name in names:
        edge = line_for(name)
        e0, e1, e2 = edge[0], edge[1], edge[2]
        e0_z = is_zero(e0)
        e1_z = is_zero(e1)
        p0 = jz if (l0_z or e1_z) else j_mul(l0, e1)
        q0 = jz if (l1_z or e0_z) else j_mul(l1, e0)
        if p0 is jz and q0 is jz:
            continue
        det = j_neg(q0) if p0 is jz else (p0 if q0 is jz else j_sub(p0, q0))
        if backend.iv_straddles_zero(det[0]):
            continue
        e2_z = is_zero(e2)
        px = jz if (l1_z or e2_z) else j_mul(l1, e2)
        qx = jz if (l2_z or e1_z) else j_mul(l2, e1)
        num_x = (j_neg(jz) if qx is jz else j_neg(qx)) if px is jz else ((j_neg(jz) if is_zero(px) else px) if qx is jz else j_sub(px, qx))
        x = j_div(num_x, det)
        py = jz if (l2_z or e0_z) else j_mul(l2, e0)
        qy = jz if (l0_z or e2_z) else j_mul(l0, e2)
        num_y = (j_neg(jz) if qy is jz else j_neg(qy)) if py is jz else ((j_neg(jz) if is_zero(py) else py) if qy is jz else j_sub(py, qy))
        return x, j_div(num_y, det)
    return None


def _fast_clip(
    backend: FastLimbBackend,
    poly,
    line,
    identity,
    *,
    incidence=None,
    guard=None,
    classification=None,
    intersection=None,
    origin_crossing=None,
    lazy_orders=False,
):
    """Clip poly by line.

    With lazy_orders, a vertex's line value holds orders 0 and 1 only until something reads the rest, since a side needs
    no more; guard also gets complete(value, index), which fills them in place. The closing vertex is evaluated once,
    unless guard adds its index to repeat, its last argument, because another call charges work or gives another value.
    """
    n_poly = len(poly)
    if not n_poly:
        return ()
    l0, l1, l2 = line[0], line[1], line[2]
    is_zero = backend.jet_is_zero
    l0_z = is_zero(l0)
    l1_z = is_zero(l1)
    l2_z = is_zero(l2)
    j_add, j_mul, j_sub, j_div = backend.jet_add, backend.jet_mul, backend.jet_sub, backend.jet_div
    t0 = backend._tmp_clip0
    t1 = backend._tmp_clip1

    def eval_line(pt):
        if l0_z and l1_z:
            return l2
        if l0_z:
            if l2_z:
                return j_mul(l1, pt[1])
            p1 = j_mul(l1, pt[1], out=t1)
            return j_add(p1, l2)
        if l1_z:
            p0 = j_mul(l0, pt[0], out=t0)
            if l2_z:
                return clone_owning_jet(p0)
            return j_add(p0, l2)
        p0 = j_mul(l0, pt[0], out=t0)
        p1 = j_mul(l1, pt[1], out=t1)
        if l2_z:
            # The previous vertex value must survive reuse of both scratch jets.
            return j_add(p0, p1, out=fast_empty_jet())
        s = fast_empty_jet()
        j_add(p0, p1, out=s)
        return j_add(s, l2)

    pending = set()         # vertices whose current value still lacks orders 2 and up
    repeat = set()
    if lazy_orders:
        mul, add, ws, iws = backend._njit_jet_mul, backend._njit_jet_add, backend.ws, backend.iws
        h0, h1, h2, u0, u1 = l0[:2], l1[:2], l2[:2], t0[:2], t1[:2]

    def leading(pt):
        out = fast_empty_jet()
        if (mul(h0, pt[0][:2], u0, ws, iws) or mul(h1, pt[1][:2], u1, ws, iws) or add(u0, u1, u0, ws)
                or add(u0, h2, out[:2], ws)):
            return None     # outside the limb range: the full route has its own decimal fallback
        return out

    def complete(v, index):
        if index in pending:
            pending.discard(index)
            v[1:] = eval_line(poly[index])[1:]

    def zero(v, index):
        if not is_zero(v[:2]):
            return False
        complete(v, index)
        return is_zero(v)

    def value(point, index):
        p2 = point[2]
        if identity in p2:
            result, proved = new_owning_jet(), None
        else:
            proved = incidence is not None and bool(incidence(identity, p2))
            if proved:
                result = new_owning_jet()
            else:
                result = leading(point) if lazy_orders else None
                if result is None:
                    result = eval_line(point)
                else:
                    pending.add(index)
        if guard is not None:
            result = guard(identity, index, n_poly, result, p2, *((complete, repeat) if lazy_orders else ()))
        return result, proved

    def inside(v, index):
        if classification is not None:
            proved = classification(identity, index, n_poly)
            if proved is not None:
                return proved
        s0, s1 = backend.iv_sgn_pair(v[0])
        if s0 >= 0:
            return True
        if s1 < 0:
            return False
        raise _Branch()

    out = []
    previous = poly[-1]
    last_idx = n_poly - 1
    closing = value(previous, last_idx)
    old = closing[0]
    old_inside = inside(old, last_idx)
    if not lazy_orders or last_idx in repeat:
        closing = None
    tag_last = False
    orig_tok = T._PHYSICAL_ORIGIN

    for index, point in enumerate(poly):
        p2 = point[2]
        current, proved = closing if closing is not None and index == last_idx else value(point, index)
        current_inside = inside(current, index)
        skip_on_cut = False
        if current_inside != old_inside:
            on_cut = previous if zero(old, index - 1 if index else last_idx) else (point if zero(current, index) else None)
            if on_cut is point and current_inside:
                skip_on_cut = True
            elif on_cut is previous and old_inside:
                skip_on_cut = True
                if index > 0:
                    out[-1] = (*out[-1][:2], out[-1][2] | {identity})
                else:
                    tag_last = True
            if not skip_on_cut:
                active = on_cut[2] if on_cut is not None else (previous[2] & p2) - {orig_tok}
                crossing = on_cut[:2] if on_cut is not None else None
                if crossing is None and origin_crossing is not None:
                    os0, os1 = backend.iv_sgn_pair(old[0])
                    old_strict = (
                        True if (os0 > 0 if old_inside else os1 < 0)
                        else (classification(identity, (index - 1) % n_poly, n_poly) is old_inside
                              if classification is not None else False)
                    )
                    if old_strict:
                        cs0, cs1 = backend.iv_sgn_pair(current[0])
                        cur_strict = (
                            True if (cs0 > 0 if current_inside else cs1 < 0)
                            else (classification(identity, index, n_poly) is current_inside
                                  if classification is not None else False)
                        )
                        if cur_strict:
                            crossing = origin_crossing(identity, active, strict_crossing=True)
                            if crossing is not None:
                                active = active | {orig_tok}
                if crossing is None and intersection is not None:
                    crossing = intersection(line, active)
                if crossing is None:
                    complete(old, index - 1 if index else last_idx)
                    complete(current, index)
                    fraction = j_div(old, j_sub(old, current))
                    crossing = (
                        j_add(previous[0], j_mul(fraction, j_sub(point[0], previous[0]))),
                        j_add(previous[1], j_mul(fraction, j_sub(point[1], previous[1]))),
                    )
                out.append((*crossing, active | {identity}))
        if current_inside:
            if proved is None:
                proved = incidence is not None and incidence(identity, p2)
            if proved or skip_on_cut or (index == last_idx and tag_last):
                out.append((*point[:2], p2 | {identity}))
            else:
                out.append(point)
        previous, old, old_inside = point, current, current_inside

    if len(out) < 3 or (
        all(identity in p[2] for p in out)
        and (not backend.iv_straddles_zero(l0[0]) or not backend.iv_straddles_zero(l1[0]))
    ):
        return ()
    return tuple(out)


def _rectangle_lease_size(bits, count):
    return 4096 + 128 * bits + 512 * (4 + 2 * count) * N1


def _moment_lease(arena):
    return arena.resource.reserve(65536 + 384 * N1 ** 2, category='circular-first-moment-jets')


@contextmanager
def _fast_rectangle_coordinate_jets(backend: FastLimbBackend, polygon, coordinates, arena):
    if coordinates is None:
        yield polygon
        return
    bits = sum(V._bits(q) for pair in coordinates for q in pair)
    size = _rectangle_lease_size(bits, len(polygon))
    with arena.resource.reserve(size, category='circular-fixed-coordinate-jets'):
        authority = tuple(tuple(backend.constant_q(q) for q in pair) for pair in coordinates)
        work_count = 2 * N1
        result = []
        for point in polygon:
            if len(point) < 3:
                result.append(point)
                continue
            j0, j1 = point[0], point[1]
            changed = False
            for tag in point[2]:
                if type(tag) is tuple and len(tag) == 3 and tag[0] == 'rectangle':
                    axis, end = tag[1], tag[2]
                    if type(axis) is int and type(end) is int and (axis == 0 or axis == 1) and (end == 0 or end == 1):
                        arena.work(work_count)
                        tight = backend.jet_intersect(j0 if axis == 0 else j1, authority[axis][end])
                        if axis == 0:
                            j0 = tight
                        else:
                            j1 = tight
                        changed = True
            result.append((j0, j1, *point[2:]) if changed else point)
        yield tuple(result)


def _fast_disk_first_moments(backend: FastLimbBackend, points, r2: Q, arena, dot, norm, edges):
    radius = backend.jet_sqrt(backend.constant_q(r2))
    total0, total1 = new_owning_jet(), new_owning_jet()
    n = len(points)
    r2_third = r2 / 3
    one_sixth = Q(1, 6)
    work_edge = 128 * N1 ** 2
    work_branch = 32 * N1 ** 2
    j_add, j_sub, j_mul, j_div, j_scale_q = (
        backend.jet_add, backend.jet_sub, backend.jet_mul, backend.jet_div, backend.jet_scale_q
    )

    projected = {}      # by corner: the two edges that meet there both need it

    def project(point, on_circle, index):
        if on_circle:
            return point
        if index in projected:
            return projected[index]
        length = backend.jet_sqrt(backend.dot2(point, point)) if index is None else norm(index)
        scale = j_div(radius, length)
        found = j_mul(point[0], scale), j_mul(point[1], scale)
        if index is not None:
            projected[index] = found
        return found

    def arc(a, b, ia, ib, a_circle=False, b_circle=False):
        nonlocal total0, total1
        a, b = project(a, a_circle, ia), project(b, b_circle, ib)
        total0 = j_add(total0, j_scale_q(j_sub(b[1], a[1]), r2_third))
        total1 = j_add(total1, j_scale_q(j_sub(a[0], b[0]), r2_third))

    def line_int(a, b):
        nonlocal total0, total1
        cross = j_sub(j_mul(a[0], b[1]), j_mul(a[1], b[0]))
        total0 = j_add(total0, j_scale_q(j_mul(cross, j_add(a[0], b[0])), one_sixth))
        total1 = j_add(total1, j_scale_q(j_mul(cross, j_add(a[1], b[1])), one_sixth))

    for i in range(n):
        j = (i + 1) % n
        arena.work(work_edge)
        a, b = points[i], points[j]
        if backend.jet_equal(a[0], b[0]) and backend.jet_equal(a[1], b[1]):
            continue
        if backend.rec_le_q(dot(i)[0, 1], r2) and backend.rec_le_q(dot(j)[0, 1], r2):
            line_int(a, b)
            continue
        if _limb_segment_box_outside(backend, a, b, r2, arena):
            arc(a, b, i, j)
            continue
        roots = _limb_roots(backend, a, b, r2, edges[i], lambda ii=i: dot(ii), lambda jj=j: dot(jj))
        if roots is None:
            arc(a, b, i, j)
            continue
        try:
            lo, lo_c = _limb_clamp_root(backend, roots[0])
            hi, hi_c = _limb_clamp_root(backend, roots[1])
        except _Branch:
            arena.work(work_branch)
            positions = _limb_endpoint_root_positions(backend, a, b, r2, roots)
            if positions is None:
                raise
            lo, lo_c, hi, hi_c = positions
        if backend.jet_equal(lo, hi):
            arc(a, b, i, j)
            continue
        delta = edges[i][0]
        if backend.jet_is_zero(lo):
            start, i_start = a, i
        elif backend.jet_equal(lo, backend._one_jet):
            start, i_start = b, j
        else:
            start, i_start = (j_add(a[0], j_mul(lo, delta[0])), j_add(a[1], j_mul(lo, delta[1]))), None
        if backend.jet_is_zero(hi):
            end, i_end = a, i
        elif backend.jet_equal(hi, backend._one_jet):
            end, i_end = b, j
        else:
            end, i_end = (j_add(a[0], j_mul(hi, delta[0])), j_add(a[1], j_mul(hi, delta[1]))), None
        if not backend.jet_is_zero(lo):
            arc(a, start, i, i_start, b_circle=lo_c)
        line_int(start, end)
        if not backend.jet_equal(hi, backend._one_jet):
            arc(end, b, i_end, j, a_circle=hi_c)
    return total0, total1


def fast_limb_annular_first_moments(
    backend: FastLimbBackend,
    polygon,
    outer_r2,
    inner_r2,
    arena,
    *,
    fixed_axis_coordinates=None,
):
    radii = (Q(outer_r2), Q(inner_r2))
    if len(polygon) < 3 or all(r2 <= 0 for r2 in radii):
        return (new_owning_jet(), new_owning_jet()), (new_owning_jet(), new_owning_jet())
    results = []
    ran = False
    before = arena.work_units
    with _fast_rectangle_coordinate_jets(backend, polygon, fixed_axis_coordinates, arena) as poly, \
            _moment_lease(arena):
        tightening = arena.work_units - before
        points = tuple(raw[:2] for raw in poly)
        dots = [None] * len(points)
        norms = [None] * len(points)
        edges = [[] for _ in points]

        def dot(i):
            if dots[i] is None:
                dots[i] = backend.dot2(points[i], points[i])
            return dots[i]

        def norm(i):
            if norms[i] is None:
                norms[i] = backend.jet_sqrt(dot(i))
            return norms[i]

        for r2 in radii:
            if r2 <= 0:
                results.append((new_owning_jet(), new_owning_jet()))
                continue
            if ran and tightening:
                arena.work(tightening)
            ran = True
            results.append(_fast_disk_first_moments(backend, points, r2, arena, dot, norm, edges))
    return tuple(results)


def _native_view(value, shape=LIMB_SHAPE) -> np.ndarray:
    """Borrow a ctypes field only until the next step overwrites the request."""
    return np.frombuffer(value, dtype=np.int64).reshape(shape)


def _native_status(status):
    if not status:
        return
    if status == OVERFLOW:
        raise OverflowError('MI kernel overflow')
    if status == BRANCH:
        raise _Branch()
    if status == 4:
        raise V.VolumeError('moving-interface predicate enclosures contradict')
    raise RuntimeError(f'MI kernel stopped with status {status}')


def _native_bits(mask, indices):
    for index in indices:
        mask.w[index >> 6] |= 1 << (index & 63)


def _native_active(mask, edges):
    for block, word in enumerate(mask.w):
        while word:
            bit = word & -word
            yield edges[64 * block + bit.bit_length() - 1]
            word ^= bit


def _native_decimal(req, reply, be, radii):
    op = req.aux_u32
    iv = (2, R)
    if op == 11:
        reply.status = int(be.rec_le_q(_native_view(req.iv_a, iv)[0], radii[req.aux_u32_b]))
        return
    target = _native_view(reply.jet_out)
    if 1 <= op <= 4:
        operation = (be.iv_add, be.iv_sub, be.iv_mul, be.iv_div)[op - 1]
        operation(_native_view(req.iv_a, iv), _native_view(req.iv_b, iv), target[0])
    elif 5 <= op <= 8:
        operation = (be.jet_add, be.jet_sub, be.jet_mul, be.jet_div)[op - 5]
        operation(_native_view(req.jet_a), _native_view(req.jet_b), target)
    elif op == 9:
        be.jet_sqrt(_native_view(req.jet_a), target)
    elif op == 10:
        be.jet_scale_iv(_native_view(req.jet_a), _native_view(req.iv_a, iv), target)
    else:
        raise RuntimeError(f'unknown MI decimal operation {op}')
    reply.flags = 1


class _NativeLeaf:
    """One charged arena for all leaf pairs of a contact."""

    def __init__(self, dll, edges, rank, clip_edges, polygon, rectangle, radii,
                 plane_keys, iface_paths, ray_paths, backend, constant_lines,
                 fixed_pull_specs=(), moving_cut_specs=(), fixed_cut_names: AbstractSet[Any] = frozenset()):
        self.dll, self.edges, self.rank = dll, edges, rank
        self.radii, self.backend = radii, backend
        self.slab = None
        self.constant_lines = constant_lines
        self.fixed_pull_specs = tuple(fixed_pull_specs)
        self.moving_cut_specs = tuple(moving_cut_specs)
        self.fixed_cut_names = frozenset(fixed_cut_names)
        self.fixed_pull_cap = len(self.fixed_pull_specs)
        self.moving_cut_cap = len(self.moving_cut_specs)
        self.inputs = clip_edges, polygon, rectangle, plane_keys, iface_paths, ray_paths
        vertices = len(polygon) + len(clip_edges) + 2
        # Each clip retains at most two coordinate jets per input vertex
        # and allocates two per crossing emitted. Compaction drops old slots,
        # and the second flow starts again at the saved polygon's pool end.
        self.layout = len(edges), vertices, (len(clip_edges) + 2) * vertices, 4 * vertices
        self.size = dll.atlas_mi_arena_required_bytes(*self.layout, self.fixed_pull_cap, self.moving_cut_cap)
        self.extra = sum(map(ctypes.sizeof, (MI.AtlasLeafConfig, MI.AtlasLeafPassInput, MI.AtlasYieldReq,
                                            MI.AtlasYieldReply, MI.U, MI.AtlasJet80 * 4,
                                            MI.AtlasDecIv80 * (ORDER // 2 + 3),
                                            MI.AtlasChartIn, MI.AtlasChartOut, MI.AtlasJet80 * 3,
                                            MI.AtlasFixedPullSpec, MI.AtlasMovingCutSpec)))

    def _configure(self):
        clip_edges, polygon, rectangle, plane_keys, iface_paths, ray_paths = self.inputs
        rank, radii, backend = self.rank, self.radii, self.backend
        self.rect_bits = sum(V._bits(q) for pair in rectangle for q in pair)
        cfg = MI.AtlasLeafConfig()
        cfg.num_edges, cfg.max_poly_verts, cfg.ref_cap, cfg.jet_pool_cap = self.layout
        cfg.origin_bit = cfg.num_edges - 1
        cfg.num_clip_edges = len(clip_edges)
        cfg.clip_edge_ids[:len(clip_edges)] = [rank[name] for name in clip_edges]
        cfg.flow_neg_edge, cfg.flow_pos_edge = rank[('flow', -1)], rank[('flow', 1)]
        cfg.flags = 1 | (int(radii[0] > 0) << 1) | (int(radii[1] > 0) << 2)
        cfg.cone_one_edge = rank.get(('cone', 1), 0xFFFFFFFF)
        cfg.fixed_pull_cap = self.fixed_pull_cap
        cfg.moving_cut_cap = self.moving_cut_cap
        cfg.fixed_pull_slot[:] = [0xFFFFFFFF] * MI.MAX_EDGES
        cfg.moving_cut_slot[:] = [0xFFFFFFFF] * MI.MAX_EDGES
        classes = {}
        for name, index in rank.items():
            if isinstance(name, tuple) and name[0] == 'voxel':
                cfg.edge_flags[index] = 1
            elif isinstance(name, tuple) and name[0] == 'rectangle':
                cfg.edge_flags[index] = 4 | (name[1] << 8) | (name[2] << 10)
            elif name in self.fixed_cut_names:
                cfg.edge_flags[index] = MI.EDGE_IS_FIXED_PLANE_CUT
            key = plane_keys.get(name)
            if key is not None:
                cfg.equiv_class[index] = classes.setdefault(key, len(classes) + 1)
            paths = iface_paths.get(name)
            if paths:
                _native_bits(cfg.ray_compat[index], (rank[e] for e, ep in ray_paths.items() if e in rank and paths & ep))
        for slot, (index, _nj, _no, _sg, _ho) in enumerate(self.fixed_pull_specs):
            cfg.edge_flags[index] |= MI.EDGE_HAS_FIXED_PULL
            cfg.fixed_pull_slot[index] = slot
        for slot, (index, mode, _sign, _ra, _rb) in enumerate(self.moving_cut_specs):
            cfg.edge_flags[index] |= MI.EDGE_HAS_MOVING_CUT | (MI.EDGE_TWO_RAY_CUT if mode == 1 else 0)
            cfg.moving_cut_slot[index] = slot
        cfg.init_poly_n = len(polygon)
        for i, (x, y, active) in enumerate(polygon):
            np.copyto(_native_view(cfg.init_poly_x[i]), x)
            np.copyto(_native_view(cfg.init_poly_y[i]), y)
            _native_bits(cfg.init_poly_active[i], map(rank.__getitem__, active))
        for axis, pair in enumerate(rectangle):
            for end, q in enumerate(pair):
                backend.constant_q(q, _native_view(cfg.rect_authority[axis][end]))
        for side, r2 in zip(('top', 'bot'), radii, strict=True):
            if r2 > 0:
                iv = _native_view(getattr(cfg, side + '_r2_iv'), (2, R))
                backend.point_q(r2, iv)
                backend.point_q(r2 / Q(3), _native_view(getattr(cfg, side + '_r2_third_iv'), (2, R)))
                backend.jet_sqrt(backend.jet_constant_iv(iv), _native_view(getattr(cfg, side + '_radius_jet')))
        backend.point_q(Q(1, 6), _native_view(cfg.one_sixth_iv, (2, R)))
        return cfg

    def __len__(self):
        return self.count.value

    def _scratch(self):
        data = self.data = MI.AtlasLeafPassInput()
        self.req = MI.AtlasYieldReq()
        answer = self.answer = MI.AtlasYieldReply()
        self.count = MI.U()
        self.coeff, self.deriv = (MI.AtlasJet80 * 2)(), (MI.AtlasJet80 * 2)()
        self.weights = (MI.AtlasDecIv80 * (ORDER // 2 + 1))()
        self._last_radius = None
        self.pairs = (MI.AtlasDecIv80 * 2)()
        self.chart_in, self.chart_out = MI.AtlasChartIn(), MI.AtlasChartOut()
        self.line_tmp = (MI.AtlasJet80 * 3)()
        return data, answer

    @contextmanager
    def scope(self, resource):
        optional = getattr(resource, 'try_reserve', None)
        if optional is None or not self.size:
            yield
            return
        charge = self.size + MI.STACK_ALLOWANCE + self.extra
        # Headroom is a scheduling hint. Only the actual arena is admitted
        # atomically and included in the ledger peak.
        if getattr(resource, 'available_bytes', 0) < charge + (8 << 20):
            yield
            return
        with optional(charge, category='moving-interface-native-arena') as admitted:
            if not admitted:
                yield
                return
            try:
                slab = self.slab = ctypes.create_string_buffer(self.size)
                _native_status(self.dll.atlas_mi_arena_init(slab, self.size, self._configure()))
                data, answer = self._scratch()
                for name, line in self.constant_lines.items():
                    index = self.rank[name]
                    for dst, src in zip(answer.line_out, line, strict=True):
                        np.copyto(_native_view(dst), src)
                    _native_status(self.dll.atlas_mi_arena_set_line(slab, index, answer.line_out))
                    _native_bits(data.preloaded_mask, (index,))
                if self.fixed_pull_cap:
                    spec = MI.AtlasFixedPullSpec()
                    for slot, (_idx, normal_jets, neg_off_iv, sign, has_off) in enumerate(self.fixed_pull_specs):
                        for dst, src in zip(spec.normal, normal_jets, strict=True):
                            np.copyto(_native_view(dst), src)
                        if has_off and neg_off_iv is not None:
                            np.copyto(_native_view(spec.neg_offset, (2, R)), neg_off_iv)
                        spec.sign = int(sign)
                        spec.has_offset = int(bool(has_off))
                        _native_status(self.dll.atlas_mi_arena_set_fixed_pull(slab, slot, spec))
                if self.moving_cut_cap:
                    mc_spec = MI.AtlasMovingCutSpec()
                    for slot, (_idx, mode, sign, ra, rb) in enumerate(self.moving_cut_specs):
                        np.copyto(_native_view(mc_spec.rates_a, (3, 2, R)), ra)
                        if mode == 1 and rb is not None:
                            np.copyto(_native_view(mc_spec.rates_b, (3, 2, R)), rb)
                        else:
                            _native_view(mc_spec.rates_b, (3, 2, R)).fill(0)
                        mc_spec.sign = int(sign)
                        mc_spec.mode = int(mode)
                        mc_spec.has_offset = 0
                        _native_status(self.dll.atlas_mi_arena_set_moving_cut(slab, slot, mc_spec))
                yield self
            finally:
                self.slab = self.data = self.req = self.answer = self.count = None
                self.coeff = self.deriv = self.weights = self.pairs = None
                self.chart_in = self.chart_out = self.line_tmp = None

    def _prepare_pass(self, interval, bounds, signs, *, start=False, skip_pull_edges=()):
        data, slab = self.data, self.slab
        if data is None or slab is None:
            raise RuntimeError('MI native leaf arena is inactive')
        data.pass_kind = int(interval)
        data.bounds0_zero, data.bounds_point = bounds[0] == 0, bounds[0] >= bounds[1]
        data.has_known = bool(signs)
        data.pass_skip_pull_mask.w[0] = 0
        data.pass_skip_pull_mask.w[1] = 0
        data.pass_skip_pull_mask.w[2] = 0
        data.pass_skip_pull_mask.w[3] = 0
        if skip_pull_edges:
            _native_bits(data.pass_skip_pull_mask, (self.rank[e] for e in skip_pull_edges))
        data.pass_flags = MI.PASS_IS_START if start else 0
        return slab, data

    def _finish_begin(self, slab, signs) -> None:
        for (edge, index, count), sign in signs.items():
            _native_status(self.dll.atlas_mi_arena_set_sign(slab, self.rank[edge], index, count, int(sign)))

    def begin(self, interval, bounds, velocity, signs, *, start=False, e1=None, e2=None, cone1=None, skip_pull_edges=()):
        slab, data = self._prepare_pass(interval, bounds, signs, start=start, skip_pull_edges=skip_pull_edges)
        for dst, src in zip(data.velocity, velocity, strict=True):
            np.copyto(_native_view(dst), src)
        flags = data.pass_flags
        if e1 is not None and e2 is not None:
            for dst, src in zip(data.e1, e1, strict=True):
                np.copyto(_native_view(dst), src)
            for dst, src in zip(data.e2, e2, strict=True):
                np.copyto(_native_view(dst), src)
            flags |= MI.PASS_HAS_E1_E2
        if cone1 is not None:
            for dst, src in zip(data.cone1, cone1, strict=True):
                np.copyto(_native_view(dst), src)
            flags |= MI.PASS_HAS_CONE1
        data.pass_flags = flags
        _native_status(self.dll.atlas_mi_leaf_begin(slab, data))
        self._finish_begin(slab, signs)

    def begin_from_chart(self, interval, bounds, signs, *, start=False, skip_pull_edges=()):
        chart_out = self.chart_out
        if chart_out is None:
            raise RuntimeError('MI native leaf arena is inactive')
        slab, data = self._prepare_pass(interval, bounds, signs, start=start, skip_pull_edges=skip_pull_edges)
        _native_status(self.dll.atlas_mi_leaf_begin_from_chart(slab, data, chart_out))
        self._finish_begin(slab, signs)

    def outputs(self, midpoint):
        jets = self.coeff if midpoint else self.deriv
        slab = self.slab
        if jets is None or slab is None:
            raise RuntimeError('MI native leaf arena is inactive')
        _native_status(self.dll.atlas_mi_leaf_outputs(slab, jets[0], jets[1], self.count))
        return _native_view(jets[0]), _native_view(jets[1])

    def enclose(self, original, radius):
        coeff, deriv = self.coeff, self.deriv
        weights, pairs = self.weights, self.pairs
        if coeff is None or deriv is None or weights is None or pairs is None:
            raise RuntimeError('MI native leaf arena is inactive')
        if radius != self._last_radius:
            self._last_radius = None
            for k, weight in zip(range(0, N1, 2), weights, strict=True):
                self.backend.point_q(2 * radius ** (k + 1) / Q(k + 1), _native_view(weight, (2, R)))
            self._last_radius = radius
        status = self.dll.atlas_mi_enclose_leaf(coeff, deriv, weights, weights[-1], pairs)
        if status == FALLBACK:
            return None
        _native_status(status)
        as_q = self.backend.rec_to_q
        return tuple((max(old[0], as_q(iv[0])), min(old[1], as_q(iv[1])))
                     for old, iv in zip(original, _native_view(pairs, (2, 2, R)), strict=True))


def make_leaf_evaluator(
    *,
    layer,
    first,
    second,
    outward_sign,
    omega,
    constraints,
    cut_specs,
    cut_signs,
    fixed,
    rectangle,
    clip_edges,
    ordered_all,
    ordered_rank,
    ordered_sections,
    ordered_voxels,
    unique_ordered_cuts,
    edge_order,
    path_record,
    interface_record,
    physical_plane_keys,
    ray_paths,
    iface_ray_paths,
    axial_planes,
    ray_rates,
    factor_all_none,
    factor_cache,
    fixed_lines,
    corner_cache,
    ray_prefix,
    coincident_start,
    exact_start_zero,
    exact_coefficients,
    numerator_exact,
    J,
    arena,
    backend: FastLimbBackend | None = None,
    _selected_backends=None,
):
    """Build ``(eval_leaf, enclose_leaf)`` over prepared ``IM.integrate`` state."""
    if backend is not None:
        # Explicit backends belong to the cache self-test, without native dispatch.
        be, dll = backend, None
    elif _selected_backends is not None:
        be, dll = _selected_backends
    else:
        be, dll = _get_backend(), MI.selected()
    limb_ikey = _limb_interval_key(J)
    top_r2 = layer.top_radius_m ** 2
    bottom_r2 = layer.bottom_radius_m ** 2
    cone_zero_line = (be._zero_jet, be.constant_q(1), be._zero_jet)
    rectangle_lines = {
        ('rectangle', axis, end): tuple(
            be.constant_q(q) if q else be._zero_jet
            for q in ((1, 0, -rectangle[axis][end]) if axis == 0 else (0, 1, -rectangle[axis][end]))
        )
        for axis in range(2) for end in range(2)
    }
    fixed_jets = tuple(
        (i, tuple(be.constant_q(q) if q else be._zero_jet for q in normal), offset)
        for i, (normal, offset) in enumerate(fixed)
    )
    initial_polygon = tuple(
        (
            be.constant_q(u),
            be.constant_q(v),
            frozenset(
                ('rectangle', axis, end)
                for axis, q in enumerate((u, v))
                for end in range(2)
                if q == rectangle[axis][end]
            ),
        )
        for u, v in W._rectangle(rectangle)
    )
    chart_prep = _ChartPrep(be, first, second, omega, outward_sign)
    cut_prep = {name: _CutPrep(be, constraint) for name, (_s, constraint) in cut_specs.items()}
    fixed_cut_normals = {}
    fixed_cut_names = set()
    fixed_pull_specs = []
    moving_cut_specs = []
    if len(ordered_all) < MI.MAX_EDGES:
        for i, normal_jets, offset in fixed_jets:
            vname = ('voxel', i)
            idx = ordered_rank.get(vname)
            if idx is not None:
                off_iv = _try_point_iv(be, -offset) if offset else None
                if not offset or off_iv is not None:
                    fixed_pull_specs.append((idx, normal_jets, off_iv, 1, int(bool(offset))))
        for name, (sign, _constraint) in cut_specs.items():
            prep = cut_prep[name]
            if prep.kind == 'fixed-plane':
                fixed_cut_names.add(name)
                if prep.fixed_normal_jets is not None:
                    fixed_cut_normals[name] = prep.fixed_normal_jets
                    idx = ordered_rank.get(name)
                    if idx is not None and sign in (-1, 1):
                        off_iv = _try_point_iv(be, -prep.fixed_offset) if prep.fixed_offset else None
                        if not prep.fixed_offset or off_iv is not None:
                            fixed_pull_specs.append((idx, prep.fixed_normal_jets, off_iv, sign, int(bool(prep.fixed_offset))))
            elif sign in (-1, 1):
                idx = ordered_rank.get(name)
                if idx is None:
                    continue
                if prep.path is not None:
                    mc_mode, rates_a, rates_b = 0, prep.path_omega_iv, None
                elif prep.kind == 'snapshot-rotated':
                    mc_mode, rates_a, rates_b = 0, prep.snap_omega_iv, None
                elif prep.kind == 'moving-ray-edge' and prep.edge_rays is not None and len(prep.edge_rays) == 2:
                    mc_mode, rates_a, rates_b = 1, prep.edge_rays[0][3], prep.edge_rays[1][3]
                else:
                    continue
                if rates_a is None or (mc_mode == 1 and rates_b is None):
                    continue
                prep.moving_cut_slot = len(moving_cut_specs)
                moving_cut_specs.append((idx, mc_mode, sign, rates_a, rates_b))

    native = None
    if dll is not None and len(ordered_all) < MI.MAX_EDGES and len(clip_edges) <= MI.MAX_EDGES:
        native = _NativeLeaf(dll, (*ordered_all, T._PHYSICAL_ORIGIN), ordered_rank, clip_edges,
                             initial_polygon, rectangle, (top_r2, bottom_r2), physical_plane_keys,
                             iface_ray_paths, ray_paths, be, {('cone', 0): cone_zero_line, **rectangle_lines},
                             fixed_pull_specs=fixed_pull_specs, moving_cut_specs=moving_cut_specs,
                             fixed_cut_names=fixed_cut_names)
    backend = be  # keep internal helpers referencing ``backend`` unchanged
    snap_cache: dict[Any, tuple[Any, Any, tuple[int, ...]]] = {}
    snap_stack: ExitStack | None = None
    snap_resource: Any = None

    def _limb_reduced_normal(found, normal, face, rates, bounds, cache, *, v4_dll=None):
        scale, _, rate = found
        with arena.resource.reserve(65536 + 8192 * N1, category='moving-interface-reduced-line'):
            arena.work(32 * N1 ** 2)
            if bounds[0] > 0:
                difference = tuple(backend.jet_sub(x, backend.jet_scale_q(y, scale)) for x, y in zip(normal, face['normal'], strict=True))
                time_jet = new_owning_jet()
                np.copyto(time_jet[0], backend.point_q(bounds[0]))
                np.copyto(time_jet[1], backend._one_iv)
                return tuple(backend.jet_div(x, time_jet) for x in difference)
            if 'rate' not in cache:
                arena.work(192 * N1 ** 2)
                wa, wb = (tuple(backend.constant_q(q) for q in w) for w in rates)
                a, b = face['a'], face['b']
                c_left = _fast_cross3(backend, _fast_cross3(backend, wa, a, dll=v4_dll), b, dll=v4_dll)
                c_right = _fast_cross3(backend, a, _fast_cross3(backend, wb, b, dll=v4_dll), dll=v4_dll)
                cache['rate'] = tuple(backend.jet_add(x, y) for x, y in zip(c_left, c_right, strict=True))
            own = (backend._zero_jet, backend._zero_jet, backend._zero_jet)
            if any(rate):
                own = _fast_cross3(backend, tuple(backend.constant_q(q) for q in rate), normal, dll=v4_dll)
            derivative = tuple(backend.jet_sub(x, backend.jet_scale_q(y, scale)) for x, y in zip(own, cache['rate'], strict=True))
            out = []
            for c in derivative:
                arr = new_owning_jet()
                for k in range(N1):
                    backend.iv_mul(c[k], backend.point_q(Q(1, k + 1)), arr[k])
                out.append(arr)
            return tuple(out)

    # Preallocated scalar scratch for guard() mean-value form
    _g_prod = np.zeros((2, R), dtype=np.int64)
    _g_mean = np.zeros((2, R), dtype=np.int64)
    _g_pair = np.zeros((2, R), dtype=np.int64)

    def eval_leaf(bounds, reference, time_radius=None, known=None, event=None, start=False):
        active_native = native if (native is not None and native.slab is not None) else None
        active_v4 = active_native.dll if active_native is not None else None
        active_slab = active_native.slab if active_native is not None else None
        active_data = active_native.data if active_native is not None else None
        active_req = active_native.req if active_native is not None else None
        active_answer = active_native.answer if active_native is not None else None
        active_line_tmp = active_native.line_tmp if active_native is not None else None
        use_rot_table = active_native is None
        e1, e2, cone, velocity, scales = _limb_chart(
            backend, first, second, omega, outward_sign, bounds, J, arena, preposed=ray_prefix, ikey=limb_ikey,
            chart_prep=chart_prep,
            chart_in=active_native.chart_in if active_native is not None else None,
            chart_out=active_native.chart_out if active_native is not None else None,
            dll=active_v4,
            use_table=use_rot_table,
            clone_outputs=use_rot_table,
        )
        chart_out = active_native.chart_out if active_native is not None else None
        active_chart_live = (
            chart_out is not None
            and e1[0].ctypes.data == ctypes.addressof(chart_out.e1[0])
        )
        # The native zero-velocity stage also resets the prior midpoint's references.
        is_zero_vel = (
            bool(chart_out.vel_is_zero)
            if active_chart_live and chart_out is not None
            else (backend.jet_is_zero(velocity[0]) and backend.jet_is_zero(velocity[1]))
        )
        if is_zero_vel:
            if active_native is not None and active_slab is not None and active_req is not None:
                # STAGE_CHECK_ZERO_VEL consumes neither displacement nor signs.
                if active_chart_live:
                    active_native.begin_from_chart(time_radius is not None, bounds, {}, start=start)
                else:
                    active_native.begin(time_radius is not None, bounds, velocity, {}, start=start)
                _native_status(active_native.dll.atlas_mi_leaf_step(active_slab, None, active_req))
                return active_native.outputs(time_radius is None)
            return backend._zero_jet, backend._zero_jet

        face_jets, rate_cache = {}, {}
        lines = {('cone', 0): cone_zero_line, ('cone', 1): cone}
        if active_native is None:
            lines.update(rectangle_lines)

        def pull(normal, offset):
            c_off = backend.constant_q(-offset) if offset else backend._zero_jet
            return backend.dot3(normal, e1), backend.dot3(normal, e2), c_off

        def reduced(name):
            return coincident_start(name) if start else None

        def reduced_line(name, normal, sign):
            found = reduced(name)
            if found is None:
                return None
            if not face_jets:
                fa, fb = (
                    _limb_ray(backend, ray, bounds, J, arena, preposed=ray_prefix(i),
                              ikey=limb_ikey, dll=active_v4, use_table=use_rot_table)
                    for i, ray in enumerate((first, second))
                )
                face_jets.update(a=fa, b=fb, normal=_fast_cross3(backend, fa, fb, dll=active_v4))
            vector = _limb_reduced_normal(found, normal, face_jets, ray_rates, bounds, rate_cache, v4_dll=active_v4)
            return (*(backend.jet_scale_q(backend.dot3(vector, axis), sign) for axis in (e1, e2)), backend._zero_jet)

        voxel_specs = {}
        skip_pull_edges = []
        for i, jets, offset in fixed_jets:
            vname = ('voxel', i)
            red = reduced_line(vname, jets, 1)
            if red is not None:
                lines[vname] = red
                if active_native is not None:
                    skip_pull_edges.append(vname)
            else:
                voxel_specs[vname] = (jets, offset)

        world_normals = {}
        _last_posed: tuple[Any, ...] | None = None

        def _pack_line_reply(reply_obj, vecs, rflags, off_iv=None):
            for dst, jet in zip(reply_obj.line_out, vecs, strict=True):
                np.copyto(_native_view(dst), jet)
            if off_iv is not None:
                np.copyto(_native_view(reply_obj.offset_iv, (2, R)), off_iv)
            reply_obj.flags = rflags

        def _pose_moving_cut(name, prep) -> tuple[int, Any, Any, Any, tuple[Any, Any]]:
            if prep.path is not None:
                _normal, theta, omega_cut = prep.path
                if prep.path_any_theta:
                    mkey = prep.path_theta_key
                    memo = getattr(arena, '_wp23_rotation_memo', None)
                    hit = (
                        memo.get(mkey)
                        if (memo is not None and mkey is not None and D._exact_backend.library() is not None)
                        else None
                    )
                    if hit is not None:
                        vector, cnts = hit
                        if cnts:
                            D._replay(arena, cnts)
                    else:
                        vector = D._rotation_boxes(prep.path_vec, theta, _Q1, _Q1, T.POSE_LEVEL, arena)
                else:
                    vector = prep.path_vec
                posed_a = D._rotation_boxes(vector, omega_cut, bounds[0], bounds[1], T.POSE_LEVEL, arena)
                return 0, posed_a, None, _Q0, (omega_cut, None)
            if prep.kind == 'snapshot-rotated':
                skey = prep.snap_rot_key
                if skey is not None:
                    memo = getattr(arena, '_wp23_rotation_memo', None)
                    hit = memo.get(skey) if (memo is not None and D._exact_backend.library() is not None) else None
                    if hit is not None:
                        vector, cnts = hit
                        if cnts:
                            D._replay(arena, cnts)
                    else:
                        vector = D._rotation_boxes(skey[0], skey[1], prep.snap_at, prep.snap_at, T.POSE_LEVEL, arena)
                    offset = _Q0
                else:
                    cached = snap_cache.get(name)
                    if cached is not None:
                        vector, offset, cnts = cached
                        if cnts:
                            D._replay(arena, cnts)
                    else:
                        lib = D._exact_backend.library()
                        memo = getattr(arena, '_wp23_rotation_memo', None)
                        is_fixed_inner = isinstance(prep.snap_inner, dict) and prep.snap_inner.get('kind') == 'fixed-plane'
                        active_stack = snap_stack
                        active_res = snap_resource
                        optional = (
                            getattr(active_res, 'try_reserve', None)
                            if (active_stack is not None and active_res is not None)
                            else None
                        )
                        if (
                            optional is not None
                            and active_stack is not None
                            and (is_fixed_inner or (lib is not None and (memo is None or len(memo) < D._WP23_MEMO_LIMIT)))
                        ):
                            charges = IM._RotationCharges(arena)
                            vector, offset = D._constraint_boxes(prep.snap_inner, prep.snap_at, prep.snap_at, T.POSE_LEVEL, charges)
                            memo2 = getattr(arena, '_wp23_rotation_memo', None)
                            if is_fixed_inner or (memo2 is not None and len(memo2) < D._WP23_MEMO_LIMIT):
                                cnts = tuple(charges.counts)
                                size = _snap_cache_entry_bytes(name, vector, offset, cnts)
                                with ExitStack() as admission:
                                    if admission.enter_context(optional(size, category='moving-interface-snapshot-cache')):
                                        active_stack.enter_context(admission.pop_all())
                                        snap_cache[name] = (vector, offset, cnts)
                        else:
                            vector, offset = D._constraint_boxes(prep.snap_inner, prep.snap_at, prep.snap_at, T.POSE_LEVEL, arena)
                posed_a = D._rotation_boxes(vector, prep.snap_omega, bounds[0], bounds[1], T.POSE_LEVEL, arena)
                return 0, posed_a, None, offset, (prep.snap_omega, None)
            if prep.kind == 'moving-ray-edge':
                posed_pair = []
                omegas = []
                for vec_q_box, hist, omega_ray, _riv in prep.edge_rays:
                    vec = vec_q_box
                    for w, dt in hist:
                        vec = D._rotation_boxes(vec, w, dt, dt, T.POSE_LEVEL, arena)
                    posed_pair.append(D._rotation_boxes(vec, omega_ray, bounds[0], bounds[1], T.POSE_LEVEL, arena))
                    omegas.append(omega_ray)
                return 1, posed_pair[0], posed_pair[1], Q(0), (omegas[0], omegas[1])
            raise V.VolumeError('unsupported physical moving-plane record')

        def _materialize_cut_normal(mode, posed_a, posed_b, omegas):
            if mode == 0:
                return _limb_rotated_from_posed(backend, posed_a, omegas[0])
            ray0 = _limb_rotated_from_posed(backend, posed_a, omegas[0])
            ray1 = _limb_rotated_from_posed(backend, posed_b, omegas[1])
            return _fast_cross3(backend, ray0, ray1, dll=active_v4)

        def line_for(name, *, native_reply=None, need_fallback=False):
            nonlocal _last_posed
            if need_fallback:
                lp = _last_posed
                _last_posed = None
                if lp is None or lp[0] != name:
                    raise RuntimeError(f'unexpected MI fallback replay for edge {name!r}')
                _, mode, posed_a, posed_b, offset, omegas, sign = lp
                normal = _materialize_cut_normal(mode, posed_a, posed_b, omegas)
                world_normals[name] = normal
            else:
                _last_posed = None
                res = lines.get(name)
                if res is None and isinstance(name, tuple):
                    if name[0] == 'flow':
                        s = name[1]
                        res = (*tuple(backend.jet_scale_q(q, s) for q in velocity), backend._zero_jet)
                    else:
                        jets, offset = voxel_specs[name]
                        res = pull(jets, offset)
                    lines[name] = res
                if res is not None:
                    if native_reply is not None:
                        _pack_line_reply(native_reply, res, 2 | (32 if start and coincident_start(name) is not None else 0))
                    return res
                sign, constraint = cut_specs[name]
                prep = cut_prep[name]
                offset: Any
                if active_native is None or prep.kind == 'fixed-plane':
                    normal, offset = _limb_normal(
                        backend, constraint, bounds, J, arena,
                        path=prep.path, ckey=prep.ckey, prep=prep, ikey=limb_ikey, dll=active_v4,
                        use_table=use_rot_table,
                    )
                    world_normals[name] = normal
                else:
                    mode, posed_a, posed_b, offset, omegas = _pose_moving_cut(name, prep)
                    is_coincident = bool(start and coincident_start(name) is not None)
                    if not is_coincident and prep.moving_cut_slot is not None and native_reply is not None:
                        pa_view = _native_view(native_reply.posed_a, (3, 2, R))
                        pose_ok = all(_try_pair_iv(backend, lo, hi, pa_view[j]) for j, (lo, hi) in enumerate(posed_a))
                        if pose_ok and mode == 1:
                            if posed_b is None:
                                pose_ok = False
                            else:
                                pb_view = _native_view(native_reply.posed_b, (3, 2, R))
                                pose_ok = all(_try_pair_iv(backend, lo, hi, pb_view[j]) for j, (lo, hi) in enumerate(posed_b))
                        off_iv = None
                        if pose_ok and offset:
                            off_iv = _try_point_iv(backend, -offset)
                            if off_iv is None:
                                pose_ok = False
                        if pose_ok:
                            rflags = MI.REPLY_POSED_RAYS if mode == 1 else MI.REPLY_POSED_NORMAL
                            if off_iv is not None:
                                np.copyto(_native_view(native_reply.offset_iv, (2, R)), off_iv)
                                rflags |= MI.REPLY_HAS_OFFSET
                            native_reply.flags = rflags
                            _last_posed = (name, mode, posed_a, posed_b, offset, omegas, sign)
                            return None
                    normal = _materialize_cut_normal(mode, posed_a, posed_b, omegas)
                    world_normals[name] = normal
            red = reduced_line(name, normal, sign)
            if red is not None:
                lines[name] = red
                if native_reply is not None:
                    _pack_line_reply(native_reply, red, 2 | 32)
                return red
            if native_reply is not None and sign in (-1, 1):
                off_iv = _try_point_iv(backend, -offset) if offset else None
                if not offset or off_iv is not None:
                    rflags = MI.REPLY_WORLD_NORMAL_ONLY | (MI.REPLY_NEG_SIGN if sign == -1 else 0)
                    if off_iv is not None:
                        rflags |= MI.REPLY_HAS_OFFSET
                    _pack_line_reply(native_reply, normal, rflags, off_iv)
                    return normal
            res = tuple(backend.jet_scale_q(q, sign) for q in pull(normal, offset))
            lines[name] = res
            if native_reply is not None:
                _pack_line_reply(native_reply, res, 2)
            return res

        def get_line(edge):
            res = lines.get(edge)
            if res is not None:
                return res
            if active_native is not None and active_slab is not None and active_line_tmp is not None:
                st = active_native.dll.atlas_mi_arena_get_line(active_slab, active_native.rank[edge], active_line_tmp)
                if st == OK:
                    res = tuple(clone_owning_jet(_native_view(x)) for x in active_line_tmp)
                    lines[edge] = res
                    return res
                if st != MI.NOT_READY:
                    _native_status(st)
            return line_for(edge)

        signs = dict(known or ())
        bounds0_zero = (bounds[0] == 0)
        bounds_point = (bounds[0] >= bounds[1])
        if time_radius is not None:
            if active_data is not None:
                disp_iv = _native_view(active_data.disp_iv, (2, R))
            else:
                disp_iv = np.empty((2, R), dtype=np.int64)
            np.copyto(disp_iv[0], backend.point_q(-time_radius)[0])
            np.copyto(disp_iv[1], backend.point_q(time_radius)[1])
        else:
            disp_iv = None

        rearrange_active_cache = {}
        predicate_factors = {}
        world_intersections = {}
        face_normal = world_rays = None
        clipping: list[Any] = [None]
        d_e1_lazy = d_e2_lazy = d_scales_lazy = None

        def dec_scales():
            nonlocal d_scales_lazy
            if d_scales_lazy is None:
                d_scales_lazy = tuple(backend.arr_to_jet(s) for s in scales)
            return d_scales_lazy

        def rearrange(name, active, value):
            nonlocal face_normal, world_rays
            if not start:
                if not backend.iv_straddles_zero(value[0]) or name not in cut_specs:
                    return value
            else:
                if name not in cut_specs or coincident_start(name) is not None:
                    return value
                if not backend.iv_straddles_zero(value[0]):
                    return value
            na_key = (name, active)
            if na_key in factor_all_none:
                return value
            cached_edges = rearrange_active_cache.get(active)
            if cached_edges is None:
                cut_edges = tuple(e for e in unique_ordered_cuts if e in active)
                section_edges = tuple(s for s in ordered_sections if s in active)
                cached_edges = rearrange_active_cache[active] = (cut_edges, section_edges)
            else:
                cut_edges, section_edges = cached_edges
            if not cut_edges or not section_edges:
                factor_all_none.add(na_key)
                return value
            any_factor = False
            for edge in cut_edges:
                for section in section_edges:
                    key = name, edge, section
                    if key not in factor_cache:
                        factor_cache[key] = IM._common_plane_factor(
                            constraints[name], constraints[edge], first, second,
                            fixed[section[1]] if section[0] == 'voxel' else None, arena,
                        )
                        arena.keep((), 4)
                    factor = factor_cache[key]
                    if factor is None:
                        continue
                    any_factor = True
                    if key not in predicate_factors:
                        try:
                            if face_normal is None:
                                world_rays = tuple(
                                    _limb_ray(backend, ray, bounds, J, arena, preposed=ray_prefix(i),
                                              ikey=limb_ikey, dll=active_v4, use_table=use_rot_table)
                                    for i, ray in enumerate((first, second))
                                )
                                face_normal = _fast_cross3(backend, *world_rays, dll=active_v4)
                            cut_norm = world_normals.get(edge)
                            if cut_norm is None:
                                cut_norm = fixed_cut_normals.get(edge)
                            if cut_norm is None and active_native is not None and active_slab is not None and active_line_tmp is not None:
                                st_wn = active_native.dll.atlas_mi_arena_get_world_normal(
                                    active_slab, active_native.rank[edge], active_line_tmp,
                                )
                                if st_wn == OK:
                                    cut_norm = tuple(clone_owning_jet(_native_view(x)) for x in active_line_tmp)
                                    world_normals[edge] = cut_norm
                                elif st_wn != MI.NOT_READY:
                                    _native_status(st_wn)
                            if cut_norm is None:
                                _ep = cut_prep[edge]
                                cut_norm = _limb_normal(
                                    backend, cut_specs[edge][1], bounds, J, arena,
                                    path=_ep.path, ckey=_ep.ckey, prep=_ep, ikey=limb_ikey,
                                    dll=active_v4, use_table=use_rot_table,
                                )[0]
                                world_normals[edge] = cut_norm
                            direction = _fast_cross3(backend, cut_norm, face_normal, dll=active_v4)
                            scale = None
                            if section[0] == 'voxel':
                                q_vec = tuple(backend.constant_q(x) for x in fixed[section[1]][0])
                            else:
                                axis, end = section[1:]
                                q_vec = world_rays[0] if axis == 0 else _fast_cross3(backend, face_normal, world_rays[0], dll=active_v4)
                                scale_base = scales[0] if axis == 0 else backend.jet_mul(*scales)
                                scale = backend.jet_scale_q(scale_base, rectangle[axis][end])
                            denominator = backend.dot3((q_vec[0], q_vec[1], q_vec[2]), direction)
                            if backend.iv_straddles_zero(denominator[0]):
                                raise _Branch()
                            sign_val = cut_signs[name]
                            p_vec, b_vec, delta_vec, d_val = factor
                            with arena.resource.reserve(65536, category='moving-interface-factor-jets'):
                                arena.work(96 * N1 ** 2)
                                rel = _limb_rotated(
                                    backend, tuple((q, q) for q in b_vec), delta_vec, bounds,
                                    J, arena, ikey=limb_ikey, dll=active_v4, use_table=use_rot_table,
                                )
                                num = backend.dot3(tuple(backend.constant_q(q) for q in p_vec), rel)
                                pred = backend.jet_scale_q(backend.jet_div(num, denominator), sign_val * d_val)
                                if scale is not None:
                                    pred = backend.jet_mul(pred, scale)
                            predicate_factors[key] = pred
                            arena.keep(backend.arr_to_q_tuple(pred), ORDER + 2)
                        except _Branch:
                            predicate_factors[key] = None
                    if predicate_factors[key] is not None:
                        value = backend.jet_intersect(value, predicate_factors[key])
            if not any_factor:
                factor_all_none.add(na_key)
            return value

        def removable_world_crossing(name, active):
            nonlocal d_e1_lazy, d_e2_lazy
            if not isinstance(name, tuple) or name[0] != 'voxel':
                return None
            for edge in ordered_voxels:
                if edge not in active or edge == name:
                    continue
                key = tuple(sorted((name[1], edge[1])))
                if key not in fixed_lines:
                    fixed_lines[key] = IM._fixed_world_line(*(fixed[i] for i in key), arena)
                line_val = fixed_lines[key]
                if line_val is None:
                    continue
                if key not in world_intersections:
                    world = RI.intersect_world_line(interface_record, *line_val, bounds, J, arena)
                    if world is None:
                        world = RI.intersect_world_line_reduced(interface_record, *line_val, bounds, J, arena)
                    if world is None:
                        projected = None
                    else:
                        if d_e1_lazy is None:
                            d_e1_lazy = tuple(backend.arr_to_jet(x) for x in e1)
                            d_e2_lazy = tuple(backend.arr_to_jet(x) for x in e2)
                        d_proj = tuple(IM._dot(world, axis, J) for axis in (d_e1_lazy, d_e2_lazy))
                        arena.keep(tuple(Q(q) for coord in d_proj for pair in coord for q in pair), 2 * N1)
                        projected = tuple(backend.require_jet_arr(coord) for coord in d_proj)
                    world_intersections[key] = projected
                if world_intersections[key] is not None:
                    return world_intersections[key]
            return None

        wide = {}

        def wide_jet(name):
            if name not in wide:
                span = (Q(0), bounds[1])
                if name == ('interface',):
                    found = T._normal(interface_record, span, J, arena, preposed_rays=ray_prefix)
                elif isinstance(name, tuple) and name[0] == 'cone':
                    found = T._cross(
                        wide_jet(('interface',))[0],
                        IM._ray((first, second)[name[1]], span, J, arena, preposed=ray_prefix(name[1])),
                        J,
                    ), Q(0)
                else:
                    found = T._normal(path_record['constraints'][name], span, J, arena)
                wide[name] = found
            return wide[name]

        def numerator_event(identity, active):
            exact = numerator_exact(identity, active)
            if exact is None:
                return None
            (one, two), g, det = exact
            with arena.resource.reserve(65536 + 8192 * N1, category='moving-interface-numerator-jets'), \
                    V._work((*g, *det), arena.resource, pairs=8 * N1, convert_values=False):
                arena.work(256 * N1 ** 2)
                new, face, a, b = (wide_jet(n) for n in (identity, ('interface',), one, two))
                bn, na = T._cross(b[0], face[0], J), T._cross(face[0], a[0], J)
                determinant = IM._dot(a[0], bn, J)
                point = tuple(J.add(J.scale(x, a[1]), J.scale(y, b[1])) for x, y in zip(bn, na, strict=True))
                sign_val = cut_signs.get(identity, 1)
                numerator = J.scale(J.sub(IM._dot(new[0], point, J), J.scale(determinant, new[1])), sign_val)
                span = (J.I.point(bounds[0])[0], J.I.point(bounds[1])[1])
                bound = determinant[ORDER]
                for k in range(ORDER - 1, -1, -1):
                    bound = J.I.add(J.I.point(det[k]), J.I.mul(bound, span))
                if bound[0] <= 0 <= bound[1]:
                    return None

                def actual(val):
                    return None if val is None else (val if bound[0] > 0 else not val)

                model = tuple(J.I.point(q) for q in g)
                reach = IM._taylor_range(model, numerator, bounds[0], bounds[1], J)
                if reach[0] > 0 or reach[1] < 0:
                    return 'sign', actual(reach[0] > 0)
                found = IM._start_event(g, numerator, bounds[1], J)
                if found is not None and found[0] == 'sign':
                    return 'sign', actual(found[1])
                if found is not None:
                    _, root_first, root_last, before, after = found
                    if root_last < bounds[0]:
                        return None if after is None else ('sign', actual(after))
                    low, high = max(root_first, bounds[0]), min(root_last, bounds[1])
                    if low <= high and 2 * (high - low) < bounds[1] - bounds[0]:
                        down, up = IM._event_grid(low, high, bounds[0], bounds[1])
                        return (
                            'event', bounds[0] if down is None else down, up,
                            None if down is None else actual(before),
                            actual(after) if up < bounds[1] and root_last < bounds[1] else None,
                        )
                slope = IM._taylor_slope(model, numerator, bounds[0], bounds[1], J)
                found = IM._monotone_event(model, numerator, slope, bounds[0], bounds[1], J)
                if found is None:
                    return None
                return (
                    'event', found[0], found[1],
                    actual(found[2]) if found[0] > bounds[0] else None,
                    actual(not found[2]) if found[1] < bounds[1] else None,
                )

        def axial_sign(identity, index, active):
            for i in range(2):
                product = axial_planes.get((identity, i))
                if not product or ('cone', i) not in active or ('cone', 1 - i) in active:
                    continue
                orientation = cut_signs.get(identity, 1)
                if product * orientation > 0:
                    return True
                if backend.iv_is_pos(clipping[0][index][i][0]):
                    return False
            return None

        def authored_corner_limb(pt, active):
            corner = IM._rectangle_corner(active, rectangle)
            if corner is None:
                return None
            c0, c1 = backend.constant_q(corner[0]), backend.constant_q(corner[1])
            return corner if (backend.jet_equal(pt[0], c0) and backend.jet_equal(pt[1], c1)) else None

        def cone_corner(index, active):
            corner = authored_corner_limb(clipping[0][index], active)
            if corner is None:
                return False
            if corner not in corner_cache:
                corner_cache[corner] = IM._cone_corner_inside(first, second, *corner, arena)
                arena.keep(corner, 1)
            return corner_cache[corner]

        def ray_line_sign(identity, index, active):
            if isinstance(identity, tuple) and identity[0] == 'cone':
                return None
            held = ray_paths.get(identity, frozenset())
            for i in range(2):
                if not held & ray_paths[('cone', i)]:
                    continue
                arena.work(32 * N1)
                d_line = tuple(backend.arr_to_jet(x) for x in get_line(identity))
                d_cone_line = tuple(backend.arr_to_jet(x) for x in get_line(('cone', i)))
                pt = clipping[0][index]
                d_pt = (backend.arr_to_jet(pt[0]), backend.arr_to_jet(pt[1]), pt[2])
                found = IM._ray_line_sign(d_line, d_cone_line, d_pt, i, i == 1 and cone_corner(index, active), J)
                if found is not None:
                    return found
            return None

        def face_ray_sign(identity, index, active):
            return True if identity == ('cone', 1) and cone_corner(index, active) else ray_line_sign(identity, index, active)

        def decimal_guard(identity, index, active, key, value, midpoint, enclosure, zero_start, plain):
            d_val = backend.arr_to_jet(value)
            pair = (backend.from_rec(enclosure[0]), backend.from_rec(enclosure[1]))
            d_scales = dec_scales()

            def exact_prefix():
                exact = exact_coefficients(identity, active)
                return exact if plain else IM._reduced_prefix(exact)

            if zero_start:
                departure = J.I.mul((J.I.point(0)[0], J.I.point(bounds[1])[1]), d_val[1])
                pair = max(pair[0], departure[0]), min(pair[1], departure[1])
                if d_val[1][0] > 0:
                    signs[key] = True
                elif d_val[1][1] < 0:
                    signs[key] = False
                if key not in signs:
                    exact = exact_prefix()
                    if exact is not None:
                        coefficients, axis = exact
                        factor = J.constant(1) if axis is None else (d_scales[0] if axis == 0 else J.mul(*d_scales))
                        departure, open_sign = IM._scaled_departure(coefficients, d_val, factor, bounds[1], J)
                        if departure is not None:
                            pair = max(pair[0], departure[0]), min(pair[1], departure[1])
                        if open_sign is not None:
                            signs[key] = open_sign
            elif bounds0_zero and pair[0] < 0 <= pair[1]:
                exact = exact_prefix()
                if exact is not None and exact[0][0] != 0:
                    coefficients, axis = exact
                    factor = J.constant(1) if axis is None else (d_scales[0] if axis == 0 else J.mul(*d_scales))
                    with V._work(coefficients, arena.resource, convert_values=False):
                        enclosure, closed_sign = IM._initial_value_enclosure(coefficients, d_val, factor, bounds[1], J)
                    pair = max(pair[0], enclosure[0]), min(pair[1], enclosure[1])
                    if closed_sign is not None:
                        signs[key] = closed_sign
            if pair[0] < 0 <= pair[1] and key not in signs:
                axial = axial_sign(identity, index, active)
                if axial is not None:
                    signs[key] = axial
                    pair = (max(pair[0], Decimal(0)), pair[1]) if axial else (pair[0], min(pair[1], Decimal(0)))
                located = None
                if pair[0] < 0 <= pair[1] and key not in signs:
                    found = numerator_event(identity, active)
                    if found is not None and found[0] == 'sign' and found[1] is not None:
                        signs[key] = found[1]
                    elif found is not None and found[0] == 'event':
                        located = (found[1], found[2], key, found[3], found[4])
                if pair[0] < 0 <= pair[1] and key not in signs and located is None:
                    model = backend.arr_to_jet(midpoint)
                    slope = IM._taylor_slope(model, d_val, -time_radius, time_radius, J)
                    slope = max(slope[0], d_val[1][0]), min(slope[1], d_val[1][1])
                    d_val = (d_val[0], slope, *d_val[2:])
                    monotone = slope[0] > 0 or slope[1] < 0
                    if monotone:
                        ends = tuple(IM._taylor_point(model, d_val, offset, J) for offset in (-time_radius, time_radius))
                        pair = (
                            max(pair[0], min(ends[0][0], ends[1][0])),
                            min(pair[1], max(ends[0][1], ends[1][1])),
                        )
                        if zero_start:
                            signs[key] = slope[0] > 0
                    else:
                        reach = IM._taylor_range(model, d_val, -time_radius, time_radius, J)
                        pair = max(pair[0], reach[0]), min(pair[1], reach[1])
                    if pair[0] < 0 <= pair[1] and key not in signs and bounds0_zero:
                        exact = exact_prefix()
                        factor = None if exact is None else (
                            J.constant(1) if exact[1] is None else (d_scales[0] if exact[1] == 0 else J.mul(*d_scales))
                        )
                        if factor is not None and factor[0][0] > 0:
                            with V._work(exact[0], arena.resource, pairs=4 * N1, convert_values=False):
                                arena.work(64 * N1)
                                found = IM._start_event(exact[0], J.div(d_val, factor), bounds[1], J)
                                if found is not None and found[0] == 'sign':
                                    signs[key] = found[1]
                                elif found is not None:
                                    down, up = IM._event_grid(found[1], found[2], Q(0), bounds[1])
                                    located = (
                                        Q(0) if down is None else down,
                                        up,
                                        key,
                                        None if down is None else found[3],
                                        found[4] if up < bounds[1] else None,
                                    )
                    if located is None and pair[0] < 0 <= pair[1] and key not in signs and monotone:
                        arena.work(64 * N1)
                        found = IM._monotone_event(model, d_val, slope, -time_radius, time_radius, J)
                        if found is not None:
                            middle = (bounds[0] + bounds[1]) / 2
                            located = (
                                middle + found[0],
                                middle + found[1],
                                key,
                                found[2] if found[0] > -time_radius else None,
                                (not found[2]) if found[1] < time_radius else None,
                            )
                if pair[0] < 0 <= pair[1] and key not in signs:
                    held = face_ray_sign(identity, index, active)
                    if held is not None:
                        signs[key] = held
                        located = None
                        pair = (max(pair[0], Decimal(0)), pair[1]) if held else (pair[0], min(pair[1], Decimal(0)))
                if located is not None and key not in signs and event is not None and event[0] is None:
                    arena.keep(located[:2], 2)
                    event[0] = located
            if pair[0] > pair[1]:
                raise V.VolumeError('moving-interface predicate enclosures contradict')
            strict = T._strict_interior_sign((pair, *d_val[1:]), bounds)
            if strict is not None:
                signs[key] = strict
            out = backend.jet_to_arr((pair, *d_val[1:]))
            if out is None:
                raise OverflowError('Decimal guard output exceeds 80-digit limb capacity')
            return out

        if (
            active_native is not None
            and active_slab is not None
            and active_req is not None
            and active_answer is not None
        ):
            if active_chart_live:
                active_native.begin_from_chart(
                    time_radius is not None, bounds, signs,
                    start=start, skip_pull_edges=skip_pull_edges,
                )
            else:
                active_native.begin(
                    time_radius is not None, bounds, velocity, signs,
                    start=start, e1=e1, e2=e2, cone1=cone, skip_pull_edges=skip_pull_edges,
                )
            req, answer = active_req, active_answer
            reply = None
            with ExitStack() as circular:
                while True:
                    code = active_native.dll.atlas_mi_leaf_step(active_slab, reply, req)
                    if code < 10:
                        _native_status(code)
                        return active_native.outputs(disp_iv is None)
                    reply = answer
                    reply.flags = reply.status = 0
                    aux = req.aux_u32
                    name: Any = None
                    active: Any = None
                    if code <= 16:
                        name = active_native.edges[req.edge_id]
                        if code != 10:
                            active = frozenset(_native_active(req.active, active_native.edges))
                    if code == 10:
                        line_for(name, native_reply=reply, need_fallback=bool(aux & MI.NEED_LINE_FALLBACK))
                    elif code == 11:
                        value = rearrange(name, active, _native_view(req.jet_a))
                        np.copyto(_native_view(reply.jet_out), value)
                        reply.flags = 1
                    elif code == 12:
                        reply.status = int(exact_start_zero(name, active))
                    elif code == 13:
                        reply.status = int(IM._reduced_zero_start(exact_coefficients(name, active)))
                    elif code in (14, 15):
                        index = req.poly_index
                        clipping[0] = {index: (_native_view(req.jet_c), _native_view(req.jet_d), active)}
                        if code == 14:
                            held = face_ray_sign(name, index, active)
                            reply.status = 4 if held is None else (2 if held else 3)
                        else:
                            key = name, index, req.poly_count
                            if aux & 4:
                                # A fast native guard may have settled this key on an earlier visit.
                                signs[key] = bool(aux & 8)
                            else:
                                signs.pop(key, None)
                            out = decimal_guard(name, index, active, key, _native_view(req.jet_a),
                                                _native_view(req.jet_b), _native_view(req.iv_a, (2, R)),
                                                bool(aux & 1), bool(aux & 2))
                            np.copyto(_native_view(reply.jet_out), out)
                            reply.flags = 1
                            if signs.get(key) is not None:
                                reply.flags |= 4 | (8 if signs[key] else 0)
                    elif code == 16:
                        point = removable_world_crossing(name, active)
                        if point is not None:
                            np.copyto(_native_view(reply.crossing_x), point[0])
                            np.copyto(_native_view(reply.crossing_y), point[1])
                            reply.flags = 16
                    elif code == 17:
                        size = _rectangle_lease_size(native.rect_bits, req.poly_count)
                        circular.enter_context(arena.resource.reserve(size, category='circular-fixed-coordinate-jets'))
                        for _ in range(aux):
                            arena.work(2 * N1)
                        circular.enter_context(_moment_lease(arena))
                    elif code in (18, 22):
                        arena.work(aux)
                    elif code == 19:
                        a = _native_view(req.jet_a), _native_view(req.jet_b)
                        b = _native_view(req.jet_c), _native_view(req.jet_d)
                        reply.status = int(_limb_segment_box_outside(backend, a, b, native.radii[aux], arena))
                    elif code == 20:
                        _native_decimal(req, reply, backend, native.radii)
                    elif code == 21:
                        circular.close()
                    else:
                        raise RuntimeError(f'unknown MI kernel yield {code}')

        contains_cache = {}

        def contains(name, active):
            ckey = (name, active)
            cached = contains_cache.get(ckey)
            if cached is not None:
                return cached
            res = False
            key = physical_plane_keys.get(name)
            if key is not None:
                for edge in active:
                    if physical_plane_keys.get(edge) == key:
                        res = True
                        break
            if not res:
                paths = iface_ray_paths.get(name)
                if paths:
                    for edge in active:
                        ep = ray_paths.get(edge)
                        if ep and (paths & ep):
                            le = line_for(edge)
                            if not backend.iv_straddles_zero(le[0][0]) or not backend.iv_straddles_zero(le[1][0]):
                                res = True
                                break
            if not res and backend.jet_is_zero(line_for(name)[2]) and len(active) >= 2:
                homog_cnt = 0
                for edge in active:
                    if backend.jet_is_zero(line_for(edge)[2]):
                        homog_cnt += 1
                        if homog_cnt >= 2:
                            break
                if homog_cnt >= 2:
                    homogeneous = [edge for edge in ordered_all if edge in active and backend.jet_is_zero(line_for(edge)[2])]
                    for one, two in combinations(homogeneous, 2):
                        det0 = _limb_incidence_constant(backend, line_for(one), line_for(two))
                        if not backend.iv_straddles_zero(det0):
                            res = True
                            break
            contains_cache[ckey] = res
            return res

        def guard(identity, index, count, value, active):
            value = rearrange(identity, active, value)
            key = identity, index, count
            if disp_iv is None:
                reference[key] = value
                s0, s1 = backend.iv_sgn_pair(value[0])
                if s0 < 0 <= s1 and key not in signs:
                    held = face_ray_sign(identity, index, active)
                    if held is not None:
                        signs[key] = held
                return value

            backend.iv_mul(disp_iv, value[1], _g_prod)
            backend.iv_add(reference[key][0], _g_prod, _g_mean)
            backend.iv_intersect(_g_mean, value[0], _g_pair)

            if not bounds0_zero:
                plain = True
                zero_start = False
            else:
                plain = coincident_start(identity) is None
                if plain:
                    zero_start = exact_start_zero(identity, active)
                else:
                    zero_start = (
                        backend.iv_straddles_zero(_g_pair)
                        and backend.rec_sgn(_g_pair[0]) < 0
                        and key not in signs
                        and IM._reduced_zero_start(exact_coefficients(identity, active))
                    )

            p_s0, p_s1 = backend.iv_sgn_pair(_g_pair)
            need_dec_branch = zero_start or (p_s0 < 0 <= p_s1 and (bounds0_zero or key not in signs))
            if not need_dec_branch:
                if backend.rec_cmp(_g_pair[0], _g_pair[1]) > 0:
                    raise V.VolumeError('moving-interface predicate enclosures contradict')
                out = clone_owning_jet(value)
                np.copyto(out[0], _g_pair)
                if not bounds_point and not backend.iv_straddles_zero(out[1]):
                    if p_s0 >= 0:
                        signs[key] = True
                    elif p_s1 <= 0:
                        signs[key] = False
                return out

            return decimal_guard(identity, index, active, key, value, reference[key], _g_pair, zero_start, plain)

        def classify(identity, index, count):
            return signs.get((identity, index, count))

        def intersect_plain(line, active):
            return _fast_active_intersection(
                backend, line, active, line_for, None,
                order=edge_order, ordered_all=ordered_all, ordered_rank=ordered_rank,
            )

        def clip(polygon, name):
            clipping[0] = polygon
            if isinstance(name, tuple) and name[0] == 'voxel':
                def ix(line, active):
                    return _fast_active_intersection(
                        backend, line, active, line_for,
                        removable=lambda: removable_world_crossing(name, active),
                        order=edge_order, ordered_all=ordered_all, ordered_rank=ordered_rank,
                    )
            else:
                ix = intersect_plain
            return _fast_clip(
                backend, polygon, line_for(name), name,
                incidence=contains, guard=guard, classification=classify, intersection=ix,
            )

        polygon = initial_polygon
        for name in clip_edges:
            polygon = clip(polygon, name)
            if not polygon:
                return backend._zero_jet, backend._zero_jet
        result = []
        for sign in (-1, 1):
            clipped = clip(polygon, ('flow', sign))
            outer, inner = fast_limb_annular_first_moments(
                backend, clipped, top_r2, bottom_r2, arena, fixed_axis_coordinates=rectangle
            )
            flux_sum = backend.jet_add(
                backend.jet_mul(velocity[0], backend.jet_sub(outer[0], inner[0])),
                backend.jet_mul(velocity[1], backend.jet_sub(outer[1], inner[1])),
            )
            result.append(backend.jet_scale_q(flux_sum, sign))
        return tuple(result)

    def enclose_leaf(original, coefficients, derivatives, time_radius):
        if native is not None and native.slab is not None:
            enclosed = native.enclose(original, time_radius)
            if enclosed is not None:
                return enclosed
        return _enclose_taylor_bounds(backend, original, coefficients, derivatives, time_radius)

    @contextmanager
    def _contact_scope(resource):
        nonlocal snap_stack, snap_resource
        local_stack = ExitStack()
        snap_cache.clear()
        snap_stack = local_stack
        snap_resource = resource
        with local_stack:
            try:
                if native is not None:
                    with native.scope(resource) as yielded:
                        yield yielded
                else:
                    yield None
            finally:
                snap_cache.clear()
                snap_stack = None
                snap_resource = None

    eval_leaf._native_contact_scope = _contact_scope
    return eval_leaf, enclose_leaf


def _enclose_taylor_bounds(backend: FastLimbBackend, original, coefficients, derivatives, time_radius):
    result = []
    val_iv = np.zeros((2, R), dtype=np.int64)
    term_iv = np.zeros((2, R), dtype=np.int64)
    for old, coefficient, derivative in zip(original, coefficients, derivatives, strict=True):
        val_iv.fill(0)
        for k in range(0, ORDER, 2):
            w_iv = backend.point_q(2 * time_radius ** (k + 1) / Q(k + 1))
            backend.iv_mul(coefficient[k], w_iv, term_iv)
            backend.iv_add(val_iv, term_iv, val_iv)
        w_last = backend.point_q(2 * time_radius ** (ORDER + 1) / Q(ORDER + 1))
        backend.iv_mul(derivative[ORDER], w_last, term_iv)
        backend.iv_add(val_iv, term_iv, val_iv)
        pair = max(old[0], backend.rec_to_q(val_iv[0])), min(old[1], backend.rec_to_q(val_iv[1]))
        result.append(pair)
    return tuple(result)


class _LimbJetOps:
    """Minimal jet-ops adapter so moving_face_moments._moment and _fixed_corner_predicate run on limb jets."""
    __slots__ = ('z', 'add', 'sub', 'mul', 'scale', 'constant')

    def __init__(self, backend: FastLimbBackend):
        self.z = backend._zero_jet
        self.add = backend.jet_add
        self.sub = backend.jet_sub
        self.mul = backend.jet_mul
        self.scale = backend.jet_scale_q
        self.constant = backend.constant_q


def make_face_leaf_evaluator(
    *,
    J,
    face,
    proof_record,
    signs,
    sorted_literals,
    ordered_edges,
    order,
    velocity,
    velocity_lines,
    radial_cut,
    face_offset,
    shift,
    disk_radii_squared,
    rectangle_lines,
    initial_polygon,
    origin_proof,
    rigid_path,
    incidence,
    shared_rays,
    start_predicate,
    shared_rotation,
    fixed_corner,
    arena,
    backend: FastLimbBackend | None = None,
):
    """Build ``(eval_leaf, enclose_leaf)`` for moving_face_moments exterior wall evaluation."""
    if not _LIMBS.is_plain_decimal_jets(J):
        return None
    ikey = _limb_interval_key(J)
    if ikey is None:
        return None
    be = _get_backend() if backend is None else backend

    def _conv_line(dec_line):
        conv = tuple(be.jet_to_arr(c) for c in dec_line)
        return None if any(c is None for c in conv) else conv

    rect_limb = {}
    for rk, rline in rectangle_lines.items():
        conv = _conv_line(rline)
        if conv is None:
            return None
        rect_limb[rk] = conv
    vel_limb = []
    for sign, vname, vline in velocity_lines:
        conv = _conv_line(vline)
        if conv is None:
            return None
        vel_limb.append((sign, vname, conv))
    vel_limb = tuple(vel_limb)
    init_poly_limb = []
    for pt in initial_polygon:
        u_arr, v_arr = be.jet_to_arr(pt[0]), be.jet_to_arr(pt[1])
        if u_arr is None or v_arr is None:
            return None
        init_poly_limb.append((u_arr, v_arr, pt[2]))
    init_poly_limb = tuple(init_poly_limb)
    try:
        shift_jets = tuple(be.constant_q(q) for q in shift) if radial_cut else None
        origin_limb = tuple(be.constant_q(q) for q in origin_proof[0]) if origin_proof is not None else None
    except OverflowError:
        return None

    jet_ops = _LimbJetOps(be)
    ordered_rank = {edge: i for i, edge in enumerate(ordered_edges)}
    offset_face = bool(face_offset)
    orig_tok = T._PHYSICAL_ORIGIN
    _g_prod = np.empty((2, R), dtype=np.int64)
    _g_centred = np.empty((2, R), dtype=np.int64)
    _g_pair = np.empty((2, R), dtype=np.int64)
    _g_tmp = np.empty((2, R), dtype=np.int64)

    def _strict_straddle(iv):
        s0, s1 = be.iv_sgn_pair(iv)
        return s0 < 0 <= s1

    def _limb_line(normal, offset, sign):
        result = []
        for point in (face[1], face[2], face[0]):
            value = be._zero_jet
            for coordinate, coefficient in zip(normal, point, strict=True):
                value = be.jet_add(value, be.jet_scale_q(coordinate, coefficient))
            result.append(be.jet_scale_q(value, sign))
        so = sign * offset
        result[2] = be.jet_sub(result[2], be.constant_q(so) if so else be._zero_jet)
        return tuple(result)

    def eval_leaf(bounds, reference, radius=None, event_hint=None):
        lines, dec_lines, open_signs = dict(rect_limb), {}, {}
        bounds_point = bounds[0] >= bounds[1]
        rad_iv = None
        start_span_iv = None
        if radius is not None:
            rad_iv = np.empty((2, R), dtype=np.int64)
            np.copyto(rad_iv[0], be.point_q(-radius)[0])
            np.copyto(rad_iv[1], be.point_q(radius)[1])
            if bounds[0] == 0:
                start_span_iv = np.empty((2, R), dtype=np.int64)
                np.copyto(start_span_iv[0], be.point_q(0)[0])
                np.copyto(start_span_iv[1], be.point_q(bounds[1])[1])

        def line_for(name):
            if name not in lines:
                constraint = proof_record['constraints'][name]
                normal, offset = _limb_normal(
                    be, constraint, bounds, J, arena,
                    path=rigid_path(constraint), ikey=ikey, dll=None,
                )
                lines[name] = _limb_line(normal, offset, 1)
            return lines[name]

        def dec_line_for(name):
            if name not in dec_lines:
                dec_lines[name] = tuple(be.arr_to_jet(c) for c in line_for(name))
            return dec_lines[name]

        def intersection(line, active, identity):
            def removable():
                pair = RI.intersect(
                    proof_record['constraints'][identity], active, face, bounds, J, arena,
                    rigid_path=rigid_path,
                )
                if pair is None:
                    return None
                return be.require_jet_arr(pair[0]), be.require_jet_arr(pair[1])

            return _fast_active_intersection(
                be, line, active, line_for,
                removable if identity in proof_record['constraints'] else None,
                order=order, ordered_rank=ordered_rank,
            )

        ray_contains = T._ray_incidence_proof(shared_rays, dec_line_for, J, bounds, order=order, ordered_edges=ordered_edges)
        dec_origin_crossing = T._origin_crossing(origin_proof, dec_line_for, J, arena, bounds)
        origin_crossing = (
            None if dec_origin_crossing is None else
            lambda identity, active, *, strict_crossing=False: (
                None if dec_origin_crossing(identity, active, strict_crossing=strict_crossing) is None
                else origin_limb
            )
        )

        def contains(name, active):
            if origin_proof is not None and orig_tok in active and name in origin_proof[1]:
                return True
            if name in ('velocity-sign:-1', 'velocity-sign:1'):
                if not any(velocity):
                    return True
                for axis in range(2):
                    if velocity[1 - axis] == 0:
                        for end in range(2):
                            if (('rectangle', axis, end) in active and
                                    velocity[axis] * face[4][axis][end] + velocity[2] == 0):
                                return True
            return incidence(name, active, dec_line_for, J) or ray_contains(name, active)

        def classify(identity, index, count):
            return open_signs.get((identity, index, count))

        def guard(identity, index, count, value, active, complete, repeat):
            key = identity, index, count
            if _strict_straddle(value[0]) and identity in signs:
                correlated = fixed_corner(identity, active, jet_ops)
                if correlated is None and (not offset_face or radius is None):
                    repeat.add(index)           # shared_rotation charges its work on every call
                    corr_dec = shared_rotation(identity, active, bounds, J)
                    if corr_dec is not None:
                        correlated = be.require_jet_arr(corr_dec)
                if correlated is not None:
                    correlated = be.jet_scale_q(correlated, signs[identity])
                    complete(value, index)
                    value = be.jet_intersect(value, correlated)
            if radius is None:
                ref_iv = np.empty((2, R), dtype=np.int64)
                np.copyto(ref_iv, value[0])
                reference[key] = ref_iv
                return value
            at_start = start_predicate(identity, active) if bounds[0] == 0 and identity in signs else None
            derivatives = []
            for attempt in range(2):
                be.iv_mul(rad_iv, value[1], _g_prod)
                be.iv_add(reference[key], _g_prod, _g_centred)
                if not attempt:
                    be.iv_intersect(value[0], _g_centred, _g_pair)
                else:
                    be.rec_max(_g_pair[0], value[0, 0], _g_pair[0])
                    be.rec_max(_g_pair[0], _g_centred[0], _g_pair[0])
                    be.rec_min(_g_pair[1], value[0, 1], _g_pair[1])
                    be.rec_min(_g_pair[1], _g_centred[1], _g_pair[1])
                if at_start is not None:
                    be.iv_mul(start_span_iv, value[1], _g_prod)
                    be.iv_add(be.point_q(signs[identity] * at_start), _g_prod, _g_tmp)
                    be.iv_intersect(_g_pair, _g_tmp, _g_pair)
                    if at_start == 0 and _strict_straddle(_g_pair):
                        if be.rec_sgn(value[1, 1]) < 0:
                            open_signs[key] = False
                        else:
                            if not derivatives:
                                derivatives.append(start_predicate(identity, active, derivatives=True))
                            coefficients = derivatives[0]
                            if coefficients is not None:
                                signed = tuple(signs[identity] * q for q in coefficients)
                                complete(value, index)
                                departure, open_sign = T._endpoint_departure(signed, be.arr_to_jet(value), bounds[1], J)
                                if departure is not None:
                                    if not _LIMBS.pair_to_arr(departure, _g_tmp):
                                        raise OverflowError('Decimal departure exceeds 80-digit limb capacity')
                                    be.iv_intersect(_g_pair, _g_tmp, _g_pair)
                                if open_sign is not None:
                                    open_signs[key] = open_sign
                if not bounds_point and not be.iv_straddles_zero(value[1]):
                    ps0, ps1 = be.iv_sgn_pair(_g_pair)
                    if ps0 >= 0:
                        open_signs[key] = True
                    elif ps1 <= 0:
                        open_signs[key] = False
                if (attempt or not offset_face or not _strict_straddle(_g_pair) or key in open_signs
                        or identity not in signs):
                    break
                repeat.add(index)
                corr_dec = shared_rotation(identity, active, bounds, J)
                if corr_dec is None:
                    break
                corr_arr = be.jet_scale_q(be.require_jet_arr(corr_dec), signs[identity])
                complete(value, index)
                value = be.jet_intersect(value, corr_arr)
            if event_hint is not None and _strict_straddle(_g_pair) and key not in open_signs:
                event_hint[0] = T._time_event_split(
                    bounds,
                    (be.rec_to_q(reference[key][0]), be.rec_to_q(reference[key][1])),
                    (be.rec_to_q(value[1, 0]), be.rec_to_q(value[1, 1])),
                    arena,
                )
            out = clone_owning_jet(value)
            np.copyto(out[0], _g_pair)
            return out

        polygon = init_poly_limb
        for name, sign in sorted_literals:
            line = tuple(be.jet_scale_q(q, sign) for q in line_for(name))
            polygon = _fast_clip(
                be, polygon, line, name,
                incidence=contains, guard=guard, classification=classify,
                intersection=lambda cut, active, name=name: intersection(cut, active, name),
                origin_crossing=origin_crossing, lazy_orders=True,
            )
            if not polygon:
                return (be._zero_jet, be._zero_jet)
        result = []
        for sign, velocity_name, line in vel_limb:
            clipped = _fast_clip(
                be, polygon, line, velocity_name,
                incidence=contains, guard=guard, classification=classify,
                intersection=lambda cut, active, velocity_name=velocity_name: intersection(cut, active, velocity_name),
                origin_crossing=origin_crossing, lazy_orders=True,
            )
            if radial_cut:
                centred = tuple(
                    (be.jet_add(point[0], shift_jets[0]), be.jet_add(point[1], shift_jets[1]), point[2])
                    for point in clipped
                )
                with V._work((*shift, *(q for pair in face[4] for q in pair)), arena.resource, pairs=4, convert_values=False):
                    fixed_axes = tuple(tuple(q + shift[axis] for q in pair) for axis, pair in enumerate(face[4]))
                    outer, inner = fast_limb_annular_first_moments(
                        be, centred, disk_radii_squared[0], disk_radii_squared[1], arena,
                        fixed_axis_coordinates=fixed_axes,
                    )
                result.append(be.jet_add(
                    be.jet_scale_q(be.jet_sub(outer[0], inner[0]), sign * velocity[0]),
                    be.jet_scale_q(be.jet_sub(outer[1], inner[1]), sign * velocity[1]),
                ))
            else:
                poly = {(1, 0): sign * velocity[0], (0, 1): sign * velocity[1], (0, 0): sign * velocity[2]}
                result.append(T._moment(clipped, {k: q for k, q in poly.items() if q}, jet_ops))
        return tuple(result)

    def enclose_leaf(original, coefficients, derivatives, time_radius):
        return _enclose_taylor_bounds(be, original, coefficients, derivatives, time_radius)

    return eval_leaf, enclose_leaf



# ---------------------------------------------------------------------------
# Keyed Numba cache provenance, self-test, compilation locking & hook route
# ---------------------------------------------------------------------------

_PROVENANCE_SCHEMA = 'atlas.j3.numba-cache-provenance.v1'
_PROVENANCE_FILENAME = _NUMBA_CACHE.PROVENANCE_FILENAME
_LIMBS_PATH = Path(__file__).resolve().with_name('compiled_leaf_limbs.py')
_JETS_PATH = Path(__file__).resolve()
_ROUTE_LOCK = _NUMBA_CACHE.CACHE_LOCK
_THREAD_LOCAL = threading.local()
_INSTALLED_INFO: dict[str, Any] | None = None


_protected_package_roots = _NUMBA_CACHE.protected_package_roots


def default_cache_root() -> Path:
    """User-owned shared cache root outside pinned/hashed package trees."""
    return _NUMBA_CACHE.default_cache_root('j3-numba-cache', env_var='ATLAS_J3_CACHE_ROOT')


is_safe_cache_dir = _NUMBA_CACHE.is_safe_cache_dir


@functools.lru_cache(maxsize=1)
def _standalone_source_identity() -> str:
    """Hash kernel sources once per process for standalone callers without a run source identity."""
    limbs_sha = hashlib.sha256(_LIMBS_PATH.read_bytes()).hexdigest()
    jets_sha = hashlib.sha256(_JETS_PATH.read_bytes()).hexdigest()
    return hashlib.sha256(f'{limbs_sha}:{jets_sha}'.encode('ascii')).hexdigest()


def cache_provenance(*, source_identity: str | None = None) -> tuple[str, dict[str, Any]]:
    """Return ``(cache_key, provenance_dict)`` bound to source location/stamp + toolchain + target."""
    import llvmlite
    import llvmlite.binding as llvm_binding
    import numba
    from atlas_tectonics.integration.reuse import ExecutionContext

    resolved_source = _standalone_source_identity() if source_identity is None else str(source_identity)
    source_kind = 'standalone-sha256' if source_identity is None else 'explicit'
    limbs_resolved = _LIMBS_PATH.resolve()
    limbs_stat = limbs_resolved.stat()
    exec_identity = ExecutionContext('numba').identity
    features = llvm_binding.get_host_cpu_features().flatten()
    config_flags = {
        'CPU_NAME': str(getattr(numba.config, 'CPU_NAME', '') or ''),
        'CPU_FEATURES': str(getattr(numba.config, 'CPU_FEATURES', '') or ''),
        'DISABLE_JIT': bool(getattr(numba.config, 'DISABLE_JIT', False)),
        'OPT': str(getattr(numba.config, 'OPT', '')),
        'DEBUG': bool(getattr(numba.config, 'DEBUG', False)),
        'BOUNDSCHECK': getattr(numba.config, 'BOUNDSCHECK', None),
        'ENABLE_AVX': bool(getattr(numba.config, 'ENABLE_AVX', True)),
        'DISABLE_INTEL_SVML': bool(getattr(numba.config, 'DISABLE_INTEL_SVML', False)),
    }
    meta = {
        'schema': _PROVENANCE_SCHEMA,
        'source_identity': resolved_source,
        'source_kind': source_kind,
        'limbs_source_path': str(limbs_resolved),
        'limbs_mtime_ns': limbs_stat.st_mtime_ns,
        'limbs_size': limbs_stat.st_size,
        'execution_context': 'numba',
        'execution_identity': exec_identity,
        'python_version': list(sys.version_info[:3]),
        'python_implementation': sys.implementation.name,
        'sys_platform': sys.platform,
        'machine': platform.machine(),
        'numpy_version': np.__version__,
        'numba_version': numba.__version__,
        'llvmlite_version': llvmlite.__version__,
        'llvm_version': list(llvm_binding.llvm_version_info),
        'target_triple': llvm_binding.get_default_triple(),
        'host_cpu_name': llvm_binding.get_host_cpu_name(),
        'host_cpu_features': features if isinstance(features, str) else sorted(features.items()),
        'numba_config': config_flags,
    }
    encoded = json.dumps(meta, sort_keys=True, separators=(',', ':')).encode('utf-8')
    cache_key = hashlib.sha256(encoded).hexdigest()
    return cache_key, meta


def cache_generation(*, source_identity: str | None = None) -> str:
    """Return only the 64-hex ``cache_key`` (without reading kernel files when ``source_identity`` is given)."""
    return cache_provenance(source_identity=source_identity)[0]


def _validate_artifact_inventory(artifact_hashes: dict[str, Any]) -> None:
    """Qualify the compiled .nbi/.nbc entrypoint coverage over an ``artifact_sha256`` map."""
    if len(artifact_hashes) < 2 * len(_LIMBS._ENTRYPOINTS):
        raise ValueError('J-3 Numba cache provenance missing artifact_sha256 digest map')
    nbi_names = {
        Path(rel).name.split('.', 2)[1].split('-', 1)[0]
        for rel in artifact_hashes
        if Path(rel).name.startswith('compiled_leaf_limbs.') and rel.endswith('.nbi')
    }
    missing_nbi = [fn.__name__ for fn in _LIMBS._ENTRYPOINTS if fn.__name__ not in nbi_names]
    if missing_nbi:
        raise FileNotFoundError(f'Numba cache missing pre-warmed entrypoints: {missing_nbi}')
    nbc_count = sum(
        1 for rel in artifact_hashes
        if Path(rel).name.startswith('compiled_leaf_limbs.') and rel.endswith('.nbc')
    )
    if nbc_count < len(_LIMBS._ENTRYPOINTS):
        raise FileNotFoundError(f'Numba cache missing .nbc machine objects ({nbc_count} < {len(_LIMBS._ENTRYPOINTS)})')


def verify_cache_dir(
    cache_dir: str | os.PathLike[str],
    *,
    expected_key: str | None = None,
    source_identity: str | None = None,
    require_dir_name: bool = True,
) -> dict[str, Any]:
    """Offline build/qualification: verify ``cache_dir`` provenance and compiled artefacts."""
    path = Path(cache_dir)
    if not path.is_dir():
        raise FileNotFoundError(f'Numba cache directory does not exist: {path}')
    resolved = path.resolve()
    if not is_safe_cache_dir(resolved):
        raise PermissionError(f'Numba cache directory must stay outside package trees: {resolved}')
    expected, meta = cache_provenance(source_identity=source_identity)
    if require_dir_name and resolved.name != expected:
        raise ValueError(f'Numba cache directory name {resolved.name!r} != cache_key {expected!r}')
    if expected_key is not None and expected_key != expected:
        raise ValueError(f'Requested cache key {expected_key!r} != expected {expected!r}')
    prov_path = resolved / _PROVENANCE_FILENAME
    if not prov_path.is_file():
        raise FileNotFoundError(f'Missing cache provenance file: {prov_path}')
    prov = json.loads(prov_path.read_text(encoding='utf-8'))
    if not isinstance(prov, dict) or prov.get('schema') != _PROVENANCE_SCHEMA:
        raise ValueError('Invalid J-3 Numba cache provenance schema')
    if prov.get('cache_key') != expected or prov.get('self_test_passed') is not True:
        raise ValueError('J-3 Numba cache provenance key or self-test status mismatch')
    if prov.get('execution_identity') != meta['execution_identity']:
        raise ValueError('J-3 Numba cache ExecutionContext identity mismatch')
    for key in ('source_identity', 'source_kind', 'limbs_source_path', 'limbs_mtime_ns', 'limbs_size',
                'numba_version', 'numpy_version', 'llvmlite_version', 'llvm_version',
                'target_triple', 'host_cpu_name', 'host_cpu_features', 'numba_config'):
        if prov.get(key) != meta[key]:
            raise ValueError(f'J-3 Numba cache metadata mismatch for {key}')
    artifact_hashes = prov.get('artifact_sha256')
    if not isinstance(artifact_hashes, dict):
        raise ValueError('J-3 Numba cache provenance missing artifact_sha256 digest map')
    _validate_artifact_inventory(artifact_hashes)
    actual_files = {
        p.relative_to(resolved).as_posix(): p
        for p in resolved.rglob('*')
        if p.is_file() and p.name != _PROVENANCE_FILENAME and not p.name.startswith(f'{_PROVENANCE_FILENAME}.tmp.')
    }
    if set(actual_files) != set(artifact_hashes):
        raise ValueError('J-3 Numba cache files do not match artifact_sha256 inventory')
    for rel, artifact_path in actual_files.items():
        expected_digest = artifact_hashes[rel]
        if not isinstance(expected_digest, str) or hashlib.sha256(artifact_path.read_bytes()).hexdigest() != expected_digest:
            raise ValueError(f'J-3 Numba cache artifact SHA-256 mismatch for {rel}')
    return prov


def _assert_equal_jets(got: tuple, want: tuple, label: str) -> None:
    if got != want:
        raise AssertionError(f'{label}: value mismatch')
    for k, (g_pair, w_pair) in enumerate(zip(got, want, strict=True)):
        for e, (g_d, w_d) in enumerate(zip(g_pair, w_pair, strict=True)):
            if g_d.is_signed() != w_d.is_signed():
                raise AssertionError(f'{label}[{k}][{e}] sign metadata mismatch: {g_d!r} vs {w_d!r}')


def _leaf_test_case():
    from types import SimpleNamespace

    def _dvec(v):
        return D._store_vec(tuple(Q(x) for x in v))

    layer = SimpleNamespace(top_radius_m=Q(10), bottom_radius_m=Q(8))
    cell = SimpleNamespace(
        basis=((1, 0, 0), (0, 1, 0), (0, 0, 1)),
        origin_m=(Q(0), Q(0), Q(0)),
        lower_m=(Q(-3), Q(-3), Q(7)),
        upper_m=(Q(3), Q(3), Q(11)),
    )
    first = {'direction': _dvec((1, 0, 3)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 20))), 'prior_rotations': ()}
    second = {'direction': _dvec((0, 1, 3)), 'angular_velocity_rad_s': _dvec((0, Q(1, 30), 0)), 'prior_rotations': ()}
    constraints = {
        'c0': {'kind': 'rotated-normal', 'normal': _dvec((1, 0, 0)), 'angular_velocity_rad_s': _dvec((0, 0, Q(1, 25)))},
    }
    literals = (('c0', 1),)
    omega_i = (Q(1, 15), Q(0), Q(1, 20))
    widths = (Q(1, 10000), Q(1, 10000))

    def fallback(t0, t1, level):
        return ((Q(-10), Q(10)), (Q(-10), Q(10)))

    return {'layer': layer, 'cell': cell, 'first': first, 'second': second, 'outward_sign': 1,
            'omega': omega_i, 'constraints': constraints, 'literals': literals, 'duration': Q(1, 100),
            'widths': widths, 'max_leaves': 4, 'fallback': fallback}


def _self_test(backend: FastLimbBackend | None = None) -> None:
    """Exercise every @njit entrypoint and verify Decimal / _Jets / integrate() parity."""
    be = _get_backend() if backend is None else backend
    limbs = _LIMBS
    J = T._Jets()
    I = J.I

    ra = np.zeros(R, dtype=np.int64)
    rb = np.zeros(R, dtype=np.int64)
    assert limbs.to_rec(Decimal('1.25'), ra)
    assert limbs.to_rec(Decimal('-1.25'), rb)
    assert not bool(limbs._iszero(ra))
    assert not bool(limbs._rec_eq(ra, rb))
    assert limbs.cmp(ra, rb, be._cmp_wa, be._cmp_wb) == 1

    zrec = np.zeros(R, dtype=np.int64)
    nzrec = np.zeros(R, dtype=np.int64)
    assert limbs.to_rec(Decimal('-0'), nzrec)
    assert bool(limbs._iszero(zrec)) and bool(limbs._iszero(nzrec))

    assert limbs.from_rec(ra) == Decimal('1.25')
    if limbs.to_rec(Decimal(f'1e{ETINY}'), ra):
        assert limbs.from_rec(ra) == Decimal(f'1e{ETINY}')
    bad_rec = np.zeros(R, dtype=np.int64)
    assert not limbs.to_rec(Decimal('NaN'), bad_rec)
    assert not limbs.to_rec(Decimal('Infinity'), bad_rec)
    assert not limbs.to_rec(Decimal('1.' + '2' * 80), bad_rec)

    def _make_iv(lo_d, hi_d):
        arr = np.zeros((2, R), dtype=np.int64)
        assert limbs.pair_to_arr((lo_d, hi_d), arr)
        return arr

    pa = be.point_q(Q(7, 3))
    pb = be.point_q(Q(-5, 11))
    pout = np.zeros((2, R), dtype=np.int64)
    sub_iv = _make_iv(Decimal(f'1e{EMIN - 1}'), Decimal(f'1e{EMIN - 1}'))
    assert limbs.mul_interval(sub_iv, be.point_q(2), pout, be.ws) == FALLBACK
    oob_zero = _make_iv(Decimal(f'0e{ETINY - 1}'), Decimal(f'0e{ETINY - 1}'))
    assert limbs.mul_interval(oob_zero, be.point_q(1), pout, be.ws) == FALLBACK
    for fn_iv, ref_fn in (
        (limbs.add_interval, I.add),
        (limbs.sub_interval, I.sub),
        (limbs.mul_interval, I.mul),
        (limbs.div_interval, I.div),
    ):
        assert fn_iv(pa, pb, pout, be.ws) == OK
        got_iv = (limbs.from_rec(pout[0]), limbs.from_rec(pout[1]))
        want_iv = ref_fn(
            (limbs.from_rec(pa[0]), limbs.from_rec(pa[1])),
            (limbs.from_rec(pb[0]), limbs.from_rec(pb[1])),
        )
        assert got_iv == want_iv
        assert got_iv[0].is_signed() == want_iv[0].is_signed()
        assert got_iv[1].is_signed() == want_iv[1].is_signed()

    limbs.neg_interval(pa, pout)
    got_neg = (limbs.from_rec(pout[0]), limbs.from_rec(pout[1]))
    want_neg = I.neg((limbs.from_rec(pa[0]), limbs.from_rec(pa[1])))
    assert got_neg == want_neg

    zero_straddle = _make_iv(Decimal('-1'), Decimal('1'))
    assert limbs.div_interval(pa, zero_straddle, pout, be.ws) == BRANCH

    huge = _make_iv(Decimal('1e999999'), Decimal('1e999999'))
    ten = be.point_q(10)
    assert limbs.mul_interval(huge, ten, pout, be.ws) == OVERFLOW

    z_dec = J.z
    nz_dec = tuple((Decimal('-0'), Decimal('-0')) for _ in range(N1))
    z_arr = be._zero_jet
    nz_arr = be.require_jet_arr(nz_dec)
    assert bool(limbs._jet_is_zero(z_arr)) and bool(limbs._jet_is_zero(nz_arr))
    scratch_arr = new_owning_jet()
    limbs._copy_jet(scratch_arr, nz_arr)
    limbs._zero_jet(scratch_arr)
    assert bool(limbs._jet_is_zero(scratch_arr))

    for op_name, be_op, j_op in (
        ('add', be.jet_add, J.add),
        ('sub', be.jet_sub, J.sub),
    ):
        for tag, lhs_a, rhs_a, lhs_d, rhs_d in (
            ('nz_z', nz_arr, z_arr, nz_dec, z_dec),
            ('z_nz', z_arr, nz_arr, z_dec, nz_dec),
        ):
            _assert_equal_jets(be.arr_to_jet(be_op(lhs_a, rhs_a)), j_op(lhs_d, rhs_d), f'{op_name}:{tag}')

    ja = (I.point(Q(9, 4)), I.point(Q(1, 5))) + (J.zero,) * (ORDER - 1)
    jb = (I.point(Q(3, 2)), I.point(Q(-2, 7))) + (J.zero,) * (ORDER - 1)
    ja_arr = be.require_jet_arr(ja)
    jb_arr = be.require_jet_arr(jb)
    _assert_equal_jets(be.arr_to_jet(be.jet_add(ja_arr, jb_arr)), J.add(ja, jb), 'jet_add')
    _assert_equal_jets(be.arr_to_jet(be.jet_sub(ja_arr, jb_arr)), J.sub(ja, jb), 'jet_sub')
    _assert_equal_jets(be.arr_to_jet(be.jet_mul(ja_arr, jb_arr)), J.mul(ja, jb), 'jet_mul')
    _assert_equal_jets(be.arr_to_jet(be.jet_div(ja_arr, jb_arr)), J.div(ja, jb), 'jet_div')
    _assert_equal_jets(be.arr_to_jet(be.jet_neg(ja_arr)), J.neg(ja), 'jet_neg')
    _assert_equal_jets(be.arr_to_jet(be.jet_scale_q(ja_arr, Q(3, 7))), J.scale(ja, Q(3, 7)), 'jet_scale')
    from atlas_tectonics.integration.geometry import circular_moments as C
    _assert_equal_jets(be.arr_to_jet(be.jet_sqrt(ja_arr)), C._sqrt(ja, J), 'jet_sqrt')
    assert is_owning_jet(ja_arr) and is_owning_jet(clone_owning_jet(ja_arr))

    from atlas_shared.execution.budgets import WorkBudget

    vec = ((Q(1), Q(1)), (Q(0), Q(0)), (Q(0), Q(0)))
    omega = (Q(1, 10), Q(-1, 12), Q(1, 15))
    bounds = (Q(0), Q(1, 100))
    with B._Arena(WorkBudget(16 << 20, max_predicate_work_units=1 << 28)) as a_ref, \
         B._Arena(WorkBudget(16 << 20, max_predicate_work_units=1 << 28)) as a_got:
        want_rot = T._rotated(vec, omega, bounds, J, a_ref)
        got_rot = _limb_rotated(be, vec, omega, bounds, J, a_got)
        assert a_got.work_units == a_ref.work_units
        for j in range(3):
            _assert_equal_jets(be.arr_to_jet(got_rot[j]), want_rot[j], f'rot[{j}]')

    case = _leaf_test_case()

    def _run_ref():
        saved = IM._compiled_leaf_factory
        IM._compiled_leaf_factory = None
        budget = WorkBudget(16 << 20, max_predicate_work_units=1 << 28)
        try:
            with B._Arena(budget) as arena:
                res = IM.integrate(**case, arena=arena)
                return res, arena.work_units, budget.peak_reserved_bytes
        finally:
            IM._compiled_leaf_factory = saved

    ref_res, ref_bytes, ref_units = _run_ref()
    budget_got = WorkBudget(16 << 20, max_predicate_work_units=1 << 28)
    saved_got = IM._compiled_leaf_factory
    IM._compiled_leaf_factory = lambda **kw: make_leaf_evaluator(**kw, backend=be)
    try:
        with B._Arena(budget_got) as arena_got:
            got_res = IM.integrate(**case, arena=arena_got)
            got_bytes, got_units = arena_got.work_units, budget_got.peak_reserved_bytes
    finally:
        IM._compiled_leaf_factory = saved_got
    assert (got_res, got_bytes, got_units) == (ref_res, ref_bytes, ref_units), (
        f'leaf factory self-test mismatch: {(got_res, got_bytes, got_units)!r} != {(ref_res, ref_bytes, ref_units)!r}'
    )


def _get_backend() -> FastLimbBackend:
    backend = getattr(_THREAD_LOCAL, 'backend', None)
    if backend is None:
        backend = _THREAD_LOCAL.backend = FastLimbBackend(mod=_LIMBS)
    return backend


def prewarm_cache(
    cache_root: str | os.PathLike[str],
    *,
    lock: bool = False,
    source_identity: str | None = None,
) -> tuple[str, dict[str, Any]]:
    """Build/qualification only: compile in private sibling staging dir, test, seal, and atomically rename."""
    import numba

    if numba.config.DISABLE_JIT:
        raise _J3RouteError('jit_disabled', 'Cannot prewarm J-3 Numba cache when NUMBA_DISABLE_JIT is enabled')
    cache_key, meta = cache_provenance(source_identity=source_identity)
    root_path = Path(cache_root).resolve()
    cache_dir = root_path / cache_key
    if not is_safe_cache_dir(cache_dir):
        raise _J3RouteError('unsafe_cache_dir', f'Numba cache directory must stay outside package trees: {cache_dir}')
    root_path.mkdir(parents=True, exist_ok=True)
    staging_dir = root_path / f'.j3-{os.getpid()}-{uuid.uuid4().hex[:8]}'
    staging_dir.mkdir(parents=True, exist_ok=False)
    with _ROUTE_LOCK:
        try:
            _LIMBS.rebind_cache_dir(staging_dir)
            backend = _get_backend()
            _self_test(backend)
            artifact_sha256 = {
                p.relative_to(staging_dir).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                for p in sorted(staging_dir.rglob('*'))
                if p.is_file() and p.name != _PROVENANCE_FILENAME and not p.name.startswith(f'{_PROVENANCE_FILENAME}.tmp.')
            }
            _validate_artifact_inventory(artifact_sha256)
            prov = dict(meta)
            prov.update({
                'cache_key': cache_key,
                'self_test_passed': True,
                'entrypoints': [fn.__name__ for fn in _LIMBS._ENTRYPOINTS],
                'artifact_sha256': artifact_sha256,
            })
            (staging_dir / _PROVENANCE_FILENAME).write_text(
                json.dumps(prov, indent=2, sort_keys=True),
                encoding='utf-8',
            )
            try:
                os.replace(staging_dir, cache_dir)
            except OSError:
                winner_prov = cache_dir / _PROVENANCE_FILENAME
                if not winner_prov.is_file():
                    raise
                prov = json.loads(winner_prov.read_text(encoding='utf-8'))
        finally:
            if staging_dir.exists():
                shutil.rmtree(staging_dir, ignore_errors=True)
        _LIMBS.rebind_cache_dir(cache_dir)
        if lock:
            _LIMBS.disable_compile(require_entrypoints=True)
    return str(cache_dir), prov


def ensure_warm_cache(
    cache_root: str | os.PathLike[str],
    *,
    source_identity: str | None = None,
) -> tuple[str, str]:
    """Select immutable ``(cache_dir, cache_key)`` under ``cache_root``; warm in isolated subprocess if absent."""
    return _NUMBA_CACHE.ensure_warm_cache_with_key(
        cache_root,
        cache_key_fn=lambda src: cache_generation(source_identity=src),
        prewarm_module=__name__,
        label='J-3',
        source_identity=source_identity,
        env_source_identity='ATLAS_J3_SOURCE_IDENTITY',
    )


def _load_cached_entrypoints() -> None:
    """Deserialise the 19 compiled @njit signatures from disk cache with minimal dummy operands."""
    limbs = _LIMBS
    ws = np.zeros((16, limbs.W), dtype=np.int64)
    iws = np.zeros((8, N1), dtype=np.int64)
    r0 = np.zeros(R, dtype=np.int64)
    r1 = np.zeros(R, dtype=np.int64)
    r1[2] = 1
    iv1 = np.zeros((2, R), dtype=np.int64)
    iv1[0, 2] = 1
    iv1[1, 2] = 1
    iv_out = np.zeros((2, R), dtype=np.int64)
    ja = new_owning_jet()
    jb = new_owning_jet()
    jout = new_owning_jet()
    ja[0, 0, 2] = 1
    ja[0, 1, 2] = 1
    jb[0, 0, 2] = 1
    jb[0, 1, 2] = 1
    p3 = np.zeros((3, 2, R), dtype=np.int64)
    r3 = np.zeros((3, 2, R), dtype=np.int64)
    c0, c1, c2 = new_owning_jet(), new_owning_jet(), new_owning_jet()

    limbs._iszero(r0)
    limbs._rec_eq(r0, r1)
    limbs.cmp(r0, r1, ws[0], ws[1])
    limbs.add_interval(iv1, iv1, iv_out, ws)
    limbs.sub_interval(iv1, iv1, iv_out, ws)
    limbs.neg_interval(iv1, iv_out)
    limbs.mul_interval(iv1, iv1, iv_out, ws)
    limbs.div_interval(iv1, iv1, iv_out, ws)
    limbs._jet_is_zero(ja)
    limbs._zero_jet(jout)
    limbs._copy_jet(jout, ja)
    limbs.jet_add(ja, jb, jout, ws)
    limbs.jet_sub(ja, jb, jout, ws)
    limbs.jet_neg(ja, jout)
    limbs.jet_mul(ja, jb, jout, ws, iws)
    limbs.jet_div(ja, jb, jout, ws, iws)
    limbs.jet_scale_pair(ja, iv1, jout, ws)
    jout[0, 0, 2] = 1
    jout[0, 1, 2] = 1
    limbs._jet_sqrt_tail(ja, limbs.TWO_LIMB, jout, ws, iws)
    limbs.rotated_limb_jets_kernel(p3, r3, limbs.INVERSE_LIMBS, c0, c1, c2, ws)


def uninstall() -> None:
    """Clear the compiled leaf factory hooks and route state."""
    global _INSTALLED_INFO
    with _ROUTE_LOCK:
        IM._compiled_leaf_factory = None
        T._compiled_leaf_factory = None
        _INSTALLED_INFO = None


def installed_info() -> dict[str, Any] | None:
    """Return a copy of the active compiled J-3 route state, if installed."""
    with _ROUTE_LOCK:
        return None if _INSTALLED_INFO is None else dict(_INSTALLED_INFO)


def installed_generation() -> str | None:
    """Return the active immutable cache generation identifier (64-hex string), if installed."""
    with _ROUTE_LOCK:
        return None if _INSTALLED_INFO is None else _INSTALLED_INFO['generation']


def install(cache_dir: str | os.PathLike[str] | None = None, *, lock: bool = True) -> str:
    """Install the J-3 leaf factory after validating the cheap immutable selection boundary.

    Uses ``compiled_leaf_limbs.cache_load_only()`` so any cache miss fails cleanly without
    directory walks or runtime compilation, and never hashes files or runs ``_self_test()``.
    Clears ``IM._compiled_leaf_factory`` on failure and raises ``_J3RouteError``.
    """
    global _INSTALLED_INFO
    import numba

    target = cache_dir if cache_dir is not None else os.environ.get('ATLAS_J3_COMPILED_CACHE')
    if not target:
        uninstall()
        raise _J3RouteError('missing_cache_dir', 'ATLAS_J3_COMPILED_CACHE or explicit cache_dir is required')
    if numba.config.DISABLE_JIT:
        uninstall()
        raise _J3RouteError('jit_disabled', 'compiled leaf jets require enabled Numba JIT')
    resolved = Path(target).resolve()
    if not is_safe_cache_dir(resolved):
        uninstall()
        raise _J3RouteError('unsafe_cache_dir', f'Numba cache directory must stay outside package trees: {resolved}')
    if not resolved.is_dir():
        uninstall()
        raise _J3RouteError('missing_cache_dir', f'Numba cache directory does not exist: {resolved}')
    expected_key = os.environ.get('ATLAS_J3_CACHE_KEY') or None
    if expected_key is not None and resolved.name != expected_key:
        uninstall()
        raise _J3RouteError('generation_mismatch', f'Numba cache generation {resolved.name!r} != expected {expected_key!r}')
    try:
        with _ROUTE_LOCK:
            _LIMBS.rebind_cache_dir(resolved)
            if lock:
                try:
                    with _LIMBS.cache_load_only():
                        _load_cached_entrypoints()
                except Exception as err:
                    raise _J3RouteError('cache_miss', 'Numba cache miss during load') from err
                try:
                    _LIMBS.disable_compile(require_entrypoints=True)
                except Exception as err:
                    raise _J3RouteError('compile_lock_failed', 'Failed to lock Numba entrypoints') from err
            IM._compiled_leaf_factory = make_leaf_evaluator
            T._compiled_leaf_factory = make_face_leaf_evaluator
            _INSTALLED_INFO = {
                'route': 'compiled:numba-leaf-limbs',
                'cache_dir': str(resolved),
                'generation': resolved.name,
                'locked': bool(lock),
            }
            return 'compiled:numba-leaf-limbs'
    except Exception:
        uninstall()
        raise
