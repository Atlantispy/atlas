"""Pure-stdlib 3D exact vector helpers, axial edge-pose certification and canonical set digests.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from fractions import Fraction
import hashlib


def vec3_dot(a, b):
    """Return the exact dot product of two 3-vectors."""
    return sum(x * y for x, y in zip(a, b, strict=True))


def vec3_cross(a, b):
    """Return the exact cross product of two 3-vectors."""
    return a[1]*b[2] - a[2]*b[1], a[2]*b[0] - a[0]*b[2], a[0]*b[1] - a[1]*b[0]


def pose_edge_cross_normal_error(values):
    """Return uncertified cross normal and conservative L1 product error for two ray boxes."""
    (p, ep), (q, eq) = values
    normal = vec3_cross(p, q)
    error = ep * sum(map(abs, q)) + eq * sum(map(abs, p)) + ep * eq
    return normal, error


def certify_axial_edge_pose(axis, normal, error, directions, rotations):
    """Certify fixed axial orientation of a coaxial moving edge cross product, or return None."""
    if (all(not any(vec3_cross(axis, w)) for w in rotations)
            and all(not vec3_dot(axis, direction) for direction in directions)):
        # Every exact ray stays in axis-perp, so its cross product
        # is axial. Strict separation excludes zero/reversal; no epsilon.
        centre = vec3_dot(axis, normal)
        padding = error * sum(map(abs, axis))
        if centre > padding:
            return axis, Fraction(0), Fraction(0)
        if centre < -padding:
            return tuple(-x for x in axis), Fraction(0), Fraction(0)
    return None


def canonical_set_sha256(keys, encode_item, *, memo=None):
    """Return SHA-256 hex digest of sorted distinct encoded items, optionally memoised by key."""
    if memo is None:
        items = {encode_item(key) for key in keys}
    else:
        items = set()
        for key in keys:
            memo_key = tuple(key) if type(key) is list else key
            encoded = memo.get(memo_key)
            if encoded is None:
                encoded = encode_item(memo_key)
                memo[memo_key] = encoded
            items.add(encoded)
    return hashlib.sha256(b'\n'.join(sorted(items))).hexdigest()
