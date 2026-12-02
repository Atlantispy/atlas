"""Thread-safe namespaced LRU memo bounded by accounted entry bytes.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from fractions import Fraction
import sys
import threading

ENTRY_OVERHEAD_BYTES = 128


def memo_bytes(value):
    """Recursive byte footprint for exact rational, Decimal and container memo values."""
    size = sys.getsizeof(value)
    kind = type(value)
    if kind in (tuple, list, frozenset, set):
        return size + sum(memo_bytes(item) for item in value)
    if kind is dict:
        return size + sum(memo_bytes(k) + memo_bytes(v) for k, v in value.items())
    if kind is Fraction:
        return size + sys.getsizeof(value.numerator) + sys.getsizeof(value.denominator)
    return size


class BoundedLRUMemo:
    """Thread-safe namespaced LRU memo bounded by accounted entry bytes."""

    def __init__(self, cap_fn, namespaces=()):
        self._cap_fn = cap_fn
        self._lock = threading.RLock()
        self._order = {}
        self.tables = {name: {} for name in namespaces}
        self.entries = 0
        self.bytes = 0

    def clear(self):
        """Remove all cached entries while preserving registered namespace dicts."""
        with self._lock:
            for table in self.tables.values():
                table.clear()
            self._order.clear()
            self.entries = 0
            self.bytes = 0

    def get(self, name, key):
        """Return cached value for (name, key) and mark most recently used, or None."""
        cap = self._cap_fn()
        if cap is None or cap <= 0:
            return None
        with self._lock:
            cap = self._cap_fn()
            if cap is None or cap <= 0:
                return None
            table = self.tables.get(name)
            if table is None:
                return None
            value = table.get(key)
            if value is None:
                return None
            order_key = (name, key)
            size = self._order.pop(order_key, None)
            if size is not None:
                self._order[order_key] = size
            return value

    def put(self, name, key, value):
        """Store (name, key, value) if within cap, evicting oldest entries first."""
        cap = self._cap_fn()
        if cap is None or cap <= 0:
            return
        size = ENTRY_OVERHEAD_BYTES + memo_bytes(key) + memo_bytes(value)
        if size > cap:
            return
        order_key = (name, key)
        with self._lock:
            cap = self._cap_fn()
            if cap is None or cap <= 0 or size > cap:
                return
            old_size = self._order.pop(order_key, None)
            if old_size is not None:
                self.tables[name].pop(key, None)
                self.entries -= 1
                self.bytes -= old_size
            while self._order and self.bytes + size > cap:
                evict_name, evict_key = next(iter(self._order))
                evict_size = self._order.pop((evict_name, evict_key))
                self.tables[evict_name].pop(evict_key, None)
                self.entries -= 1
                self.bytes -= evict_size
            if self.bytes + size > cap:
                return
            table = self.tables.get(name)
            if table is None:
                table = self.tables[name] = {}
            table[key] = value
            self._order[order_key] = size
            self.entries += 1
            self.bytes += size
