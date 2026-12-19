"""Shared staging for the visual report scripts: claim a new output directory, render into a sibling
temporary directory, publish it by rename, and report failure as one JSON line. Standard library only.

Each script puts the repository root on sys.path itself before importing this module.
SPDX-License-Identifier: AGPL-3.0-only
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile


def write_manifest(destination, record):
    (destination/'visual_manifest.json').write_text(json.dumps(record, indent=2, allow_nan=False)+'\n', encoding='utf-8')


def publish(argv, render, summary, *, description, prefix, linked, existing, appeared, output_help=None):
    """Render into a new --output directory and print summary(record); nothing is left behind on failure.

    The .preparing claim excludes a second run of these scripts, not an arbitrary writer of the destination.
    """
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument('--output', type=Path, required=True, help=output_help)
    destination = parser.parse_args(argv).output.absolute()
    if any(p.is_symlink() for p in (destination, *destination.parents)):
        raise ValueError(linked)
    if destination.exists():
        raise FileExistsError(existing)
    destination.parent.mkdir(parents=True, exist_ok=True)
    claim = destination.with_name(destination.name+'.preparing')
    os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    stage = None
    try:
        stage = Path(tempfile.mkdtemp(prefix=prefix, dir=destination.parent))
        record = render(stage)
        if destination.exists():
            raise FileExistsError(appeared)
        stage.rename(destination)
        print(json.dumps(summary(record)))
    finally:
        if stage is not None and stage.exists():
            shutil.rmtree(stage)
        claim.unlink(missing_ok=True)
    return 0


def run_cli(main, blocked_status):
    try:
        raise SystemExit(main())
    except (ImportError, OSError, ValueError) as exc:
        print(json.dumps({'status': blocked_status, 'error': str(exc)}), file=sys.stderr)
        raise SystemExit(2)
