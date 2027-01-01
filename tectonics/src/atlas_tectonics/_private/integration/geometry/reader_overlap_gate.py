"""Store-free Plan 11 reader gate protocol (WORKING NON-CANON).

The launcher publishes the gate after producer preflight. The reader waits
under its guard and carries the gate into its receipt without opening a store.
"""

from __future__ import annotations

import hashlib
import errno
import json
import os
import time
from collections.abc import Callable
from typing import Any

from atlas_shared.errors import AtlasError
from atlas_shared.machine import windows_process as _windows
SCHEMA = "atlas.reader-admission-gate.v1"
MAX_GATE_BYTES = 65536
SHARING_ATTEMPTS = 8
SHARING_DELAY_SECONDS = 0.05
WAIT_POLL_SECONDS = 0.1
_SHARING_ERRORS = frozenset({5, 32, 33})


class GateRefused(ValueError, AtlasError):
    """Malformed, incomplete or mismatched protocol evidence; no fallback claim."""


class WaitFailure(GateRefused):
    """An explicit eligible non-data wait failure; fallback remains a root decision."""

    def __init__(self, reason: str, detail: str = "") -> None:
        self.reason = reason
        super().__init__(reason + (": " + detail if detail else ""))


def _copy_gate(gate: dict[str, Any]) -> dict[str, Any]:
    return {**gate, "waiter": dict(gate["waiter"]), "launcher": dict(gate["launcher"])}


def canonical_gate_bytes(gate: Any) -> bytes:
    """The complete publication bytes, also used by receipt binding hashes."""
    return (json.dumps(_copy_gate(gate), sort_keys=True, separators=(",", ":"),
                       allow_nan=False) + "\n").encode("utf-8")


def gate_sha256(gate: Any) -> str:
    return hashlib.sha256(canonical_gate_bytes(gate)).hexdigest()


def validate_receipt_binding(binding: Any) -> dict[str, Any]:
    """Copy the recorded gate and its publication hash for finalisation."""
    return {"gate": _copy_gate(binding["gate"]), "gate_sha256": binding["gate_sha256"]}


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


def atomic_publish(path: os.PathLike[str] | str, gate: Any) -> None:
    """Publish sibling gate.partial via exclusive atomic Windows os.rename.

    Existing GATE or partial evidence is never overwritten or removed. Every
    failure leaves any partial file intact. POSIX rename replacement semantics
    are deliberately unsupported rather than emulated with an unsafe precheck.
    """
    data = canonical_gate_bytes(gate)
    destination = os.fspath(path)
    partial = os.path.join(os.path.dirname(destination), "gate.partial")
    try:
        with _retry_sharing(lambda: open(partial, "xb"), "partial gate creation") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError as exc:
        raise GateRefused("partial gate creation/write failed; evidence retained") from exc

    def publish() -> None:
        os.rename(partial, destination)

    try:
        _retry_sharing(publish, "gate publication")
    except OSError as exc:
        raise GateRefused("gate publication failed; partial retained") from exc


def _nonfinite(value: str) -> Any:
    raise GateRefused(f"non-finite JSON value: {value}")


def read_gate(path: os.PathLike[str] | str) -> dict[str, Any]:
    """Read a bounded JSON gate, rejecting malformed JSON and non-finite literals.

    FileNotFoundError remains distinct so wait_gate can wait for publication.
    Windows sharing failures retry the entire read, never a partially read tail.
    """
    filename = os.fspath(path)

    def read_complete() -> bytes:
        with open(filename, "rb") as stream:
            return stream.read(MAX_GATE_BYTES + 1)

    try:
        data = _retry_sharing(read_complete, "gate read")
    except FileNotFoundError:
        raise
    except OSError as exc:
        raise GateRefused("gate read failed") from exc
    try:
        gate = json.loads(data.decode("utf-8"), parse_constant=_nonfinite)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise GateRefused("malformed complete gate JSON") from exc
    return _copy_gate(gate)


def process_identity(pid: int) -> dict[str, int]:
    """Return exact native {pid, created_ticks} for a currently running process."""
    return _windows.process_identity(pid, GateRefused)


def process_alive(identity: Any) -> bool:
    """Confirm exact PID/FILETIME and running state; access failure is a refusal."""
    return _windows.process_alive(dict(identity), GateRefused)


def wait_gate(
    path: os.PathLike[str] | str,
    *,
    launcher: Any,
    timeout_seconds: float,
    check: Callable[[], Any],
    alive: Callable[[dict[str, Any]], bool] | None = None,
    clock: Callable[[], float] | None = None,
    sleep: Callable[[float], Any] | None = None,
) -> dict[str, Any]:
    """Wait without touching a store, checking guards before even an early gate.

    The check callback propagates exceptions and its return value is ignored.
    alive(identity) must confirm exact PID/created_ticks, and must return a bool.
    Only launcher loss and expiry become WaitFailure with an eligible reason.
    The caller owns the positive finite timeout's recorded producer-time basis.
    """
    launcher_identity = dict(launcher)
    if not callable(check):
        raise GateRefused("guard callback is required")
    alive = process_alive if alive is None else alive
    clock = time.monotonic if clock is None else clock
    sleep = time.sleep if sleep is None else sleep

    started = clock()

    def checkpoint() -> float:
        check()
        living = alive(dict(launcher_identity))
        if not living:
            raise WaitFailure("launcher_lost", "exact PID/created_ticks is no longer alive")
        now = clock()
        remaining = timeout_seconds - (now - started)
        if remaining <= 0:
            raise WaitFailure("wait_expired", "bounded gate wait ended")
        return remaining

    while True:
        remaining = checkpoint()
        try:
            gate = read_gate(path)
        except FileNotFoundError:
            sleep(min(WAIT_POLL_SECONDS, remaining))
            continue
        checkpoint()
        return gate
