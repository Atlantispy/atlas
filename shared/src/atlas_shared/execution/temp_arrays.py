"""Numeric scratch space owned by a caller's ExitStack."""
from math import prod
from operator import index
from tempfile import TemporaryFile

import numpy as np


def _integer(value):
    if isinstance(value, (bool, np.bool_)):
        raise TypeError('expected an integer, got a boolean')
    return index(value)


def temp_array(stack, shape, dtype=float, *, threshold_bytes=1 << 24):
    """Allocate uninitialised scratch. No mapped view may outlive stack."""
    dt = np.dtype(dtype)
    if dt.hasobject:
        raise TypeError('scratch arrays cannot contain Python objects')
    threshold_bytes = _integer(threshold_bytes)
    if threshold_bytes <= 0:
        raise ValueError('threshold_bytes must be positive')
    dims = (shape,) if hasattr(shape, '__index__') else tuple(shape)
    dims = tuple(map(_integer, dims))
    if not dims or min(dims) < 0:
        raise ValueError('expected one or more non-negative dimensions')
    if prod(dims) * dt.itemsize < threshold_bytes:
        return np.empty(dims, dtype=dt)
    handle = stack.enter_context(TemporaryFile())
    mapped = np.memmap(handle, dtype=dt, mode='w+', shape=dims)
    stack.callback(mapped._mmap.close)
    return mapped
