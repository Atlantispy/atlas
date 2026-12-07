"""Compiled B.support plan and screen: the pooled width plan and the binary64 distance lower bounds.

``_plan_and_lower`` performs ``private_heat_support_basis_resources_r1._pooled_plan`` and every
``private_heat_functionals_kernel_r1._distance_lower`` of one face in one pass over the observation
pool, in int64 and binary64. Both return exactly the Python figures: ``support`` enters it only when the
closed-form width bound below proves no int64 operation can overflow. Imported only after a worker is
ready (numpy/Numba stay out of worker start-up); the Numba cache lives under the shared ``numba_cache``.
"""
import math
import sys
from array import array
from pathlib import Path

import numpy as np
from numba import njit

from atlas_tectonics._private import numba_cache
from atlas_tectonics._private import private_heat_functionals_kernel_r1 as F
from atlas_tectonics._private import private_heat_support_basis_resources_r1 as B
from atlas_tectonics._private.integration.heat import low_ledger_inventory as L

_ZERO, _DIGIT, _DIGIT_BITS = sys.getsizeof(0), sys.int_info.sizeof_digit, sys.int_info.bits_per_digit


@njit(nogil=True, fastmath=False, cache=False)
def _plan_and_lower(w, b64, cw, cb64, bits, slot_base, int_zero, int_digit, digit_bits):
    m = w.shape[0]
    lower = np.empty(m, dtype=np.float64)
    cached = 0
    top = numerator = wide = total = difference = 0
    dyadic = True
    for i in range(m):
        n = 1
        d = 1
        y = True
        for k in range(3):
            # _add(shape, centre): subtract
            a = w[i, k, 0]
            b = w[i, k, 1]
            ay = w[i, k, 2] != 0
            c = cw[k, 0]
            dc = cw[k, 1]
            ad = 0 if a == 0 or dc == 0 else a+dc
            cb = 0 if c == 0 or b == 0 else c+b
            num = max(ad, cb)+(1 if ad and cb else 0)
            bits = max(bits, (a+b)+(c+dc)+(ad+cb+num+b+dc)+(num+b+dc))
            if ay and cw[k, 2] != 0:
                e = max(b, dc)
                s_n = max(a+e-b, c+e-dc)+1
                s_d = e
                s_y = True
            else:
                s_n = max(a+dc, c+b)+1
                s_d = b+dc
                s_y = False
            # _multiply(s, s)
            num = 0 if s_n == 0 else s_n+s_n
            bits = max(bits, 2*(s_n+s_d)+2*(num+s_d+s_d))
            mn = s_n+s_n
            md = s_d+s_d-(1 if s_y else 0)
            # _add(running, square)
            ad = 0 if n == 0 or md == 0 else n+md
            cb = 0 if mn == 0 or d == 0 else mn+d
            num = max(ad, cb)+(1 if ad and cb else 0)
            bits = max(bits, (n+d)+(mn+md)+(ad+cb+num+d+md)+(num+d+md))
            if y and s_y:
                e = max(d, md)
                n = max(n+e-d, mn+e-md)+1
                d = e
            else:
                n, d = max(n+md, mn+d)+1, d+md
                y = False
        cached += (slot_base+int_zero+int_digit*((n+digit_bits-1)//digit_bits)
                   + int_zero+int_digit*((d+digit_bits-1)//digit_bits)
                   + 8*(max(64, (n+63)//64+2)+max(64, (d+63)//64+2)))
        top = max(top, d)
        numerator = max(numerator, n)
        difference = n-d if i == 0 else max(difference, n-d)
        wide = max(wide, n+3*d)
        total = max(total, n+d)
        dyadic = dyadic and y
        # F._distance_lower
        low = 0.
        for k in range(3):
            lo = b64[i, 2*k]
            hi = b64[i, 2*k+1]
            clo = cb64[2*k]
            chi = cb64[2*k+1]
            if not (math.isfinite(lo) and math.isfinite(hi) and math.isfinite(clo) and math.isfinite(chi)):
                continue
            if hi < clo:
                gap = clo-hi
            elif chi < lo:
                gap = lo-chi
            else:
                continue
            gap = max(0., np.nextafter(gap, -np.inf)) if math.isfinite(gap) else 0.
            term = gap*gap
            term = max(0., np.nextafter(term, -np.inf)) if math.isfinite(term) else 0.
            candidate = low+term
            if math.isfinite(candidate):
                low = max(0., np.nextafter(candidate, -np.inf))
        lower[i] = low
    chosen = difference+top if dyadic else numerator
    bits = max(bits, 2*(2*chosen+2*top+1+wide), 2*(chosen+3*top+1+2*total))
    return cached, bits, lower


def plan_and_lower(pool, c, bits, centre):
    """(cached, bits, binary64 lower-bound array) equal to ``_pooled_plan`` and the screen's lower bounds, or None when the
    width bound does not prove int64 safe (the caller then keeps the Python plan).

    Every width the plan reaches is at most 12W+6 for the largest input width W (three subtract, square and
    add steps), every expression width at most 288W+128 and every cached slot under 16W+4096 bytes; the gate
    keeps all three, and their sums over the pool, below 2**62. It runs in Python before any array is made."""
    widths, bounds, widest = pool._fast
    W = max(widest, *(max(s.numerator, s.denominator) for s in c))
    m = len(pool.shapes)
    if W >= 1 << 50 or bits >= 1 << 61 or m*(16*W+4096) >= 1 << 62:
        return None
    enclosures = [F._enclosure(value)[0] for value in centre]
    cached, bits, lower = _plan_and_lower(
        np.frombuffer(widths, dtype=np.int64).reshape(m, 3, 3), np.frombuffer(bounds, dtype=np.float64).reshape(m, 6),
        np.array([(s.numerator, s.denominator, s.dyadic) for s in c], dtype=np.int64),
        np.array([bound for pair in enclosures for bound in pair], dtype=np.float64),
        bits, L._FRACTION_ZERO_SIZE+160, _ZERO, _DIGIT, _DIGIT_BITS)
    return int(cached), int(bits), lower


def _warm():
    # The production types: writable C arrays from np.frombuffer(array) and np.array.
    _plan_and_lower(np.frombuffer(array('q', [1]*9), dtype=np.int64).reshape(1, 3, 3),
                    np.frombuffer(array('d', [0.]*6), dtype=np.float64).reshape(1, 6),
                    np.ones((3, 3), dtype=np.int64), np.zeros(6), 1075, 1, 1, 1, 30)


_SCHEMA = 'atlas.heat-support.v1'
_SOURCES = (Path(__file__),)


def prewarm_cache(cache_root, *, lock=False, source_identity=None):
    return numba_cache.prewarm_cache(
        cache_root, schema=_SCHEMA, source_paths=_SOURCES, module_prefix='compiled_heat_support',
        dispatchers=(_plan_and_lower,), entrypoints=(_plan_and_lower,), self_test=_warm,
        label='heat support', staging_prefix='heat-support', lock=lock, source_identity=source_identity)


def ensure_warm_cache(*, source_identity=None):
    return numba_cache.ensure_warm_cache(
        numba_cache.default_cache_root('heat-support-cache', env_var='ATLAS_HEAT_SUPPORT_CACHE_ROOT'),
        schema=_SCHEMA, source_paths=_SOURCES, prewarm_module=__name__, label='heat support',
        source_identity=source_identity)


def install(cache_dir=None):
    def apply():
        B._compiled_plan, B._route_tried = plan_and_lower, True

    def clear():
        B._compiled_plan = None

    info = numba_cache.install_cached_route(
        cache_dir=cache_dir, env_cache_var='ATLAS_HEAT_SUPPORT_CACHE', env_key_var='ATLAS_HEAT_SUPPORT_CACHE_KEY',
        dispatchers=(_plan_and_lower,), entrypoints=(_plan_and_lower,), load_entrypoints=_warm,
        label='heat support', route_name='compiled:numba-heat-support', require_cache_dir=True,
        apply_hook=apply, clear_hook=clear)
    return {'route': info['route'], 'generation': info['generation']}
