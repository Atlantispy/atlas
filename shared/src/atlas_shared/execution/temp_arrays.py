"""Numeric scratch space owned by a caller's ExitStack."""
from contextlib import ExitStack
from io import BytesIO, RawIOBase
from math import prod
import mmap
import weakref
from operator import index
from tempfile import TemporaryFile

import numpy as np

from . import process_meter


def _integer(value):
    if isinstance(value, (bool, np.bool_)):
        raise TypeError('expected an integer, got a boolean')
    return index(value)


def _layout(shape, dtype, threshold_bytes):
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
    return dims, dt, threshold_bytes


def temp_array(stack, shape, dtype=float, *, threshold_bytes=1 << 24):
    """Allocate uninitialised scratch. No mapped view may outlive stack."""
    dims, dt, threshold_bytes = _layout(shape, dtype, threshold_bytes)
    if prod(dims) * dt.itemsize < threshold_bytes:
        return np.empty(dims, dtype=dt)
    handle = stack.enter_context(TemporaryFile())
    mapped = np.memmap(handle, dtype=dt, mode='w+', shape=dims)
    stack.callback(mapped._mmap.close)
    return mapped


_UNSET = object()


def real_room_bytes(budget):
    """Memory left now before the budget's ``rss_cap_bytes`` or the machine's reserve, negative once past either.

    None without a cap. Zero when memory can't be read, so that arrays go to disk.
    """
    cap = getattr(budget, 'rss_cap_bytes', None)
    if cap is None:
        return None
    import psutil
    from atlas_shared.machine import resources_gate, resources_monitor
    try:
        available = resources_monitor.free_memory()
    except (OSError, psutil.Error):
        return 0
    rss = resources_monitor.process_rss()
    if rss is None:
        return 0
    room = resources_gate.resource_room(available_bytes=available, worker_bytes=0, tree_rss_bytes=rss[1],
                                        rss_cap_bytes=cap)
    return min(room['os_room_bytes'], room['cap_room_bytes'])


def effective_threshold(budget, *, threshold_bytes=None, floor_bytes=16 << 20, headroom_fraction=.25,
                        room_bytes=_UNSET):
    """The largest array to keep in memory. ``room_bytes`` is a reading the caller already has; None ignores
    real memory."""
    if threshold_bytes is not None:
        return _integer(threshold_bytes)
    book = (floor_bytes if budget is None else
            max(floor_bytes, int(headroom_fraction * max(0, budget.available_bytes))))
    room = real_room_bytes(budget) if room_bytes is _UNSET else room_bytes
    return book if room is None else min(book, max(1, int(headroom_fraction * room)))


class _WindowOwner:
    """A borrowed view can keep the mapping alive past the requested close."""

    def __init__(self, store, start, stop, write):
        self._store = store
        self._mapping = None
        self._array = None
        shape = (stop-start, *store.shape[1:])
        count = (stop-start)*store._stride
        if not count:
            self._array = np.empty(shape, store.dtype)
        elif store.is_ram:
            self._array = store._ram[start:stop].view()
        else:
            offset = start*store._stride
            lead = offset % mmap.ALLOCATIONGRANULARITY
            length = lead+count
            access = mmap.ACCESS_WRITE if write else mmap.ACCESS_READ
            with ExitStack() as leases:
                if store.budget is not None:
                    leases.enter_context(store.budget.reserve(length, category=store.category))
                    leases.enter_context(process_meter.burst(store.budget, length))
                self._mapping = mm = mmap.mmap(store._handle.fileno(), length, access=access,
                                              offset=offset-lead)
                # A surviving NumPy base or memoryview owns mm even if the stack
                # and array owner have both gone away. Never finalise on a slice.
                self._release = weakref.finalize(mm, _release_mapping, leases.pop_all(), store._handle)
                self._array = np.frombuffer(mm, store.dtype, offset=lead).reshape(shape)
        self._array.flags.writeable = write

    @property
    def array(self):
        if self._array is None:
            raise RuntimeError('closed window')
        return self._array

    def close(self):
        self._array = None
        if self._mapping is not None:
            try:
                self._mapping.close()
            except BufferError:
                return False
            self._mapping = None
            self._release()
        if self._store._active is self:
            self._store._active = None
        return True

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def _release_mapping(leases, handle):
    # The file reference survives until the last exported buffer has gone.
    leases.close()


def _transfer_raw(raw, offset, view, step, write, on_chunk=None):
    raw.seek(offset)
    pos, total = 0, len(view)
    while pos < total:
        if on_chunk is not None:
            on_chunk()
        with view[pos:min(total, pos+step)] as chunk:
            done = raw.write(chunk) if write else raw.readinto(chunk)
        if not done:
            raise OSError('short write on temporary store') if write else EOFError('unexpected end of temporary store')
        pos += done


class BoundedMappedArray:
    """Axis-zero scratch. The caller funds owned copies and borrows RAM only in scope."""

    def __init__(self, stack, shape, dtype=float, *, budget=None, category='array-window',
                 window_bytes=64 << 20, threshold_bytes=None, readonly=False, _stream=None):
        threshold = effective_threshold(budget, threshold_bytes=threshold_bytes)
        self.shape, self.dtype, self.threshold_bytes = _layout(shape, dtype, threshold)
        self.window_bytes = _integer(window_bytes)
        if self.window_bytes <= 0 or not self.dtype.itemsize or self.dtype.subdtype:
            raise ValueError('expected a positive window and fixed-width scalar dtype')
        self.budget, self.category, self.readonly = budget, category, readonly
        self._stride = prod(self.shape[1:])*self.dtype.itemsize
        self.nbytes = self.shape[0]*self._stride
        self._active = self._raw = self._handle = self._ram = None
        self._closed = False
        if _stream is not None and not isinstance(_stream, BytesIO):
            stack.callback(self.close)
            self._handle = _stream
            _stream.flush()
            if _stream.seek(0, 2) != self.nbytes:
                raise ValueError('wrong stream size')
            return
        ram = self.nbytes <= threshold
        if ram and budget is not None:
            if _stream is None:
                stack.enter_context(budget.reserve(self.nbytes, category=category))
            else:
                ram = stack.enter_context(budget.try_reserve(self.nbytes, category=category))
        stack.callback(self.close)
        if ram:
            self._ram = np.empty(self.shape, self.dtype)
        else:
            # Only owned files guarantee positional writes without buffered read-ahead.
            self._handle = TemporaryFile(buffering=0)
            inner = getattr(self._handle, 'file', self._handle)  # Windows wrapper
            if isinstance(inner, RawIOBase):
                self._raw = inner
            self._handle.truncate(self.nbytes)
        if _stream is not None:
            with _stream.getbuffer() as buf:
                if len(buf) != self.nbytes:
                    raise ValueError('wrong stream size')
                if ram:
                    self._ram.reshape(-1).view(np.uint8)[:] = buf
                else:
                    _transfer_raw(self._handle, 0, buf, min(self.window_bytes, 16 << 20), True)
        if ram and readonly:
            self._ram.flags.writeable = False

    @classmethod
    def from_stream(cls, stack, stream, shape, dtype=float, **options):
        """Take custody of a complete binary stream, including promotion overlap."""
        try:
            return cls(stack, shape, dtype, _stream=stream, **options)
        finally:
            if isinstance(stream, BytesIO):
                stream.close()

    @property
    def is_ram(self):
        return self._ram is not None

    def close(self):
        self._closed = True
        if self._active is not None and not self._active.close():
            return False
        if self._handle is not None:
            self._handle.close()
        self._raw = self._ram = None
        return True

    def _range(self, start, stop):
        if self._closed:
            raise RuntimeError('closed array')
        start, stop = _integer(start), _integer(stop)
        if not 0 <= start <= stop <= self.shape[0]:
            raise IndexError('invalid window bounds')
        return start, stop

    def ram_view(self, start, stop):
        start, stop = self._range(start, stop)
        if not self.is_ram:
            raise RuntimeError('file-backed array')
        view = self._ram[start:stop].view()
        view.flags.writeable = False
        return view

    def open_window(self, start, stop, *, write=False):
        start, stop = self._range(start, stop)
        if write and self.readonly:
            raise ValueError('read-only array')
        if (stop-start)*self._stride > self.window_bytes:
            raise ValueError('window too large')
        if self._active is not None and (self._active._array is not None or not self._active.close()):
            raise RuntimeError('previous window still borrowed')
        self._active = _WindowOwner(self, start, stop, write)
        return self._active

    def map_window(self, start, stop, fn, *, write=False):
        with self.open_window(start, stop, write=write) as win:
            return fn(win.array)

    def _transfer(self, start, array, write, *, _on_chunk=None):
        start, stop = self._range(start, start+len(array))
        if array.dtype != self.dtype or array.shape[1:] != self.shape[1:]:
            raise ValueError('incompatible slice')
        if write and self.readonly:
            raise ValueError('read-only array')
        if start == stop:
            return
        if self._stride > self.window_bytes:
            raise ValueError('window too large')
        if self._active is not None and (self._active._array is not None or not self._active.close()):
            raise RuntimeError('previous window still borrowed')
        if self.is_ram:
            if _on_chunk is not None:
                _on_chunk()
            if write:
                self._ram[start:stop] = array
            else:
                array[:] = self._ram[start:stop]
            return
        if array.nbytes == 0:
            return
        if self._raw is not None and array.flags.c_contiguous and array.dtype.kind in 'biufc':
            if not write and not array.flags.writeable:
                raise ValueError('assignment destination is read-only')
            _transfer_raw(self._raw, start*self._stride, memoryview(array).cast('B'),
                          min(self.window_bytes, 16 << 20), write, on_chunk=_on_chunk)
            return
        step = max(1, self.window_bytes // max(1, self._stride))
        for pos in range(start, stop, step):
            end = min(stop, pos+step)
            with self.open_window(pos, end, write=write) as win:
                if write:
                    win.array[:] = array[pos-start:end-start]
                else:
                    array[pos-start:end-start] = win.array

    def copy_into(self, start, dest):
        self._transfer(start, dest, False)

    def write_slice(self, start, source):
        self._transfer(start, source, True)

    def read_slice(self, start, stop, *, max_copy_bytes=None):
        start, stop = self._range(start, stop)
        cap = self.window_bytes if max_copy_bytes is None else _integer(max_copy_bytes)
        if (stop-start)*self._stride > cap:
            raise ValueError('copy too large')
        result = np.empty((stop-start, *self.shape[1:]), self.dtype)
        self.copy_into(start, result)
        result.flags.writeable = False
        return result
