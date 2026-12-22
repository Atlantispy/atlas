"""Compiled last step of the 160-bit local stiffness in hho_k2_closure._Basis.build.

Each entry gets the operations of the Python expressions there, in the same order, on the same MPFR values, so its
binary64 result is the same bit for bit. No MPFR number leaves the kernel. Import only once
certification_kernel._h3_module() has returned the module that checked and bound the MPFR library.
"""
import ctypes
import sys

import gmpy2 as G
import numpy as np
from numba import njit

_H3 = sys.modules['private_heat_compiled_dot_r1']
_P, _I = _H3._P, _H3._I
RNDN = 0
FLAGS_ALL, FLAGS_BAD = _H3.FLAGS_ALL, _H3.FLAGS_BAD
mpfr_mul, mpfr_add = _H3.mpfr_mul, _H3.mpfr_add
mpfr_flags_save, mpfr_flags_clear, mpfr_flags_restore = _H3.mpfr_flags_save, _H3.mpfr_flags_clear, _H3.mpfr_flags_restore
mpfr_sub = _H3._bind('mpfr_sub', _I, [_P, _P, _P, _I])
mpfr_get_d = _H3._bind('mpfr_get_d', ctypes.c_double, [_P, _I])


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


def stiffness(R, GR, H, WD, W, scale, precision, block, check):
    """The local stiffness as binary64, or None if MPFR raised a flag: the Python expressions then decide. check() runs
    before every block of rows.

    scale and every element of the five arrays must be a gmpy2.mpfr. The kernel reads their memory directly and does not
    check: any other type, even a plain 0, can end the process."""
    nl = R.shape[1]
    out = np.empty((nl, nl))
    scratch = np.array([G.mpfr(0, precision) for _ in range(3)], object)
    operands = [_addresses(values) for values in (R, GR, H, WD, W)]
    scratch_at = tuple(_addresses(scratch).tolist())
    for first in range(0, nl, block):
        check()
        if _rows(first, min(nl, first+block), *operands, id(scale)+_H3.MPFR_OFFSET, scratch_at, out):
            return None
    return out
