"""Sharing retries and errors for restart records."""

from __future__ import annotations

import errno
import os
import time
from collections.abc import Callable
from typing import Any

from atlas_shared.errors import AtlasError

SHARING_ATTEMPTS = 8
SHARING_DELAY_SECONDS = 0.05
_SHARING_ERRORS = frozenset({5, 32, 33})


class GateRefused(ValueError, AtlasError):
    """Restart record refused."""


def _retry_sharing(operation: Callable[[], Any], label: str) -> Any:
    for attempt in range(SHARING_ATTEMPTS):
        try:
            return operation()
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            # Windows CRT open may discard GetLastError and expose a genuine
            # sharing violation as EACCES only. It is indistinguishable here
            # from a permanent ACL denial, so both receive the same bounded
            # retry; exhaustion retains the original error and refuses.
            crt_permission = (os.name == "nt" and winerror is None and
                              isinstance(exc, PermissionError) and exc.errno == errno.EACCES)
            if winerror not in _SHARING_ERRORS and not crt_permission:
                raise
            if attempt + 1 == SHARING_ATTEMPTS:
                raise GateRefused(f"{label}: sharing retry limit reached: {exc!r}") from exc
            time.sleep(SHARING_DELAY_SECONDS * min(attempt + 1, 4))
    raise AssertionError("unreachable")


def _nonfinite(value: str) -> Any:
    raise GateRefused(f"non-finite JSON value: {value}")
