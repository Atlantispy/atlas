"""Shared CLI, binding, validation and receipt helpers for tectonics/tools/check/ scripts.

SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations

import argparse
from contextvars import ContextVar
import hashlib
import json
import math
from pathlib import Path
import time


_PREHASHED: ContextVar[dict[Path, str] | None] = ContextVar("_PREHASHED", default=None)


def sha256_file(root: Path, name: str) -> str:
    path = root / name
    cached = _PREHASHED.get()
    if cached is not None and (digest := cached.get(path)) is not None:
        return digest
    return hashlib.sha256(path.read_bytes()).hexdigest()


def digest_map(root: Path, names, *, prefix: str = "") -> dict[str, str]:
    return {prefix + name: sha256_file(root, name) for name in names}


def load_bound_case(report: dict, bind, case_path: Path):
    """Read case_path once, bind source digests reusing its SHA-256, and decode JSON."""
    raw = case_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    token = _PREHASHED.set({case_path: digest})
    try:
        report["source_sha256"] = bind()
    finally:
        _PREHASHED.reset(token)
    return json.loads(raw.decode("utf-8"))


def require(condition, message: str) -> None:
    if not condition:
        raise ValueError(message)


def positive(value, name: str) -> float:
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive and finite")
    return value


def check_deadline(deadline: float | None) -> None:
    if deadline is not None and time.perf_counter() > deadline:
        raise RuntimeError("cooperative time budget exhausted; nothing further run")


def finish(checks: dict, **data) -> dict:
    checks = {name: bool(value) for name, value in checks.items()}
    return dict(passed=all(checks.values()), checks=checks, **data)


def run_control_cli(
    description: str | None,
    schema: str,
    runtime: dict,
    bind,
    case_path: Path,
    run,
    *,
    pass_status: str = "PASS_BOUNDED_CONTROLS_ONLY",
    initial_status: str = "INCOMPLETE",
    header: dict | None = None,
    policy: dict | None = None,
    policy_error: str = "case policy differs from executable",
    pass_start: bool = False,
    include_error: bool = False,
    redact_root: Path | None = None,
    max_seconds: float | None = None,
) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    with args.output.open("x", encoding="utf-8", newline="\n") as output:
        start = time.perf_counter()
        report = dict(schema=schema, status=initial_status, **(header or {}), runtime=runtime)
        try:
            spec = load_bound_case(report, bind, case_path)
            if policy is not None and spec["policy"] != policy:
                raise ValueError(policy_error)
            report.update(run(spec, start) if pass_start else run(spec))
            within_time = max_seconds is None or time.perf_counter() - start <= max_seconds
            if report["passed"] and within_time:
                report["status"] = pass_status
            elif initial_status == "INCOMPLETE":
                report["status"] = "FAIL"
        except Exception as exc:
            report["status"] = "FAIL"
            report["error_type"] = type(exc).__name__
            if include_error:
                msg = str(exc)
                if redact_root is not None:
                    msg = msg.replace(str(redact_root), "TECTONICS_ROOT")
                report["error"] = msg
        report["elapsed_seconds"] = time.perf_counter() - start
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")
    print(json.dumps({k: report[k] for k in ("status", "elapsed_seconds")}))
    return 0 if report["status"] == pass_status else 1
