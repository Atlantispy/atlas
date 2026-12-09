"""Decode a completed-tile checkpoint total: a [numerator, denominator] pair of hex strings."""
from fractions import Fraction


def decode(value):
    n, d = (int(x, 16) for x in value)
    return Fraction(n, d)
