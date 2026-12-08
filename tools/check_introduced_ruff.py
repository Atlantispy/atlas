"""Report additional Ruff diagnostics in changed Python files between two Git trees."""

import json
import os
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path


def git(*args):
    return subprocess.check_output(["git", *args])


def findings(tree, paths, root):
    result = {}
    if not paths:
        return result
    root.mkdir()
    for name in paths:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(git("show", f"{tree}:{name}"))
    # This directory contains only selected Git blobs. Include tracked files under
    # build/, dist/ and hidden folders without a Windows command-line length limit.
    run = subprocess.run(
        ["ruff", "check", "--no-cache", "--no-respect-gitignore", "--exclude", "",
         "--config", str(Path(__file__).resolve().parents[1] / "ruff.toml"),
         "--output-format", "json", "."],
        cwd=root, stdout=subprocess.PIPE,
    )
    if run.returncode not in (0, 1):
        raise SystemExit(run.returncode)
    for row in json.loads(run.stdout):
        name = Path(row["filename"]).relative_to(root).as_posix()
        result.setdefault(name, []).append(row)
    return result


def main(base):
    if not base or set(base) == {"0"}:
        parent = git("rev-list", "--parents", "-n", "1", "HEAD").split()[1:2]
        base = parent[0].decode() if parent else subprocess.check_output(
            ["git", "hash-object", "-w", "-t", "tree", "--stdin"], input=b"").decode().strip()
    elif subprocess.run(["git", "cat-file", "-e", f"{base}^{{commit}}"],
                        stderr=subprocess.DEVNULL).returncode:
        fetched = subprocess.run(["git", "fetch", "--no-tags", "--depth=1", "origin", base])
        if fetched.returncode:
            raise SystemExit(f"Cannot compare changed Python files: event base {base} is unavailable.")
    fields = iter(git("diff", "--name-status", "-z", "--find-renames", "--diff-filter=AMRT",
                      base, "HEAD", "--").split(b"\0")[:-1])
    pairs = []
    for status in fields:
        old = os.fsdecode(next(fields))
        new = os.fsdecode(next(fields)) if status.startswith(b"R") else old
        if new.endswith(".py"):
            pairs.append((old if status != b"A" and old.endswith(".py") else None, new))
    failures = 0
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        after = findings("HEAD", [new for _, new in pairs], root / "after")
        before = findings(base, [old for old, new in pairs if old and new in after], root / "before")
        for old, new in pairs:
            counts = Counter((row["code"], row["message"]) for row in before.get(old, []))
            for row in after.get(new, []):
                key = row["code"], row["message"]
                if counts[key]:
                    counts[key] -= 1
                else:
                    print(f"{new}:{row['location']['row']}: {key[0]} {key[1]}")
                    failures += 1
    return int(bool(failures))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else ""))
