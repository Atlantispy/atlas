#!/usr/bin/env python3
"""Load both native libraries from the installed Atlas packages and use each one.

Run it with the interpreter (and PYTHONPATH) of an installation, after installing
and before a long run. A missing, changed or unloadable library fails here.
"""
import os
from types import SimpleNamespace

os.environ['ATLAS_MI_NATIVE'] = 'required'      # otherwise an absent kernel only means the slower route

import atlas_tectonics  # noqa: E402
from atlas_tectonics._private.codecs.compact_restart_patch import capture_backend  # noqa: E402
from atlas_tectonics._private.integration.geometry import mi_native_loader  # noqa: E402

RAW = b'atlas' * 1000


def main():
    kernel = mi_native_loader.runtime()         # loads the library and runs its known-answer check
    backend = capture_backend()
    label, payload = backend.encode(RAW, 'u1', SimpleNamespace(
        codec='zstd', shuffle='none', level=1, dictionary_sha256=None))
    if len(payload) >= len(RAW) or backend.decode(label, payload, 'u1', len(RAW)) != RAW:
        raise SystemExit('wp10_zstd.dll did not reproduce its input')
    print('package', atlas_tectonics.__file__)
    print('atlas_mi_kernel.dll', kernel['sha256'])
    print('wp10_zstd.dll', backend.library_sha256)


if __name__ == '__main__':
    main()
