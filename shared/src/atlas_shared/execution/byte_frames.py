"""Exact bytes to and from one compressed file: a Blosc2 frame of zstd chunks.

For any module that keeps a large byte string it already holds (a capture, a replay operand, a
diagnostic) without a second copy in memory or an uncompressed file on disk. The bytes are streamed
a chunk at a time into a temporary file only this call owns; the finished file is then published
under its name only if nothing holds that name, atomically, so of two writers one publishes and the
other is refused with neither file harmed. Blosc2 is imported when a frame is written or read, not
with this module.

The caller owns resource accounting: reserve ``scratch_bytes(threads)`` around ``write``.
"""
from hashlib import sha256
import os
from pathlib import Path
import tempfile

from atlas_shared.execution.save_points import flush_file

SUFFIX = '.b2frame'
CHUNK = 16 << 20
LEVEL = 5


def scratch_bytes(threads=1):
    """Upper allowance for the codec's working memory in ``write``: a chunk in, a chunk out, a chunk of blocks a thread."""
    return 65536+(2+threads)*CHUNK


def write(path, raw, *, threads=1, level=LEVEL, digest=True):
    """Write ``raw`` (bytes-like) to the new file ``path``; return its sizes, digest and codec label.
    ``digest=False`` for a caller that keeps no digest of the bytes: they are then not hashed, and none is returned."""
    import blosc2
    target = Path(path)
    if target.exists():
        raise FileExistsError(target.name)    # early and cheap; the publication below is what decides
    digest = sha256() if digest else None
    handle, name = tempfile.mkstemp(prefix='.', suffix='.tmp', dir=target.parent)     # short: a long path may just fit
    os.close(handle)
    pending = Path(name)
    try:
        frame = blosc2.SChunk(chunksize=CHUNK, urlpath=str(pending), mode='w', contiguous=True,
            cparams=dict(codec=blosc2.Codec.ZSTD, clevel=level, typesize=1, nthreads=threads,
                         filters=[blosc2.Filter.NOFILTER]))
        try:
            with memoryview(raw) as view:
                size = view.nbytes
                with view.cast('B') as octets:
                    for at in range(0, size, CHUNK):
                        with octets[at:at+CHUNK] as chunk:
                            if digest is not None:
                                digest.update(chunk)
                            frame.append_data(chunk)
        finally:
            del frame
        with pending.open('r+b') as stream:
            flush_file(stream)
        publish(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return dict(raw_bytes=size, raw_sha256=None if digest is None else digest.hexdigest(), stored_bytes=target.stat().st_size,
                codec='blosc2-zstd:%d:%s' % (level, blosc2.__version__))


def publish(pending, target):
    """Give the finished file ``pending`` the name ``target`` only if nothing holds it, atomically."""
    if os.name == 'nt':
        os.rename(pending, target)     # Windows refuses an existing destination
    else:
        os.link(pending, target)       # POSIX rename would replace it; an exclusive link does not
        os.unlink(pending)


def read(path, *, expect=None, limit=None, admit=None):
    """The bytes ``write`` was given.

    ``expect`` (the exact size) or ``limit`` (the most) is checked against the frame's header BEFORE anything is
    expanded. From there the frame's own stated size is the bound: each chunk's header states its expanded size,
    and that is held to what is left of the stated size before the chunk is expanded, so a frame that understates
    itself cannot make this read allocate past what it stated. Reserve for the read from the size given here, not
    from the file; where the size is only known from the frame, ``admit(size)`` is called with the stated size
    once it has passed the bound and before anything is expanded, and that size is all the read may then expand.
    """
    import blosc2
    frame = blosc2.open(str(path), mode='r')
    bound = expect if expect is not None else limit
    if frame.nbytes < 0 or (admit is not None and bound is None):
        raise ValueError('frame states %d bytes; a size is admitted only under a bound' % frame.nbytes)
    if bound is not None:
        if (frame.nbytes != expect if expect is not None else frame.nbytes > limit):
            raise ValueError('frame holds %d bytes; %s %d' % (frame.nbytes, 'expected' if expect is not None else 'limit', bound))
        bound = frame.nbytes               # what was admitted; a limit is not room beyond it
        if frame.chunksize > CHUNK or not 0 <= frame.nchunks <= -(-bound//CHUNK):
            raise ValueError('frame chunks exceed its stated size')
    if admit is not None:
        admit(frame.nbytes)
    parts, left = [], bound
    for index in range(frame.nchunks):
        if bound is None:
            parts.append(frame.decompress_chunk(index))
            continue
        # A Blosc chunk header: bytes 4 to 8 are the expanded size, which is what decompression allocates. The
        # chunk is read from the file once and expanded from those same bytes.
        chunk = frame.get_chunk(index)
        size = int.from_bytes(chunk[4:8], 'little', signed=True)
        if not 0 <= size <= min(CHUNK, left):
            raise ValueError('chunk %d expands to %d bytes; %d remain of the stated size' % (index, size, left))
        left -= size
        parts.append(blosc2.decompress2(chunk))
        del chunk                 # not held beside the parts and their join
    raw = b''.join(parts)
    if bound is not None and len(raw) != bound:
        raise ValueError('frame expanded to %d bytes, not what its header states' % len(raw))
    return raw
