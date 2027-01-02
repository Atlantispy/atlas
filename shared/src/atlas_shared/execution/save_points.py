"""Keys, paths and an append-only framed log for saved stage results, shared by every domain.

A saved result is found by what can change it: its request and inputs, its family's contract, the numerical
runtime and the ledger limits. The package version is not part of a key; a caller records the producing
build beside the result as provenance. No domain package is imported here.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import functools
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import tempfile
import time
import zlib

from atlas_shared.errors import AtlasError

_SHA256 = re.compile(r'[0-9a-f]{64}')
FRAME = struct.Struct('<8sII32s32s')      # magic, binding length, payload length, sha256(binding), sha256(payload)
COMMIT = struct.Struct('<8sQQI32s')       # magic, batch start, batch bytes, batch entries, batch digest
PACK = struct.Struct('<8sIIII32s')        # magic, text length, stored length, entries, crc32 of these, sha256(stored)
PACK_ENTRY = struct.Struct('<II')         # binding length, payload length; the two follow
# One group of results: enough text to repeat itself (#147: saved results shrink to about a tenth), little to expand for one read.
# A caller books at least 64 KiB beyond an entry's own bytes to read it: room for the text and stored bytes of one group.
PACK_BYTES = 1 << 15
HOLD_ENTRIES = 64
HOLD_BYTES = 1 << 20


class SavePointCorrupt(ValueError, AtlasError):
    """A saved file is damaged in a way that is not an interrupted final write. Nothing is repaired."""


class SavePointRefused(ValueError, AtlasError):
    """A key, path or lock request that cannot be honoured."""


def canonical(value):
    """Sorted compact ASCII JSON; a non-finite float is refused."""
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('ascii')


def absolute_path(path):
    value = os.path.abspath(os.fspath(path))
    if os.name == 'nt' and not value.startswith('\\\\?\\'):
        value = '\\\\?\\UNC\\'+value[2:] if value.startswith('\\\\') else '\\\\?\\'+value
    return Path(value)


def save_root(profile_row):
    """#126: the save's own root as written, the lexical common parent of its output and store (no file access)."""
    return os.path.commonpath([os.path.abspath(profile_row['output_directory']),
                               os.path.abspath(profile_row['store_directory'])])


def _same(a, b):
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def _under(path, root):
    path, root = os.path.normcase(os.path.normpath(path)), os.path.normcase(os.path.normpath(root)).rstrip(os.sep)
    return path == root or path.startswith(root+os.sep)


def relocation(old_root, new_root):
    """#126: ``{written prefix: where it now is}`` for a save written at ``old_root`` and now at ``new_root``."""
    return {os.path.normpath(old_root): os.path.normpath(new_root)}


def workspace_holding(native_root, tail):
    """#126: the workspace that holds the package folder ``native_root`` at a profile's relative ``native_root``
    (``tail``), or None when the folder does not end with it."""
    if not isinstance(native_root, (str, os.PathLike)) or type(tail) is not str or os.path.isabs(tail):
        return None
    parts, tail = Path(os.path.abspath(native_root)).parts, Path(tail).parts
    if not tail:
        return str(Path(*parts))
    if len(tail) < len(parts) and [os.path.normcase(p) for p in parts[-len(tail):]] == [os.path.normcase(p) for p in tail]:
        return str(Path(*parts[:-len(tail)]))
    return None


def profile_relocation(row, old_root, new_root, native_root=None):
    """#126: ``relocation(old_root, new_root)`` for a save with this profile, plus, with ``native_root`` (this package's
    folder), its workspace when outside the save: taken to be this package's checkout (the one holding
    ``native_root`` at the profile's relative ``native_root``). Records naming the workspace (a run's configuration)
    are rebased with the same map."""
    mapping = relocation(old_root, new_root)
    workspace, tail = row.get('workspace'), row.get('native_root')
    if native_root is not None and type(workspace) is str:
        here = workspace_holding(native_root, tail)
        if here is not None and not any(_under(workspace, tree) for tree in mapping):
            mapping[os.path.normpath(os.path.abspath(workspace))] = here
    return mapping


def relocate_profile(row, old_root, new_root, native_root=None):
    """#126: a run profile rebased with ``profile_relocation``; a query folder or historical-inputs file named relative
    to its workspace but lying in the moved save is named where it now is.

    A save that carries its own package (its workspace is the save, its ``native_root`` a folder inside it) continued
    on a package elsewhere (``native_root``, this package's folder) takes that package's workspace: the checkout
    holding ``tectonics/src``, else the folder holding it. Its import roots, driver and module paths follow."""
    mapping = profile_relocation(row, old_root, new_root, native_root)
    workspace, tail = row.get('workspace'), row.get('native_root')
    result = relocate(row, mapping)
    carried = (native_root is not None and type(workspace) is str and _same(workspace, old_root) and type(tail) is str
               and bool(Path(tail).parts) and not os.path.isabs(tail) and '..' not in Path(tail).parts
               and _under(os.path.join(old_root, tail), old_root))
    if carried:
        here = Path(os.path.abspath(native_root))
        new_ws, new_tail = workspace_holding(here, tail), tail
        if new_ws is None:
            checkout = here.name == 'src' and here.parent.name == 'tectonics'
            new_ws, new_tail = str(here.parents[1] if checkout else here.parent), 'tectonics/src' if checkout else here.name
        if not _same(new_ws, result['workspace']) or new_tail != tail:
            result = dict(result, workspace=new_ws, native_root=new_tail)
        if new_tail != tail:
            def swap(value):
                if type(value) is not str:
                    return value
                return new_tail if value == tail else new_tail+value[len(tail):] if value.startswith(tail+'/') else value
            if type(result.get('import_roots')) is list:
                result['import_roots'] = [swap(value) for value in result['import_roots']]
            if type(result.get('advance_driver')) is dict:
                result['advance_driver'] = dict(result['advance_driver'], path=swap(result['advance_driver'].get('path')))
            if type(result.get('modules')) is dict:
                result['modules'] = {name: swap(value) for name, value in result['modules'].items()}
    if type(workspace) is str:
        query, inputs = row.get('completed_query_directory'), row.get('historical_inputs')
        if type(query) is str and not os.path.isabs(query):
            rebased = relocate(os.path.join(workspace, query), mapping)
            if not _same(rebased, os.path.join(result['workspace'], query)):
                result = dict(result, completed_query_directory=rebased)
        path = inputs.get('path') if type(inputs) is dict else None
        if type(path) is str and not os.path.isabs(path):
            rebased = relocate(os.path.join(workspace, path), mapping)
            if not _same(rebased, os.path.join(result['workspace'], path)):
                result = dict(result, historical_inputs=dict(inputs, path=rebased))
    return result


def relocate(value, old_root, new_root=None, keep=()):
    """#126: ``value``, written while its save was at ``old_root``, with every absolute path string at or under a
    written prefix rebased lexically to where it now is (``relocation(old_root, new_root)``, or ``old_root`` itself
    when it is already such a map and ``new_root`` is None).

    Each string is rebased once, by the longest written prefix it lies under. Lists and dicts (keys too) are walked,
    except the values of dict keys in ``keep`` (a record's own history of where it was written); other values, paths
    outside every prefix and paths with ``..`` come back unchanged. Nothing is read from either place, so a copied or
    moved save resumes without touching where it used to be.
    """
    mapping = old_root if new_root is None else relocation(old_root, new_root)
    pairs = sorted(((os.path.normcase(os.path.normpath(old)).rstrip(os.sep) or os.sep, os.path.normpath(new))
                    for old, new in mapping.items() if not _same(old, new)), key=lambda pair: len(pair[0]), reverse=True)
    if not pairs:
        return value

    def move(item):
        if isinstance(item, dict):
            return {move(key): entry if key in keep else move(entry) for key, entry in item.items()}  # outputs keyed by path
        if isinstance(item, list):
            return [move(entry) for entry in item]
        if type(item) is not str or not os.path.isabs(item) or '..' in item.replace(os.sep, '/').split('/'):
            return item
        path = os.path.normpath(item)
        folded = os.path.normcase(path)
        for old, new in pairs:
            if folded == old:
                return new
            if folded.startswith(old+os.sep):
                return os.path.join(new, path[len(old)+1:])
        return item
    return move(value)


def plain_path(path, *, directory=None):
    """The absolute path of an existing file or folder that is not itself a link or junction.

    ``directory`` True requires a folder and False a regular file; None accepts either.
    """
    path = absolute_path(path)
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or os.path.isjunction(path):
        raise SavePointRefused('a saved path may not be a link: '+str(path))
    if directory is not None and not (stat.S_ISDIR if directory else stat.S_ISREG)(info.st_mode):
        raise SavePointRefused('a saved path of the wrong kind: '+str(path))
    return path


def _plain_or_absent(path):
    """Whether a file exists, as a plain file. An absent one has a plain folder; a link to nothing is refused."""
    path = absolute_path(path)
    try:
        plain_path(path, directory=False)
        return True
    except FileNotFoundError:
        if os.path.lexists(path):
            raise SavePointRefused('a saved path may not be a link: '+str(path)) from None
        plain_path(path.parent, directory=True)
        return False


def _sha256(value, label):
    if type(value) is not str or _SHA256.fullmatch(value) is None:
        raise SavePointRefused(label+' must be 64 lower-case hexadecimal characters')
    return value


def parse_digest(value):
    """Binary SHA-256 digest of 64 lower-case hexadecimal characters, else None."""
    if type(value) is str and _SHA256.fullmatch(value) is not None:
        return bytes.fromhex(value)
    return None


def _runtime_parts(runtime, seed):
    if (type(runtime) is not dict or not {'versions', 'binaries'} <= runtime.keys() <= {'backend', 'versions', 'binaries'}
            or type(seed) is not dict or not seed):
        raise SavePointRefused('an execution runtime record and an interpreter seed record are required')
    return runtime, seed


def runtime_compat_digest(runtime, seed):
    """One digest of the numerical runtime and interpreter seed, taken once when a store opens."""
    runtime, seed = _runtime_parts(runtime, seed)
    return hashlib.sha256(canonical({'execution_runtime': runtime, 'interpreter_seed': seed})).hexdigest()


def legacy_runtime_digest(prior_execution_identity, runtime, seed):
    """The runtime digest an earlier build keyed its saves by, from that build's own recorded identity.

    The identity comes from a named earlier attempt; none is ever written in source or found by a scan.
    """
    runtime, seed = _runtime_parts(runtime, seed)
    if runtime.keys() != {'versions', 'binaries'}:
        raise SavePointRefused('the earlier key holds the runtime record alone')
    return hashlib.sha256(canonical({
        'execution_identity': _sha256(prior_execution_identity, 'prior execution identity'),
        'execution_runtime': runtime, 'interpreter_seed': seed})).hexdigest()


def _producer_header(schema, contract, runtime_sha256):
    if type(schema) is not str or not schema or type(contract) is not str or not contract:
        raise SavePointRefused('a save key needs a schema and a contract')
    return _sha256(runtime_sha256, 'runtime digest')


def prepare_producer_key(*, schema, contract, runtime_sha256):
    """Bind the fixed fields once for a session. Return canonical bytes and the binary digest."""
    runtime = _producer_header(schema, contract, runtime_sha256)
    # In canonical key order the three changing fields are contiguous.
    prefix = canonical({'contract': contract})[:-1] + b','
    suffix = b',' + canonical({'runtime_sha256': runtime, 'schema': schema})[1:]

    def bind(*, ledger_ancestry, request, inputs=None):
        middle = canonical({'inputs': inputs, 'ledger_ancestry': ledger_ancestry, 'request': request})
        binding = b''.join((prefix, memoryview(middle)[1:-1], suffix))
        return binding, hashlib.sha256(binding).digest()

    return bind


def producer_save_key(*, schema, contract, runtime_sha256, ledger_ancestry, request, inputs=None):
    """(binding bytes, key) of a result its producer saves: no package version and no build identity."""
    runtime_sha256 = _producer_header(schema, contract, runtime_sha256)
    binding = canonical({'schema': schema, 'contract': contract,
                         'runtime_sha256': runtime_sha256,
                         'ledger_ancestry': ledger_ancestry, 'request': request, 'inputs': inputs})
    return binding, hashlib.sha256(binding).hexdigest()


class WriteCost:
    """The write cost of one family of saves: the bytes put on disk and the seconds taken to put them there.

    Observations only, for a run's record: never part of a key, binding or compared result.
    """
    __slots__ = ('bytes', 'seconds')

    def __init__(self):
        self.bytes, self.seconds = 0, 0.0

    def add(self, size, began):
        """Count one finished write of ``size`` bytes, begun at ``time.perf_counter()`` value ``began``."""
        self.bytes += size
        self.seconds += time.perf_counter()-began

    def record(self):
        return {'written_bytes': self.bytes, 'write_seconds': round(self.seconds, 3)}


class DirectoryLock:
    """The one writer of a save folder, held through ``owner.lock`` until closed or the process ends."""

    def __init__(self, directory):
        self.path = plain_path(directory, directory=True)/'owner.lock'
        self._file = None

    def __enter__(self):
        _plain_or_absent(self.path)
        self._file = open(self.path, 'a+b', buffering=0)
        try:
            if os.name == 'nt':
                import msvcrt
                self._file.seek(0)
                msvcrt.locking(self._file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BaseException:
            self.close()
            raise
        return self

    def close(self):
        if self._file is not None:
            self._file.close()
            self._file = None

    def __exit__(self, *_):
        self.close()


class FramedLog:
    """Append-only saved results in one file, written in batches of compressed groups.

    Each flush writes its groups, whole records with their own digest, then syncs once. Opening reads the whole
    file in order and checks every record. A final write the process did not finish is cut off; any other damage
    raises SavePointCorrupt and leaves the file as it is. The caller holds the folder's DirectoryLock.

    Before #147 a flush wrote one plain frame a result and a commit record. Those are still read, in the same file.
    A result's place is its frame's offset or, in a group, ~(the group's offset << 32 | its start in the text).
    """

    def __init__(self, path, *, magic, commit_magic, max_binding, max_payload, admit=None):
        if len(magic) != 8 or len(commit_magic) != 8 or magic == commit_magic:
            raise SavePointRefused('a framed log needs two distinct eight-byte marks')
        self.path = absolute_path(path)
        self.magic, self.commit_magic = magic, commit_magic
        self.pack_magic = hashlib.sha256(b'pack\0'+magic).digest()[:8]
        self.max_binding, self.max_payload = max_binding, max_payload
        self._admit = admit
        self._file = None
        self._index = {}
        self._pending = []
        self.pending_digests = set()
        self.pending_bytes = 0
        self.entry_count = self.file_bytes = self.truncated_tail_bytes = 0

    @property
    def indexed_count(self):
        return len(self._index)

    @property
    def pending_entries(self):
        return len(self._pending)

    @staticmethod
    def frame_bytes(binding, payload):
        """The most disk space one result can take: alone in its group, and of bytes zlib cannot shrink."""
        size = len(binding)+len(payload)
        return size+(size >> 10)+128

    def _commit(self, start, size, digests):
        head = struct.pack('<QQI', start, size, len(digests))
        mark = hashlib.sha256(b'commit\0'+head+b''.join(digests)).digest()
        return COMMIT.pack(self.commit_magic, start, size, len(digests), mark)

    def _frame_at(self, data, at):
        """(binding, payload, key digest, payload digest, length) of the whole frame at data[at:], else None."""
        if len(data)-at < FRAME.size:
            return None
        magic, blen, plen, key, mark = FRAME.unpack_from(data, at)
        if magic != self.magic or not 0 < blen <= self.max_binding or not 0 < plen <= self.max_payload:
            return None
        end = at+FRAME.size+blen+plen
        if end > len(data):
            return None
        binding, payload = data[at+FRAME.size:at+FRAME.size+blen], data[at+FRAME.size+blen:end]
        if hashlib.sha256(binding).digest() != key or hashlib.sha256(payload).digest() != mark:
            return None
        return binding, payload, key, mark, end-at

    def _pack_head(self, data, at=0):
        """(text length, stored length, entries, stored digest) of the group header at data[at:], else None."""
        if len(data)-at < PACK.size:
            return None
        magic, length, stored, entries, check, mark = PACK.unpack_from(data, at)
        whole = magic == self.pack_magic and zlib.crc32(data[at:at+PACK.size-36]) == check
        return (length, stored, entries, mark) if whole else None

    def _pack_text(self, body, length, mark=None):
        """A group's text; its stored bytes are hashed first when their digest is given."""
        try:
            if mark is None or hashlib.sha256(body).digest() == mark:
                return zlib.decompress(body, bufsize=length)
        except zlib.error:
            pass
        raise SavePointCorrupt('a saved group does not match its digest: '+str(self.path))

    def _scan(self, file, size, *, index=True, on_entry=None, bodies=True):
        """Check every frame (its body too unless ``bodies`` is false), indexing when ``index`` is true. Returns (offset reached, batch start, uncommitted digests)."""
        window = HOLD_BYTES+COMMIT.size+FRAME.size+self.max_binding+self.max_payload
        window += window >> 10          # text that does not compress is stored a little longer
        offset = start = 0
        digests = []

        def found(key, place, blen, plen):
            if index:
                if self._admit is not None and key not in self._index:
                    self._admit(len(self._index)+1)
                self._index[key] = (place, blen, plen)
            if on_entry is not None:
                on_entry(key, place, blen, plen)

        while offset < size:
            file.seek(offset)
            head = file.read(FRAME.size)
            if head[:8] == self.commit_magic and len(head) >= COMMIT.size:
                _, begun, length, entries, mark = COMMIT.unpack_from(head)
                if (not digests or begun != start or length != offset-start or entries != len(digests)
                        or self._commit(begun, length, digests) != head[:COMMIT.size]):
                    raise SavePointCorrupt('a commit record does not match the frames before it: '+str(self.path))
                offset += COMMIT.size
                start, digests = offset, []
                continue
            if head[:8] == self.pack_magic and len(head) >= PACK.size:
                group = self._pack_head(head)
                if group is None or digests:
                    raise SavePointCorrupt('a damaged group header, or a group after an uncommitted frame: '+str(self.path))
                length, stored, entries, mark = group
                if offset+PACK.size+stored <= size:
                    if bodies:
                        file.seek(offset+PACK.size)
                        text, at = self._pack_text(file.read(stored), length, mark), 0
                        while at < length:
                            blen, plen = PACK_ENTRY.unpack_from(text, at)
                            first = at+PACK_ENTRY.size
                            found(hashlib.sha256(text[first:first+blen]).digest(), ~(offset << 32 | at), blen, plen)
                            at = first+blen+plen
                    self.entry_count += entries
                    offset += PACK.size+stored
                    start = offset
                    continue
            if len(head) == FRAME.size and head[:8] == self.magic:
                _, blen, plen, key, mark = FRAME.unpack(head)
                total = FRAME.size+blen+plen
                if 0 < blen <= self.max_binding and 0 < plen <= self.max_payload and offset+total <= size:
                    body = file.read(blen+plen) if bodies else None
                    if bodies and (hashlib.sha256(body[:blen]).digest() != key
                                   or hashlib.sha256(body[blen:]).digest() != mark):
                        raise SavePointCorrupt('a saved frame does not match its digests: '+str(self.path))
                    found(key, offset, blen, plen)
                    digests.append(key+mark)
                    self.entry_count += 1
                    offset += total
                    continue
            # Not a whole record. It is an unfinished final write only if it lies within one flush of the
            # end, begins as a record would, and no whole record follows it.
            file.seek(offset)
            tail = file.read(window+1)
            if len(tail) > window:
                raise SavePointCorrupt('damage before the final write: '+str(self.path))
            if tail.strip(b'\0'):
                first = tail[:8]
                if not any(mark.startswith(first) for mark in (self.magic, self.commit_magic, self.pack_magic)):
                    raise SavePointCorrupt('an unreadable record: '+str(self.path))
                if first == self.magic and len(tail) >= FRAME.size:
                    _, blen, plen, key, _ = FRAME.unpack_from(tail)
                    if not (0 < blen <= self.max_binding and 0 < plen <= self.max_payload):
                        raise SavePointCorrupt('a frame header with impossible lengths: '+str(self.path))
                    if len(tail) >= FRAME.size+blen and hashlib.sha256(tail[FRAME.size:FRAME.size+blen]).digest() != key:
                        raise SavePointCorrupt('a frame header that does not match its binding: '+str(self.path))
                for mark in (self.magic, self.commit_magic, self.pack_magic):
                    at = tail.find(mark, 1)
                    while at >= 0:
                        whole = (self._frame_at(tail, at) is not None if mark == self.magic
                                 else len(tail)-at >= COMMIT.size if mark == self.commit_magic
                                 else self._pack_head(tail, at) is not None)
                        if whole:
                            raise SavePointCorrupt('a whole record follows a damaged one: '+str(self.path))
                        at = tail.find(mark, at+1)
            self.truncated_tail_bytes = size-offset
            break
        return offset, start, digests

    def open(self):
        """Open for appending, creating the file if absent; cut an unfinished final write."""
        self._file = open(self.path, 'r+b' if _plain_or_absent(self.path) else 'x+b', buffering=0)
        try:
            size = os.fstat(self._file.fileno()).st_size
            offset, start, digests = self._scan(self._file, size)
            self._file.seek(offset)
            changed = offset != size
            if changed:
                self._file.truncate(offset)
            if digests:       # whole frames whose commit record was not reached: they are checked; commit them
                self._write(self._commit(start, offset-start, digests))
                offset += COMMIT.size
            if changed or digests:
                os.fsync(self._file.fileno())
            self.file_bytes = offset
        except BaseException:
            self.close()
            raise
        return self

    @classmethod
    def scan_entries(cls, path, *, on_entry=None, **marks):
        """Check every frame and report (key_digest, place, binding_len, payload_len) without keeping the file open."""
        log = cls(path, **marks)
        with open(plain_path(log.path, directory=False), 'rb') as file:
            size = os.fstat(file.fileno()).st_size
            log._scan(file, size, index=False, on_entry=on_entry)
        return log.entry_count, size, log.truncated_tail_bytes

    @classmethod
    def count_retained(cls, path, **marks):
        """Results in a log this process never reads, for the store's entry quota. Changes nothing.

        The full scan's header, commit and final-write rules. An intact record's body is not read, so damage
        confined to a body is not detected; only a damaged final write is read, as the full scan reads it."""
        log = cls(path, **marks)
        with open(plain_path(log.path, directory=False), 'rb') as file:
            log._scan(file, os.fstat(file.fileno()).st_size, index=False, bodies=False)
        return log.entry_count

    def _write(self, data):
        view = memoryview(data)
        while view:
            count = os.write(self._file.fileno(), view)
            if count <= 0:
                raise OSError('short save write')
            view = view[count:]

    def append(self, binding, payload, *, binding_digest=None):
        """Hold one result for the next flush."""
        if self._file is None:
            raise SavePointRefused('this log is closed or a write to it failed')
        if not 0 < len(binding) <= self.max_binding or not 0 < len(payload) <= self.max_payload:
            raise SavePointRefused('a framed entry outside its size bounds')
        key = hashlib.sha256(binding).digest() if binding_digest is None else binding_digest
        if type(key) is not bytes or len(key) != 32:
            raise SavePointRefused('a binding digest must contain 32 bytes')
        self._pending.append((key, binding, payload))
        self.pending_digests.add(key)
        self.pending_bytes += self.frame_bytes(binding, payload)

    def drop(self):
        """Forget the held results, unwritten. Returns them."""
        pending, self._pending, self.pending_digests, self.pending_bytes = self._pending, [], set(), 0
        return pending

    def flush(self, check=None):
        """Write the held results as compressed groups. A refusing check drops them unwritten."""
        if not self._pending:
            return 0
        pending = self.drop()
        if check is not None:
            check()
        if self._file is None:
            raise SavePointRefused('this log is closed or a write to it failed')
        at = self.file_bytes
        parts, index, group, length = [], {}, [], 0
        for key, binding, payload in (*pending, (None, b'', b'')):
            size = PACK_ENTRY.size+len(binding)+len(payload)
            if group and (key is None or length+size > PACK_BYTES):     # a large result is alone in its group
                stored = zlib.compress(b''.join(group), 6)
                head = struct.pack('<8sIII', self.pack_magic, length, len(stored), len(group))
                parts += (head+struct.pack('<I', zlib.crc32(head))+hashlib.sha256(stored).digest(), stored)
                at += PACK.size+len(stored)
                group, length = [], 0
            if key is not None:
                index[key] = (~(at << 32 | length), len(binding), len(payload))
                group.append(PACK_ENTRY.pack(len(binding), len(payload))+binding+payload)
                length += size
        try:
            self._file.seek(self.file_bytes)
            self._write(b''.join(parts))
            os.fsync(self._file.fileno())
        except BaseException:
            self.close()      # what reached the file is unknown: the next open checks it
            raise
        self._index.update(index)
        self.entry_count += len(pending)
        self.file_bytes = at
        return len(pending)

    def size_of(self, key_digest):
        """The bytes a caller reserves before read() of a saved key, or None. A small result's group expands to PACK_BYTES."""
        found = self._index.get(key_digest)
        return None if found is None else FRAME.size+found[1]+found[2]

    def _read_entry(self, file, path, offset, blen, plen, binding, key_digest, verify=True):
        if offset < 0:
            offset, at = divmod(~offset, 1 << 32)
            file.seek(offset)
            group = self._pack_head(file.read(PACK.size))
            if group is not None:
                text = self._pack_text(file.read(group[1]), group[0], group[3] if verify else None)
                first = at+PACK_ENTRY.size
                if PACK_ENTRY.unpack_from(text, at) == (blen, plen) and text[first:first+blen] == binding:
                    return text[first+blen:first+blen+plen]
            raise SavePointCorrupt('a saved group changed after it was checked: '+str(path))
        expected = FRAME.size+blen+plen
        file.seek(offset)
        data = file.read(expected)
        if verify:
            frame = self._frame_at(data, 0)
        else:
            # The frame's digests were checked when this handle indexed it: its header and binding are read, not
            # hashed again.
            frame = None
            if len(data) == expected:
                magic, size, length, key, _ = FRAME.unpack_from(data)
                if magic == self.magic and (size, length) == (blen, plen):
                    frame = (data[FRAME.size:FRAME.size+blen], data[FRAME.size+blen:], key, None, expected)
        if frame is None or frame[4] != expected or frame[0] != binding or frame[2] != key_digest:
            raise SavePointCorrupt('a saved frame changed after it was checked: '+str(path))
        return frame[1]

    def read(self, binding, key_digest, *, verify=True):
        """The saved payload of exactly this binding, or None.

        ``verify=False`` (#91 Slice 4): trust the digests this open handle checked when it scanned or wrote the
        frame; the frame's place, header and binding are still compared. The trust ends with the handle: a reopen
        scans again."""
        found = self._index.get(key_digest)
        if found is None or self._file is None:
            return None
        offset, blen, plen = found
        return self._read_entry(self._file, self.path, offset, blen, plen, binding, key_digest, verify)

    @classmethod
    def read_entry(cls, path, offset, blen, plen, binding, key_digest, *, verify=True, **marks):
        """Read one saved frame at ``offset`` without keeping the file open.

        ``verify=False``: for a caller that scanned this file with scan_entries and has held the folder's lock since."""
        log = cls(path, **marks)
        with open(plain_path(log.path, directory=False), 'rb') as file:
            return log._read_entry(file, log.path, offset, blen, plen, binding, key_digest, verify)

    def close(self):
        self.drop()
        self._index.clear()
        if self._file is not None:
            try:
                self._file.close()
            finally:
                self._file = None


def _validate_retry(attempts, delay):
    if type(attempts) is not int or attempts < 1:
        raise SavePointRefused('attempts must be a positive integer')
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or not math.isfinite(delay) or delay < 0:
        raise SavePointRefused('delay must be a non-negative finite number')


def replace_with_retry(source, target, *, attempts=50, delay=0.02, replace=None):
    """Atomically replace ``target`` from ``source``, retrying PermissionError up to ``attempts`` total tries."""
    _validate_retry(attempts, delay)
    for attempt in range(attempts):
        try:
            return (replace or os.replace)(source, target)
        except PermissionError:
            if attempt + 1 >= attempts:
                raise
            time.sleep(delay)


def atomic_write(path, data, *, encoding='utf-8', newline='\n',
                 attempts=1, delay=0.02, fsync=True, best_effort_fsync=False, durable=False):
    """Write ``data`` (bytes, str, or streaming writer) through an exclusive sibling temp file, then replace ``path``."""
    _validate_retry(attempts, delay)
    if callable(data):
        binary = encoding is None
    elif isinstance(data, (bytes, bytearray, memoryview)):
        binary = True
    elif isinstance(data, str):
        binary = False
        if encoding is None:
            raise SavePointRefused('text atomic_write requires an encoding')
    else:
        raise TypeError('atomic_write data must be bytes, str, or a callable writer')
    mode = 'wb' if binary else 'w'
    text_kwargs = {} if binary else {'encoding': encoding, 'newline': newline}
    target = Path(path)
    stream = tempfile.NamedTemporaryFile(
        mode=mode, dir=target.parent, prefix=f'.{target.name[:64]}.', suffix='.tmp',
        delete=False, **text_kwargs)
    temporary = Path(stream.name)
    try:
        with stream:
            if callable(data):
                data(stream)
            else:
                stream.write(data)
            stream.flush()
            if fsync:
                try:
                    os.fsync(stream.fileno())
                except OSError:
                    if not best_effort_fsync:
                        raise
        replace = functools.partial(_durable_rename, replace=True) if durable else None
        replace_with_retry(temporary, target, attempts=attempts, delay=delay, replace=replace)
    except BaseException:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def ordinary_leaf(path, *, existing=False, check_links=True):
    """Stat ``path`` without following links; refuse symlinks, reparse points and hard-linked regular files."""
    try:
        info = Path(path).lstat()
    except FileNotFoundError:
        if existing:
            raise
        return None
    if stat.S_ISLNK(info.st_mode) or getattr(info, 'st_file_attributes', 0) & 0x400:
        raise SavePointRefused('linked path: '+str(path))
    if check_links and stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
        raise SavePointRefused('hard-linked file: '+str(path))
    return info


def ordinary_info(path, *, existing=False):
    """Absolute ``path`` and its lstat info after checking every ancestor for links or reparse points."""
    path = Path(path).absolute()
    target = None
    for item in (path, *path.parents):
        info = ordinary_leaf(item, existing=existing and item == path, check_links=item == path)
        if item == path:
            target = info
    return path, target


def ordinary_path(path, *, existing=False):
    """Absolute ``path`` after checking ``path`` and all ancestors are ordinary (not linked)."""
    return ordinary_info(path, existing=existing)[0]


def flush_file(file):
    """Flush Python buffers and sync ``file`` to storage (FlushFileBuffers on Windows, fsync elsewhere)."""
    file.flush()
    if os.name == 'nt':
        import msvcrt
        from atlas_shared.machine.windows_process import checked, kernel
        checked(kernel().FlushFileBuffers(msvcrt.get_osfhandle(file.fileno())))
    else:
        os.fsync(file.fileno())


def _durable_rename(source, target, *, replace):
    if os.name == 'nt':
        from atlas_shared.machine.windows_process import checked, kernel
        checked(kernel().MoveFileExW(str(source), str(target), (0x1 if replace else 0) | 0x8))
    else:
        (os.replace if replace else os.rename)(source, target)
        for parent in dict.fromkeys((target.parent, source.parent)):
            directory = os.open(parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)


def durable_replace(source, target):
    """Durably replace ``target`` from ordinary regular file ``source``."""
    source, target = ordinary_path(source, existing=True), ordinary_path(target)
    if not source.is_file():
        raise SavePointRefused('durable replacement requires an ordinary file')
    _durable_rename(source, target, replace=True)


def durable_move(source, target):
    """Durably move ordinary ``source`` to an absent ``target`` without replacing.

    On Windows, ``MoveFileExW`` enforces non-replacement atomically. On POSIX, the
    ``lexists`` check followed by ``os.rename`` relies on exclusive directory
    ownership by the caller rather than kernel ``RENAME_NOREPLACE``.
    """
    source, target = ordinary_path(source, existing=True), ordinary_path(target)
    if os.path.lexists(target):
        raise FileExistsError(target)
    _durable_rename(source, target, replace=False)
