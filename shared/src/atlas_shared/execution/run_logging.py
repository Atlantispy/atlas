"""Optional diagnostic log owned by the chain parent."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys


_active_log = None


class RunLog:
    def __init__(self, stream):
        self._stream = stream
        self._pid = os.getpid()

    def __bool__(self):
        return self._stream is not None

    def event(self, level, event, *, utc, step=None, detail=None):
        stream = self._stream
        if stream is None:
            return
        row = {"utc": utc, "level": level, "event": event}
        if step is not None:
            row["step"] = step
        if detail is not None:
            row["detail"] = detail
        try:
            line = json.dumps(row, ensure_ascii=True, allow_nan=False, separators=(",", ":")) + "\n"
            stream.write(line)
            stream.flush()
        except (OSError, TypeError, ValueError):
            self.close()

    def close(self):
        global _active_log
        if _active_log is self:
            _active_log = None
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


def open_run_log(journal_directory):
    global _active_log
    try:
        stream = (Path(journal_directory) / "run.log").open("x", encoding="utf-8", newline="\n")
    except OSError:
        stream = None
    log = RunLog(stream)
    if log:
        _active_log = log
    return log


def emit(level, message):
    """Write a timestamped diagnostic to this process's run log or captured stderr."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
    log = _active_log
    if log and log._pid == os.getpid():
        log.event(str(level), "log", utc=stamp, detail={"message": str(message)})
        return
    stream = sys.stderr
    if stream is not None:
        try:
            stream.write(f"[{stamp}] {level} {message}\n")
            stream.flush()
        except (OSError, ValueError):
            pass
