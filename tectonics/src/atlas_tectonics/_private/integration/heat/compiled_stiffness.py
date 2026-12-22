"""Compiled last step of the 160-bit local stiffness in hho_k2_closure._Basis.build.

Each entry gets the operations of the Python expressions there, in the same order, on the same MPFR values, so its
binary64 result is the same bit for bit. No MPFR number leaves the kernel. Import only once
certification_kernel._h3_module() has returned the module that checked and bound the MPFR library.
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
mpfr_sub = _H3._bind('mpfr_sub', _I, [_P, _P, _P, _I])
mpfr_get_d = _H3._bind('mpfr_get_d', ctypes.c_double, [_P, _I])
TLS_SAFE = (bool(_H3._bind('mpfr_buildopt_tls_p', _I, [])())
            and not bool(_H3._bind('mpfr_buildopt_sharedcache_p', _I, [])()))
_THREAD_SCRATCH = threading.local()


@njit(nogil=True, fastmath=False, cache=False)
def _rows(first, last, R, GR, H, WD, W, scale, scratch, out):
    """Rows first to last of (R.T @ GR + [H; 0] - [0; WD P] + diag W)*scale. Returns the MPFR flags no result may have."""
    total, part, product = scratch
    saved = mpfr_flags_save()
    mpfr_flags_clear(FLAGS_ALL)
    for i in range(first, last):
        for j in range(R.shape[1]):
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
                if j < 10:
                    mpfr_add(part, part, WD[row, j], RNDN)
                mpfr_sub(total, total, part, RNDN)
                face, at = divmod(row, 6)
                column = j-10-6*face
                if 0 <= column < 6:
                    mpfr_add(total, total, W[face, at, column], RNDN)
            mpfr_mul(total, total, scale, RNDN)
            out[i, j] = mpfr_get_d(total, RNDN)
    bad = mpfr_flags_save() & FLAGS_BAD
    mpfr_flags_restore(saved, FLAGS_ALL)
    return bad


def _addresses(values):
    return np.fromiter(map(id, values.flat), np.int64, values.size).reshape(values.shape)+_H3.MPFR_OFFSET


def _scratch_for(precision):
    """Three thread-local MPFR scalars (and their mpfr_t addresses) reused across strips on this thread."""
    cached = getattr(_THREAD_SCRATCH, 'by_precision', None)
    if cached is None:
        cached = {}
        _THREAD_SCRATCH.by_precision = cached
    entry = cached.get(precision)
    if entry is None:
        saved = mpfr_flags_save()
        try:
            objs = tuple(G.mpfr(0, precision) for _ in range(3))
        finally:
            mpfr_flags_restore(saved, FLAGS_ALL)
        entry = (objs, tuple(id(obj)+_H3.MPFR_OFFSET for obj in objs))
        cached[precision] = entry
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


def stiffness(R, GR, H, WD, W, scale, precision, block, check, *, pool=None):
    """The local stiffness as binary64, or None if MPFR raised a flag: the Python expressions then decide.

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
        return out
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
        return out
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
