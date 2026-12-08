"""Thread-safe namespaced LRU memo bounded by accounted entry bytes.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

from fractions import Fraction
import sys
import threading

ENTRY_OVERHEAD_BYTES = 128


def memo_bytes(value, _seen=None):
    """Byte footprint for exact rational, Decimal and container memo values.

    A container reached more than once is held once and counted once: a record and an index of its own
    rows share every row. Fractions and scalars are counted at each reference.
    """
    seen = set() if _seen is None else _seen
    getsizeof, total, stack = sys.getsizeof, 0, [value]
    while stack:
        item = stack.pop()
        kind = type(item)
        if kind is Fraction:
            total += getsizeof(item._numerator) + getsizeof(item._denominator)
        elif kind is tuple or kind is list:
            if id(item) in seen:
                continue
            seen.add(id(item))
            # Most members are scalars: count them here, and stack only the containers.
            for child in item:
                child_kind = type(child)
                if child_kind is Fraction:
                    total += getsizeof(child._numerator) + getsizeof(child._denominator) + getsizeof(child)
                elif (child_kind is tuple or child_kind is list or child_kind is dict or child_kind is frozenset
                        or child_kind is set):
                    stack.append(child)
                else:
                    total += getsizeof(child)
        elif kind is dict or kind is frozenset or kind is set:
            if id(item) in seen:
                continue
            seen.add(id(item))
            stack.extend(item)
            if kind is dict:
                stack.extend(item.values())
        total += getsizeof(item)
    return total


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
        seen = set()
        size = ENTRY_OVERHEAD_BYTES + memo_bytes(key, seen) + memo_bytes(value, seen)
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
