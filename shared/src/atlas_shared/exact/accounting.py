"""Conservative exact-rational bit-width and retained-scratch byte accounting.

Pure standard library only; no runtime backend or caller-policy imports.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from fractions import Fraction
import math


def rational_bits(value):
    """Return bit width of a finite int, float or Fraction, else None."""
    if type(value) is int:
        return max(1, value.bit_length())
    if type(value) is Fraction:
        return max(1, value.numerator.bit_length() + value.denominator.bit_length())
    if type(value) is float and math.isfinite(value):
        # Binary64 numerator and denominator before conversion, including a
        # subnormal. A fixed upper bound avoids allocating them before admission.
        return 2150
    return None


def work_bytes(bits, count, *, pairs=0):
    """Workspace for count exact operands of summed bit width bits and optional pair work."""
    return 65536 + 128 * bits + 256 * count + 256 * pairs


def keep_bytes_from_payload(count, payload_bytes, objects=0, *, base=1024):
    """Retained-scratch bytes from a scalar count and their summed payload bytes."""
    return base + 128 * count + 128 * objects + 4 * payload_bytes


def keep_bytes(values, objects=0, *, bits=rational_bits):
    """Conservative retained-scratch byte estimate for exact rational sequences."""
    return keep_bytes_from_payload(len(values), sum((bits(v) + 7) // 8 for v in values), objects)
