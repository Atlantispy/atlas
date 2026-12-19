"""Compiled convex clip behind integration/geometry/wall_measures._clip2, interval producers only.

GMP's rational functions are called by address in the DLL gmpy2 itself loaded, and results are written into gmpy2 rationals made beforehand.
The GIL is held throughout (no nogil): GMP allocates on these calls through the functions gmpy2 installed.

Added for the landing: compiled_clip(poly, line), which _clip2 calls after its lease form through the public switch
W._compiled_clip; the scratch pool per thread; install(), the only writer of that switch.
compiled_clip returns W._clip2's value, types and objects for a call the kernel was proved on (poly a non-empty tuple
of pairs of int or Fraction and line a tuple of three Fractions, or on the GMP route pairs of gmpy2 mpq and three mpq,
all by exact type), and None for any other call, which
_clip2 then runs by today's statements. Import fails (any exception; the caller records 'unavailable') unless the
versions, the DLL, the object layout and the self-test all hold. Module-level run-time state is lower-case.
"""
import ctypes
from fractions import Fraction
from atlas_shared.exact.exact_arithmetic import reduced_fraction
import os
from pathlib import Path
import threading

from atlas_tectonics._exact_runtime import selected
from atlas_tectonics.integration.geometry.exact_gmp import CEILING_BITS

G = selected.library()      # the selected exact backend's own gmpy2, never one the setting declined
if G is None:
    raise ImportError('compiled clip requires gmpy2 exact arithmetic')
import numba  # noqa: E402
import numpy as np  # noqa: E402
from numba import njit  # noqa: E402

REVIEWED = (('gmpy2', '2.3.2'), ('numba', '0.65.1'), ('limbsize', 64))
if (G.version(), numba.__version__, G.mp_limbsize()) != tuple(v for _, v in REVIEWED):
    raise ImportError('compiled clip is written only for %r' % (REVIEWED,))
if numba.config.DISABLE_JIT or os.name != 'nt' or ctypes.sizeof(ctypes.c_void_p) != 8:
    raise ImportError('compiled clip requires enabled numba JIT on 64-bit Windows')

_P, _I = ctypes.c_int64, ctypes.c_int   # Win64: a pointer travels in the same register as an int64
_gmp_path = Path(G.__file__).resolve().parent.parent/'gmpy2.libs'/'libgmp-10.dll'
try:
    _gmp = ctypes.CDLL(str(_gmp_path))
    _kernel32 = ctypes.WinDLL('kernel32')
    _kernel32.GetModuleHandleW.restype = ctypes.c_void_p
    _kernel32.GetModuleHandleW.argtypes = [ctypes.c_wchar_p]
    if _kernel32.GetModuleHandleW('libgmp-10.dll') != _gmp._handle:
        raise ImportError('the GMP DLL is not the one gmpy2 loaded')

    def _bind(name, restype, argtypes):
        function = getattr(_gmp, name)
        function.restype, function.argtypes = restype, argtypes
        return function

    mpq_mul = _bind('__gmpq_mul', None, [_P, _P, _P])
    mpq_add = _bind('__gmpq_add', None, [_P, _P, _P])
    mpq_sub = _bind('__gmpq_sub', None, [_P, _P, _P])
    mpq_div = _bind('__gmpq_div', None, [_P, _P, _P])
    mpq_equal = _bind('__gmpq_equal', _I, [_P, _P])
    mpq_cmp_si = _bind('__gmpq_cmp_si', _I, [_P, ctypes.c_long, ctypes.c_ulong])
except (OSError, AttributeError) as error:
    raise ImportError('GMP entry points unavailable: %s' % error) from error

MPQ_OFFSET = 16      # MPQ_Object.q after PyObject_HEAD (gmpy2.h:133-137)
SCRATCH = 3          # f and two temporaries
USUAL_NEW = 2        # a line cuts a convex polygon's boundary twice; more is retried with room for every edge


def _layout_ok():
    """MPQ_Object.q read back from gmpy2-made values: numerator and denominator sizes and first limbs."""
    for n, d in ((3, 7), (-(1 << 70)-5, (1 << 130)+1)):
        q = G.mpq(n, d)
        base = id(q)+MPQ_OFFSET
        for value, at in ((n, base), (d, base+16)):      # mpz_t: int alloc, int size, limb pointer
            size = ctypes.c_int.from_address(at+4).value
            limb = ctypes.c_uint64.from_address(ctypes.c_void_p.from_address(at+8).value).value
            if size != (1 if value > 0 else -1)*((abs(value).bit_length()+63)//64) or limb != abs(value) & (2**64-1):
                return False
    return G.mpq(1)*1 is not G.mpq(1)*1


if not _layout_ok():
    raise ImportError('gmpy2 rational layout differs from the one this file reads')

UNCHANGED, RETRY = -1, -2


@njit(cache=False)
def _clip(buf, n, room):
    """buf holds addresses of mpq_t: line 0-2, scratch 3-5, signs from 6, then the polygon (2n), the fresh outputs
    (2n) and, written here, the result (up to 2n): i >= 0 is input vertex i, -(k+1) is fresh pair k. Returns
    UNCHANGED (the polygon itself), RETRY (more than `room` new vertices), 0 (empty) or the number of entries."""
    a, b, c = buf[0], buf[1], buf[2]
    f, t, u = buf[3], buf[4], buf[5]
    xy, fresh, out = 6+n, 6+3*n, 6+5*n
    low = high = 0
    sign = np.empty(n, np.int64)
    for i in range(n):
        mpq_mul(t, a, buf[xy+2*i])
        mpq_mul(u, b, buf[xy+2*i+1])
        mpq_add(t, t, u)
        mpq_add(buf[6+i], t, c)
        s = mpq_cmp_si(buf[6+i], 0, 1)
        sign[i] = 1 if s > 0 else (-1 if s < 0 else 0)
        low, high = min(low, sign[i]), max(high, sign[i])
    if low >= 0:
        return UNCHANGED
    if high <= 0:
        return 0
    made = new = 0
    entries = np.empty(2*n, np.int64)
    for i in range(n):
        j = i+1 if i+1 < n else 0
        if sign[i] >= 0:
            entries[made] = i
            made += 1
        if sign[i]*sign[j] < 0:
            if new == room:
                return RETRY
            mpq_sub(t, buf[6+i], buf[6+j])
            mpq_div(f, buf[6+i], t)
            for k in range(2):
                mpq_sub(t, buf[xy+2*j+k], buf[xy+2*i+k])
                mpq_mul(t, f, t)
                mpq_add(buf[fresh+2*new+k], buf[xy+2*i+k], t)
            new += 1
            entries[made] = -new
            made += 1
    if made < 3:
        return 0
    kept = 0
    for m in range(made):
        e, p = entries[m], entries[m-1 if m else made-1]
        x = xy+2*e if e >= 0 else fresh+2*(-e-1)
        y = xy+2*p if p >= 0 else fresh+2*(-p-1)
        if mpq_equal(buf[x], buf[y]) == 0 or mpq_equal(buf[x+1], buf[y+1]) == 0:
            buf[out+kept] = e
            kept += 1
    return kept


_one = G.mpq(1)
_local = threading.local()   # scratch by polygon size, one pool per thread: two threads never share a buffer


def _room(pool, n):
    held = [_one*1 for _ in range(n+SCRATCH)]        # new, unshared rationals, kept alive for the life of the thread
    buf = np.zeros(6+7*n, np.int64)
    view = memoryview(buf)                           # item writes through the view cost less than numpy's
    for i, q in enumerate(held):
        view[3+i] = id(q)+MPQ_OFFSET
    room = pool[n] = (held, buf, view)
    return room


def clip(poly, line):
    """The clip on GMP rationals (the self-test's form): poly a tuple of (mpq, mpq), line three mpq."""
    if not poly:
        return ()
    entries, made = _kernel(poly, line)
    if entries is None:
        return poly
    return tuple(poly[e] if e >= 0 else (made[-2*e-2], made[-2*e-1]) for e in entries)


def _eligible(poly, line):
    """Exactly what the kernel was proved on, by exact type on every call: it reads its operands' memory by address."""
    if type(poly) is not tuple or not poly or type(line) is not tuple or len(line) != 3:
        return False
    bits = 0
    for q in line:
        if type(q) is not Fraction:      # an all-integer line divides to a float today: today's statements keep it
            return False
        bits += q.numerator.bit_length()+q.denominator.bit_length()
    for p in poly:
        if type(p) is not tuple or len(p) != 2:
            return False
        for q in p:
            if type(q) is int:
                bits += q.bit_length() or 1     # as rational_bits: a zero still counts one bit
            elif type(q) is Fraction:
                bits += q.numerator.bit_length()+q.denominator.bit_length()
            else:
                return False
    # The reference lease has no ceiling; past the GMP route's, today's Python statements keep the call.
    return bits <= CEILING_BITS


def _eligible_mpq(poly, line):
    """The kernel's own operands, by exact type: a nonempty tuple of (mpq, mpq) pairs and three mpq."""
    mpq = type(_one)  # gmpy2.mpq; its type stub does not declare the attribute
    if type(poly) is not tuple or not poly or type(line) is not tuple or len(line) != 3:
        return False
    return all(type(q) is mpq for q in line) and all(
        type(p) is tuple and len(p) == 2 and type(p[0]) is mpq and type(p[1]) is mpq for p in poly)


def compiled_clip(poly, line):
    """W._clip2's value, types and objects for an eligible call: `poly` itself when unchanged, the caller's kept
    vertices, new vertices as Fractions (as mpq for an all-mpq call). None for any other call: _clip2 then goes
    on with today's statements."""
    if not _eligible(poly, line):
        return clip(poly, line) if _eligible_mpq(poly, line) else None
    mpq = G.mpq
    entries, made = _kernel(tuple((mpq(p[0]), mpq(p[1])) for p in poly), (mpq(line[0]), mpq(line[1]), mpq(line[2])))
    if entries is None:
        return poly
    return tuple(poly[e] if e >= 0 else (reduced_fraction(made[-2*e-2]), reduced_fraction(made[-2*e-1]))
                 for e in entries)


def _kernel(poly, line):
    """poly, line: GMP rationals, held by the caller for the call. (None, made) when unchanged, else (entries, made)."""
    n = len(poly)
    pool = getattr(_local, 'pool', None)
    if pool is None:
        pool = _local.pool = {}
        _local.spares = {}
    _, buf, view = pool.get(n) or _room(pool, n)
    spares = _local.spares
    view[0], view[1], view[2] = id(line[0])+MPQ_OFFSET, id(line[1])+MPQ_OFFSET, id(line[2])+MPQ_OFFSET
    at = 6+n
    for p in poly:
        view[at], view[at+1] = id(p[0])+MPQ_OFFSET, id(p[1])+MPQ_OFFSET
        at += 2
    for room in (min(USUAL_NEW, n), n):
        # Outputs made beforehand (gmpy2 arithmetic returns a new, unhashed object). A set this thread never
        # handed out is written again rather than made again: only a clip returning vertices gives its set away.
        made = spares.pop(room, None) or [_one*1 for _ in range(2*room)]
        at = 6+3*n
        for q in made:
            view[at] = id(q)+MPQ_OFFSET
            at += 1
        count = _clip(buf, n, room)
        if count <= 0:
            spares[room] = made
        if count != RETRY:
            break
    if count == UNCHANGED:
        return None, made
    return view[6+5*n:6+5*n+count].tolist(), made


def same(got, want):
    """Value for value: every coordinate the same numerator and denominator."""
    return len(got) == len(want) and all(
        (int(g.numerator), int(g.denominator)) == (int(w.numerator), int(w.denominator))
        for gp, wp in zip(got, want) for g, w in zip(gp, wp))


def _self_test():
    """This machine's gmpy2 object layout is the one the kernel reads memory by: nine clips against the statements."""
    from atlas_tectonics.integration.geometry import wall_measures as W

    q = G.mpq
    square = ((q(0), q(0)), (q(2), q(0)), (q(2), q(2)), (q(0), q(2)))
    bow = ((q(0), q(0)), (q(2), q(2)), (q(2), q(0)), (q(0), q(2)), (q(1), q(-1)), (q(1), q(3)))   # 6 crossings
    cases = [(square, (q(1), q(0), q(-1))), (square, (q(1, 3), q(-2, 7), q(1, 5))), (square, (q(1), q(1), q(5))),
             (square, (q(-1), q(0), q(-3))), (square, (q(1), q(1), q(-2))), (square, (q(1), q(0), q(-2))),
             (square[:3], (q(3, 11), q(5, 13), q(-(1 << 80)-1, (1 << 79)+3))), (bow, (q(0), q(1), q(-1, 2))),
             (square+square[:1], (q(1), q(0), q(-1)))]
    # An installed switch now takes mpq calls too: the oracle must be the statements themselves.
    saved, W._compiled_clip = W._compiled_clip, None
    try:
        for poly, line in cases:
            want, got = W._clip2(poly, line), clip(poly, line)
            if not same(got, want) or any(type(g) is not type(_one) or hash(g) != hash(w)
                                          for gp, wp in zip(got, want) for g, w in zip(gp, wp)):
                return False
    finally:
        W._compiled_clip = saved
    return True


if not _self_test():
    raise ImportError('compiled clip self-test differs from the reference statements')
_clip.disable_compile()

def install():
    """Set the wall clip switch and return the installed route label."""
    from atlas_tectonics.integration.geometry import wall_measures as W
    W._compiled_clip = compiled_clip
    return 'compiled:numba-gmp'
