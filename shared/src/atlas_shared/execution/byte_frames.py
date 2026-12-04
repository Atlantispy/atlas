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

SUFFIX = '.b2frame'
CHUNK = 16 << 20
LEVEL = 5


def scratch_bytes(threads=1):
    """Upper allowance for the codec's working memory in ``write``: a chunk in, a chunk out, a chunk of blocks a thread."""
    return 65536+(2+threads)*CHUNK


def write(path, raw, *, threads=1, level=LEVEL):
    """Write ``raw`` (bytes-like) to the new file ``path``; return its sizes, digest and codec label."""
    import blosc2
    target = Path(path)
    if target.exists():
        raise FileExistsError(target.name)    # early and cheap; the publication below is what decides
    digest = sha256()
    handle, name = tempfile.mkstemp(prefix='.'+target.name+'-', suffix='.tmp', dir=target.parent)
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
                            digest.update(chunk)
                            frame.append_data(chunk)
        finally:
            del frame
        publish(pending, target)
    finally:
        pending.unlink(missing_ok=True)
    return dict(raw_bytes=size, raw_sha256=digest.hexdigest(), stored_bytes=target.stat().st_size,
                codec='blosc2-zstd:%d:%s' % (level, blosc2.__version__))


def publish(pending, target):
    """Give the finished file ``pending`` the name ``target`` only if nothing holds it, atomically."""
    if os.name == 'nt':
        os.rename(pending, target)     # Windows refuses an existing destination
    else:
        os.link(pending, target)       # POSIX rename would replace it; an exclusive link does not
        os.unlink(pending)


def read(path):
    """The bytes ``write`` was given."""
    import blosc2
    frame = blosc2.open(str(path), mode='r')
    return b''.join(frame.decompress_chunk(index) for index in range(frame.nchunks))
