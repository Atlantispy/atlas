"""Compiled dense solves, products and last step of the 160-bit local stiffness in hho_k2_closure._Basis.

Each computed entry gets the operations of the Python expressions there, or of mpfr_lu, in the same order on the same
MPFR values. The results are the same bit for bit. Import only once certification_kernel._h3_module() has returned the
module that checked and bound the MPFR library.
"""
from concurrent.futures import ThreadPoolExecutor, wait
import ctypes
import sys
import threading
from time import perf_counter, perf_counter_ns

import gmpy2 as G
import numpy as np
from numba import njit

_H3 = sys.modules['private_heat_compiled_dot_r1']
_P, _I = _H3._P, _H3._I
RNDN = 0
FLAGS_ALL, FLAGS_BAD = _H3.FLAGS_ALL, _H3.FLAGS_BAD
RECHECK_SECONDS = 10.0
mpfr_mul, mpfr_add = _H3.mpfr_mul, _H3.mpfr_add
mpfr_flags_save, mpfr_flags_clear, mpfr_flags_restore = _H3.mpfr_flags_save, _H3.mpfr_flags_clear, _H3.mpfr_flags_restore
mpfr_set, mpfr_set_zero, mpfr_zero_p, _store_i32 = _H3.mpfr_set, _H3.mpfr_set_zero, _H3.mpfr_zero_p, _H3._store_i32
RC_FROM_MPFR = _H3.RC_FROM_MPFR
mpfr_sub = _H3._bind('mpfr_sub', _I, [_P, _P, _P, _I])
mpfr_div = _H3._bind('mpfr_div', _I, [_P, _P, _P, _I])
mpfr_cmpabs = _H3._bind('mpfr_cmpabs', _I, [_P, _P])
mpfr_get_d = _H3._bind('mpfr_get_d', ctypes.c_double, [_P, _I])
TLS_SAFE = (bool(_H3._bind('mpfr_buildopt_tls_p', _I, [])())
            and not bool(_H3._bind('mpfr_buildopt_sharedcache_p', _I, [])()))
_THREAD_SCRATCH = threading.local()


@njit(nogil=True, fastmath=False, cache=False)
def _rows(first, last, R, GR, H, WD, W, scale, scratch, out):
    """Rows first to last, from the diagonal on, of (R.T @ GR + [H; 0] - [0; WD P] + diag W)*scale.

    Returns the MPFR flags no result may have."""
    total, part, product = scratch
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    for i in range(first, last):
        for j in range(i, R.shape[1]):
            mpfr_mul(total, R[0, i], GR[0, j], RNDN)    # a sum starts at its first product: from +0 it would lose a -0
            for t in range(1, 19):
                mpfr_mul(product, R[t, i], GR[t, j], RNDN)
                mpfr_add(total, total, product, RNDN)
            if i < 10:
                mpfr_add(total, total, H[i, j], RNDN)
            else:
                row = i-10
                mpfr_mul(part, WD[row, 10], R[9, j], RNDN)
                for t in range(1, 10):
                    mpfr_mul(product, WD[row, 10+t], R[9+t, j], RNDN)
                    mpfr_add(part, part, product, RNDN)
                mpfr_sub(total, total, part, RNDN)
                face, at = divmod(row, 6)
                column = j-10-6*face
                if column < 6:
                    mpfr_add(total, total, W[face, at, column], RNDN)
            mpfr_mul(total, total, scale, RNDN)
            out[i, j] = mpfr_get_d(total, RNDN)
    bad = mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


@njit(nogil=True, fastmath=False, cache=False)
def _factor(A, a, rows, order, count, product):
    """mpfr_lu.factor in the slots a. An absent entry is a zero slot.

    Row i's columns are order[i, :count[i]], in the order that mpfr_lu's dict yields them: an entry that cancels
    leaves it and one filled in later joins its end. rows[k] is the slot row of pivot row k. Returns nonzero for a zero
    pivot or an MPFR flag that no result may have.
    """
    n = len(rows)
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    bad = 0
    for i in range(n):
        rows[i], count[i] = i, 0
        for j in range(n):
            mpfr_set(a[i, j], A[i, j], RNDN)
            if mpfr_zero_p(A[i, j]) == 0:
                order[i, count[i]] = j
                count[i] += 1
    for k in range(n):
        best = k
        for i in range(k+1, n):
            if mpfr_cmpabs(a[rows[i], k], a[rows[best], k]) > 0:
                best = i
        rows[k], rows[best] = rows[best], rows[k]
        p = rows[k]
        if mpfr_zero_p(a[p, k]) != 0:
            bad = 1
            break
        for i in range(k+1, n):
            r = rows[i]
            if mpfr_zero_p(a[r, k]) != 0:
                continue
            mpfr_div(a[r, k], a[r, k], a[p, k], RNDN)
            for t in range(count[p]):
                j = order[p, t]
                if j <= k:
                    continue
                absent = mpfr_zero_p(a[r, j]) != 0
                mpfr_mul(product, a[r, k], a[p, j], RNDN)
                mpfr_sub(a[r, j], a[r, j], product, RNDN)
                if (mpfr_zero_p(a[r, j]) != 0) == absent:
                    continue
                if absent:
                    order[r, count[r]] = j
                    count[r] += 1
                else:
                    at = 0
                    while order[r, at] != j:
                        at += 1
                    count[r] -= 1
                    for s in range(at, count[r]):
                        order[r, s] = order[r, s+1]
    bad |= mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


@njit(nogil=True, fastmath=False, cache=False)
def _substitute(a, rows, order, count, B, X, total, product):
    """mpfr_lu.solve_many into X. Returns the MPFR flags no result may have."""
    n = len(rows)
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    for c in range(B.shape[1]):
        for i in range(n):
            mpfr_set(X[i, c], B[rows[i], c], RNDN)
        for step in range(2*n):
            i = step if step < n else 2*n-1-step
            r = rows[i]
            mpfr_set_zero(total, 1)
            for t in range(count[r]):
                j = order[r, t]
                if (j < i) if step < n else (j > i):
                    mpfr_mul(product, a[r, j], X[j, c], RNDN)
                    mpfr_add(total, total, product, RNDN)
            mpfr_sub(X[i, c], X[i, c], total, RNDN)
            if step >= n:
                _store_i32(X[i, c]+RC_FROM_MPFR, mpfr_div(X[i, c], X[i, c], a[r, i], RNDN))
    bad = mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


@njit(nogil=True, fastmath=False, cache=False)
def _product(A, B, X, product):
    """A @ B into X. Returns the MPFR flags no result may have."""
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    for i in range(A.shape[0]):
        for j in range(B.shape[1]):
            rc = mpfr_mul(X[i, j], A[i, 0], B[0, j], RNDN)     # as in _rows, a sum starts at its first product
            for t in range(1, B.shape[0]):
                mpfr_mul(product, A[i, t], B[t, j], RNDN)
                rc = mpfr_add(X[i, j], X[i, j], product, RNDN)
            _store_i32(X[i, j]+RC_FROM_MPFR, rc)
    bad = mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


@njit(nogil=True, fastmath=False, cache=False)
def _link_moments_and_T(X, w, project, prev, axis, nt, one, mon, mom, T, product):
    """Fuse monomial generation with w @ mon and project @ mon[:, :nt]. Returns bad MPFR flags."""
    nq, nr, nm = X.shape[0], project.shape[0], mom.shape[0]
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    for r in range(nq):
        wr = w[r]
        last = r == nq - 1
        for j in range(nm):
            if j == 0:
                val = one
            elif j < 4:
                val = X[r, j - 1]
            else:
                k = j - 4
                p = prev[k]
                src = X[r, p - 1] if p < 4 else mon[p - 4]
                val = mon[k]
                mpfr_mul(val, src, X[r, axis[k]], RNDN)
            if r == 0:
                rc = mpfr_mul(mom[j], wr, val, RNDN)
            else:
                mpfr_mul(product, wr, val, RNDN)
                rc = mpfr_add(mom[j], mom[j], product, RNDN)
            if last:
                _store_i32(mom[j] + RC_FROM_MPFR, rc)
        for i in range(nr):
            p_ir = project[i, r]
            for j in range(nt):
                val = one if j == 0 else (X[r, j - 1] if j < 4 else mon[j - 4])
                if r == 0:
                    rc = mpfr_mul(T[i, j], p_ir, val, RNDN)
                else:
                    mpfr_mul(product, p_ir, val, RNDN)
                    rc = mpfr_add(T[i, j], T[i, j], product, RNDN)
                if last:
                    _store_i32(T[i, j] + RC_FROM_MPFR, rc)
    bad = mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


def _addresses(values):
    held = np.ascontiguousarray(values)     # an object array holds its elements' addresses
    return np.frombuffer((ctypes.c_char*held.nbytes).from_address(held.ctypes.data), np.int64).reshape(held.shape)+_H3.MPFR_OFFSET


def solve(A, B, precision, check):
    """A X = B as mpfr_lu solves it, or None for a zero pivot or an MPFR flag: mpfr_lu then decides.

    Every element of A and B must be a gmpy2.mpfr of this precision, as for stiffness, and so must the context's.
    """
    n = len(A)
    slots, X = -A, -B       # new numbers for the kernels to write to: their values are not used
    a, (total, product, _) = _addresses(slots), _scratch_for(precision)
    rows, count, order = np.empty(n, np.int64), np.empty(n, np.int64), np.empty((n, n), np.int64)
    check()
    if _factor(_addresses(A), a, rows, order, count, product):
        return None
    check()
    if _substitute(a, rows, order, count, _addresses(B), _addresses(X), total, product):
        return None
    return X


def matmul(A, B, precision):
    """A @ B as NumPy evaluates it on MPFR numbers, or None for an exceptional MPFR flag: A @ B then decides.

    Values, signs of zero and the last operation's rc are the same. An inexact result alone is not exceptional.
    A and B are matching matrices with no empty side. Their elements and the context must be as for solve, and the
    context must round to nearest.
    """
    X = -np.full((len(A), B.shape[1]), G.mpfr(0, precision), object)    # a new number in every entry
    return None if _product(_addresses(A), _addresses(B), _addresses(X), _scratch_for(precision)[0]) else X


def link_moments_and_T(x, w, project, prev, axis, nt, precision):
    """Fuse values(x, nm) with w @ mon and project @ mon[:, :nt], or None on an MPFR flag.

    Values, signs of zero and final ternary rc match matmul. Every element of x, w and project must be a gmpy2.mpfr
    of this precision and the context must round to nearest. Shapes and contiguity are not checked: x is (nq, 3) with
    nq > 0, w is (nq,), project is (nr, nq), prev and axis are contiguous 1D int64 arrays of length nm - 4 describing
    degree >= 2 monomial parents (1 <= prev < j, 0 <= axis < 3), as in hho_k2_closure.parents, and 0 <= nt <= nm.
    The caller must keep inputs live across the call.
    """
    n_mon = len(prev)
    nm = n_mon + 4
    zero = G.mpfr(0, precision)
    one = G.mpfr(1, precision)
    mom = -np.full(nm, zero, object)
    T = -np.full((project.shape[0], nt), zero, object)
    scratch = _scratch_for(precision, count=n_mon + 1)
    mon_addrs = np.array(scratch[:-1], np.int64)
    bad = _link_moments_and_T(
        _addresses(x), _addresses(w), _addresses(project), prev, axis, nt,
        id(one) + _H3.MPFR_OFFSET, mon_addrs, _addresses(mom), _addresses(T), scratch[-1],
    )
    return None if bad else (mom, T)


def _scratch_for(precision, count=3):
    """Thread-local MPFR scalars (and their mpfr_t addresses) reused across strips on this thread."""
    cached = getattr(_THREAD_SCRATCH, 'by_precision', None)
    if cached is None:
        cached = {}
        _THREAD_SCRATCH.by_precision = cached
    key = (precision, count)
    entry = cached.get(key)
    if entry is None:
        saved = mpfr_flags_save()
        try:
            objs = tuple(G.mpfr(0, precision) for _ in range(count))
        finally:
            mpfr_flags_restore(saved, FLAGS_ALL)
        entry = (objs, tuple(id(obj)+_H3.MPFR_OFFSET for obj in objs))
        cached[key] = entry
    return entry[1]


def _noop():
    return None


def _measure_dispatch(pool, width):
    """Minimum per-submit empty-task latency (ns) across three batches of ``width`` tasks."""
    best = None
    for _ in range(3):
        t0 = perf_counter_ns()
        futures = []
        try:
            for _ in range(width):
                futures.append(pool.submit(_noop))
        except BaseException:
            pool.shutdown(wait=True, cancel_futures=True)
            raise
        wait(futures)
        elapsed = perf_counter_ns() - t0
        if best is None or elapsed < best:
            best = elapsed
    return best / width


def _occupied_workers():
    seen = {}
    for name in ('atlas_tectonics._private.integration.heat.functionals_parallel',
                 'private_heat_functionals_parallel_r1'):
        mod = sys.modules.get(name)
        if mod is not None and hasattr(mod, 'low_beside_workers'):
            seen[id(mod)] = mod
    return sum(mod.low_beside_workers() for mod in seen.values())


def thread_plan():
    """Return (width, mode, total_cores) from resources_gate, or (1, 'manual', 1) when MPFR is not TLS-safe.

    Manual mode returns widths['heat'] or cores - 1 without baking in active low_beside workers; Dispatcher applies the
    occupied-core cap dynamically without re-sampling load. Adaptive mode reads live load and free memory and passes a
    1 MiB per-thread hint to launch_width (not booked against WorkBudget)."""
    if not TLS_SAFE:
        return 1, 'manual', 1
    from atlas_shared.machine import resources_gate, resources_monitor
    machine = resources_monitor.reading()
    chosen = resources_gate.setting(machine)
    total_cores, _ = resources_gate.run_cores(machine, chosen)
    return resources_gate.launch_width(machine, chosen, 1 << 20, stage='heat'), chosen['mode'], total_cores


def _mirrored(out):
    """The whole symmetric matrix, made in place from its upper half. The copy keeps the sign of a zero."""
    for i in range(len(out)-1):
        out[i+1:, i] = out[i, i+1:]
    return out


def stiffness(R, GR, H, WD, W, scale, precision, block, check, *, pool=None):
    """The local stiffness as binary64, or None if MPFR raised a flag: the Python expressions then decide.

    It is symmetric, so only the upper half is computed, and only that half can raise a flag here.

    scale and every element of the five arrays must be a gmpy2.mpfr. The kernel reads their memory directly and does not
    check: any other type, even a plain 0, can end the process.

    With a ThreadPoolExecutor ``pool`` (when MPFR is TLS-safe and there are multiple strips), check() runs once before
    submitting, then every strip is submitted up front and the remaining check() polls run on the calling thread in
    strip order during collection (not before launching each strip). Unstarted futures are cancelled and submitted
    futures are drained via wait(futures) before returning or raising. If pool.submit raises after possibly queueing
    work, pool is shut down with wait=True, cancel_futures=True."""
    nl = R.shape[1]
    out = np.empty((nl, nl))
    operands = [_addresses(values) for values in (R, GR, H, WD, W)]
    scale_at = id(scale)+_H3.MPFR_OFFSET
    ranges = [(first, min(nl, first+block)) for first in range(0, nl, block)]

    def strip(first, last):
        return _rows(first, last, *operands, scale_at, _scratch_for(precision), out)

    if pool is None or not TLS_SAFE or len(ranges) == 1:
        for first, last in ranges:
            check()
            if strip(first, last):
                return None
        return _mirrored(out)
    check()
    futures = []
    try:
        for span in ranges:
            futures.append(pool.submit(strip, *span))
    except BaseException:
        pool.shutdown(wait=True, cancel_futures=True)
        raise
    try:
        for index, future in enumerate(futures):
            if index:
                check()
            if future.result():
                return None
        return _mirrored(out)
    finally:
        for future in futures:
            future.cancel()
        wait(futures)


class Dispatcher:
    """Per-assembly pool with periodic adaptive re-sampling and empty-dispatch work-vs-overhead admission."""

    def __init__(self):
        self.pool = None
        self.width = 0
        self.base_width = 0
        self.total_cores = 0
        self.mode = None
        self.next_probe = 0.0
        self.ns_per_entry = None
        self.overhead_per_submit_ns = None
        self._warmed = bool(_rows.nopython_signatures)
        self._reported_reduction = None

    def close(self):
        pool, self.pool = self.pool, None
        self.width = 0
        self.overhead_per_submit_ns = None
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)

    def _refresh(self):
        now = perf_counter()
        sampled = False
        if self.mode is None or (self.mode == 'adaptive' and now >= self.next_probe):
            self.base_width, self.mode, self.total_cores = thread_plan()
            self.next_probe = now + RECHECK_SECONDS
            sampled = True
        occupied = _occupied_workers()
        width = max(1, min(self.base_width, self.total_cores - occupied))
        if width < self.base_width:
            state = (width, self.base_width, occupied)
            if state != self._reported_reduction:
                from atlas_shared.execution.run_logging import emit
                emit('WARNING', f'heat stiffness: {width} of {self.base_width} requested threads admitted '
                     f'({occupied} low-beside active)')
                self._reported_reduction = state
        else:
            self._reported_reduction = None
        resized = (width != self.width)
        if resized:
            self.close()
            self.width = width
            if width > 1:
                self.pool = ThreadPoolExecutor(max_workers=width)
        if self.pool is not None and (resized or sampled):
            self.overhead_per_submit_ns = _measure_dispatch(self.pool, self.width)

    def worth_threading(self, nl, block):
        n_strips = (nl + block - 1) // block
        if (n_strips <= 1 or self.pool is None or self.width <= 1
                or self.ns_per_entry is None or self.overhead_per_submit_ns is None):
            return False
        serial_ns = (nl * nl) * self.ns_per_entry
        waves = (n_strips + self.width - 1) // self.width
        dispatch_ns = self.overhead_per_submit_ns * n_strips
        return dispatch_ns + waves * (min(block, nl) * nl) * self.ns_per_entry < serial_ns

    def run(self, R, GR, H, WD, W, scale, precision, block, check):
        nl = R.shape[1]
        n_strips = (nl + block - 1) // block
        if not self._warmed:
            # First call compiles _rows; do not charge cold JIT time to ns_per_entry.
            out = stiffness(R, GR, H, WD, W, scale, precision, block, check)
            self._warmed = True
            return out
        if self.ns_per_entry is None:
            t0 = perf_counter_ns()
            out = stiffness(R, GR, H, WD, W, scale, precision, block, check)
            if out is not None:
                self.ns_per_entry = (perf_counter_ns() - t0) / (nl * nl)
            return out
        if n_strips > 1:
            self._refresh()
        pool = self.pool if self.worth_threading(nl, block) else None
        return stiffness(R, GR, H, WD, W, scale, precision, block, check, pool=pool)
