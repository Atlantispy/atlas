"""WP16 immutable, bounded, byte-exact diagnostic transport.

This is storage integrity, never scientific admission. Only the atomic writer
remains here.

The existing WorkBudget owns all admissions. No retained-scope replacement,
cache, background work, codec installation or original-file rewrite occurs.
"""
from __future__ import annotations

from atlas_shared.errors import AtlasError
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace

from atlas_shared.execution.budgets import WorkBudget
from atlas_shared.execution.save_points import SavePointRefused, ordinary_info

FORMAT = 'atlas.diagnostic-capture.v1'
MAGIC = b'ATCP16\x00\x01'
MAX_CHUNK_BYTES = 65536
MAX_HEADER_BYTES = 65536
DEFAULT_MAX_BYTES = 4 << 30
# Covers bounded JSON input, parse/freeze structures, hash/file state and Python
# overhead. This is conservative logical accounting, not measured process RSS.
HEADER_WORK_BYTES = 8 << 20
STREAM_WORK_BYTES = 5 * MAX_CHUNK_BYTES + 32768
OWNER_BYTES = 4096
PREAMBLE = struct.Struct('<8sI')
FRAME = struct.Struct('<cQBII32s32s')
FOOTER = struct.Struct('<cQQ32s32s')
class CaptureError(ValueError, AtlasError):
    """Invalid, changed, incomplete or unsupported capture."""


class _Lease:
    """A lease follows retained traceback frames as well as ordinary owners."""
    def __init__(self, budget, count, purpose):
        self._context = None
        context = budget.reserve(count, category='capture:' + purpose)
        context.__enter__()
        self._context = context

    def close(self):
        context, self._context = self._context, None
        if context is not None:
            context.__exit__(None, None, None)

    def __del__(self):
        self.close()


def _limits(budget, logical, stored):
    if not isinstance(budget, WorkBudget):
        raise TypeError('capture requires an existing WorkBudget')
    if any(type(n) is not int or not 0 <= n <= (1 << 63) - 1
           for n in (logical, stored)):
        raise ValueError('capture limits must be bounded nonnegative integers')


def _plain_path(path, *, missing=False):
    try:
        checked, info = ordinary_info(path, existing=not missing)
    except SavePointRefused as exc:
        raise CaptureError(str(exc)) from exc
    if info is None:
        parent_info = checked.parent.lstat()
        if not stat.S_ISDIR(parent_info.st_mode):
            raise CaptureError('capture parent is not a directory')
    elif not stat.S_ISREG(info.st_mode):
        raise CaptureError('capture must be a regular single-link file')
    return checked, info


def _write_all(target, data, check):
    view = memoryview(data)
    offset = 0
    while offset < len(view):
        check()
        written = target.write(view[offset:])
        if type(written) is not int or not 0 < written <= len(view) - offset:
            raise OSError('capture write made no progress or returned invalid length')
        offset += written


def _encode(raw, backend, level, budget):
    rule = SimpleNamespace(codec='zstd', shuffle='none', level=level,
                           dictionary_sha256=None)
    bound = backend.encode_workspace_bound(len(raw), 'u1', rule)
    lease = _Lease(budget, bound, 'encode')
    label, payload = backend.encode(raw, 'u1', rule)
    if label == 'raw':
        code = 0
    elif label == f'wp10-zstd-v1:none:{level}:-':
        code = 1
    else:
        raise CaptureError('unexpected native compression label')
    lease.close()
    return code, payload


def _result(header, raw_hash, raw_bytes, stored_bytes, count, codecs, file_hash):
    return {'format': FORMAT, 'kind': header['kind'],
            'representation': header['representation'],
            'raw_sha256': raw_hash.hexdigest(), 'raw_bytes': raw_bytes,
            'stored_bytes': stored_bytes, 'chunks': count,
            'codec_counts': dict(codecs), 'container_sha256': file_hash.hexdigest()}


def _write_frames(target, chunks, header, budget, backend, check,
                  max_logical_bytes, max_stored_bytes):
    lease = _Lease(budget, STREAM_WORK_BYTES, 'writer-stream')
    encoded = json.dumps(header, ensure_ascii=True, allow_nan=False,
                         sort_keys=True, separators=(',', ':')).encode('ascii')
    if len(encoded) > MAX_HEADER_BYTES:
        raise CaptureError('capture header exceeds size limit')
    file_hash, raw_hash = hashlib.sha256(), hashlib.sha256()
    stored_bytes = raw_bytes = count = 0
    codecs = {'raw': 0, 'zstd': 0}

    def emit(data):
        nonlocal stored_bytes
        if stored_bytes + len(data) + FOOTER.size > max_stored_bytes:
            raise CaptureError('capture exceeds stored-byte limit')
        _write_all(target, data, check)
        file_hash.update(data)
        stored_bytes += len(data)

    emit(PREAMBLE.pack(MAGIC, len(encoded)))
    emit(encoded)
    emit(hashlib.sha256(encoded).digest())
    pending = bytearray()

    def frame(raw):
        nonlocal count, raw_bytes
        check()
        if raw_bytes + len(raw) > max_logical_bytes:
            raise CaptureError('capture exceeds logical-byte limit')
        code, payload = (0, raw) if header['codec'] == 'raw' else _encode(
            raw, backend, header['level'], budget)
        raw_digest = hashlib.sha256(raw).digest()
        stored_digest = raw_digest if code == 0 else hashlib.sha256(payload).digest()
        emit(FRAME.pack(b'C', count, code, len(raw), len(payload), raw_digest, stored_digest))
        emit(payload)
        raw_hash.update(raw)
        raw_bytes += len(raw)
        count += 1
        codecs['zstd' if code else 'raw'] += 1

    for part in chunks:
        check()
        # Reject the aggregate before appending or invoking a codec.
        if raw_bytes + len(pending) + len(part) > max_logical_bytes:
            raise CaptureError('capture exceeds logical-byte limit')
        offset = 0
        while offset < len(part):
            take = min(MAX_CHUNK_BYTES - len(pending), len(part) - offset)
            pending.extend(part[offset:offset + take])
            offset += take
            if len(pending) == MAX_CHUNK_BYTES:
                frame(bytes(pending))
                pending.clear()
    if pending:
        frame(bytes(pending))
    footer = FOOTER.pack(b'F', count, raw_bytes, raw_hash.digest(), file_hash.digest())
    _write_all(target, footer, check)
    file_hash.update(footer)
    stored_bytes += len(footer)
    result = _result(header, raw_hash, raw_bytes, stored_bytes, count, codecs, file_hash)
    pending.clear()
    lease.close()
    return result


def write_capture(path, chunks, *, kind, representation='exact-bytes', metadata=None,
                  budget, codec='zstd', level=3, backend=None, check=lambda: None,
                  max_logical_bytes=DEFAULT_MAX_BYTES,
                  max_stored_bytes=DEFAULT_MAX_BYTES):
    """Publish one new immutable capture atomically; existing paths are refused."""
    _limits(budget, max_logical_bytes, max_stored_bytes)
    check()
    path, _ = _plain_path(path, missing=True)
    lease = _Lease(budget, HEADER_WORK_BYTES, 'writer-header')
    native = backend if codec == 'zstd' else None
    header = {'format': FORMAT, 'kind': kind, 'representation': representation,
              'metadata': {} if metadata is None else metadata,
              'codec': codec, 'level': level,
              'backend_sha256': None if native is None else native.library_sha256}
    temporary = None
    try:
        fd, name = tempfile.mkstemp(prefix='.' + path.name + '-', suffix='.tmp', dir=path.parent)
        temporary = Path(name)
        with os.fdopen(fd, 'wb', buffering=0) as target:
            result = _write_frames(target, chunks, header, budget, native, check,
                                   max_logical_bytes, max_stored_bytes)
            target.flush()
            os.fsync(target.fileno())
        check()
        _plain_path(path, missing=True)
        if os.name == 'nt':
            # Windows rename refuses an existing destination atomically.
            os.rename(temporary, path)
        else:
            # POSIX rename overwrites; exclusive link publication does not.
            os.link(temporary, path)
            temporary.unlink()
        temporary = None
        header = None
        lease.close()
        return result
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
