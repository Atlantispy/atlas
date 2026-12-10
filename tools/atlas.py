"""Atlas: one command for the common tasks (#104).

    python -B tools/atlas.py run|check|report <target> [the target's own arguments]
    python -B tools/atlas.py develop [develop.py arguments]

Each target is the existing tool, called unchanged with the same interpreter
flags; its exit code is returned. ``prepare-run`` and ``profile`` remain as
aliases of ``run prepare`` and ``report profile``. See docs/DEVELOPMENT_TOOLS.md.
"""

import argparse
from pathlib import Path
import subprocess
import sys

TOOLS = Path(__file__).resolve().parent
ROOT = TOOLS.parent
sys.path.insert(0, str(TOOLS))

# group -> target -> (script relative to the repository, interpreter flags).
SCRIPTS = {
    "run": {
        "chain": ("tools/runs/iv1_chain.py", ("-B",)),
        "queue": ("tools/runs/runq.py", ("-I", "-B")),
        "runtime": ("tectonics/src/atlas_runtime.py", ("-B",)),
    },
    "check": {
        "verify": ("tectonics/verify.py", ("-I", "-B")),
        "tests": ("tools/run_tests_parallel.py", ("-B",)),
        "before-commit": ("tools/check_before_commit.py", ("-B",)),
        "public-paths": ("tools/check_public_paths.py", ("-B",)),
        "ruff": ("tools/check_introduced_ruff.py", ("-I", "-B")),
    },
    "report": {
        "read": ("tectonics/tools/report/read_tectonics.py", ("-B",)),
        "view": ("tectonics/tools/report/view_tectonics.py", ("-B",)),
    },
}
# Tools run in this process, given the target's own arguments.
IN_PROCESS = {
    ("run", "prepare"): lambda argv: _prepare(argv),
    ("check", "environment"): lambda argv: __import__("check_tectonics_environment").main(argv),
    ("check", "candidate"): lambda argv: __import__("verify_candidate").main(argv),
    ("report", "profile"): lambda argv: _profile(argv),
}
ALIASES = {"prepare-run": ("run", "prepare"), "profile": ("report", "profile")}


def _prepare(argv):
    parser = argparse.ArgumentParser(prog="atlas.py run prepare", allow_abbrev=False,
                                     description="Prepare a saved IV chain configuration without launching")
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--config-sha256", required=True)
    parser.add_argument("--save-root", type=Path, default=ROOT / "Save")
    parser.add_argument("--run-id", help="name a new run or select the existing run for a continuation")
    options = parser.parse_args(argv)
    import json
    sys.path.insert(0, str(ROOT / "shared" / "src"))
    from runs.iv1_chain import ChainStop
    from runs.save_layout import prepare as prepare_run
    try:
        issued = prepare_run(options.config, options.config_sha256, options.save_root, options.run_id)
    except (ChainStop, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(issued, indent=2))
    return 0


def _profile(argv):
    parser = argparse.ArgumentParser(prog="atlas.py report profile", allow_abbrev=False,
                                     description="Read a finished whole-tree profile (--run-profile tree)")
    parser.add_argument("view", choices=("active", "check-share", "callers", "rows"))
    parser.add_argument("raw", type=Path)
    parser.add_argument("arguments", nargs="*", help="the view's own arguments")
    options = parser.parse_args(argv)
    sys.path.insert(0, str(ROOT / "shared" / "src"))
    from atlas_shared.execution import profiling
    words = [int(word) if word.isdigit() else word for word in options.arguments]
    if options.view == "rows":      # rows <source root> <output> <code=notes file>...
        words = [*words[:2], words[2:]]
    profiling.report(options.view, options.raw, *words)     # each view prints its own report
    return 0


def _usage():
    lines = [__doc__.strip(), "", "targets:"]
    for group in ("run", "check", "report"):
        names = sorted({*SCRIPTS[group], *(target for g, target in IN_PROCESS if g == group)})
        lines.append(f"  {group:7s} {', '.join(names)}")
    lines.append("  develop (tools/develop.py)")
    return "\n".join(lines)


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help"):
        print(_usage())
        return 0 if argv else 2
    if argv[0] in ALIASES:
        argv = [*ALIASES[argv[0]], *argv[1:]]
    if argv[0] in SCRIPTS and argv[1:2] in ([], ["-h"], ["--help"]):   # group help; after a target it is the target's
        print(_usage())
        return 0 if argv[1:] else 2
    if argv[0] == "develop":
        script, flags, rest = "tools/develop.py", ("-I", "-B"), argv[1:]
    else:
        group, target, rest = argv[0], (argv[1:2] or [None])[0], argv[2:]
        if (group, target) in IN_PROCESS:
            return IN_PROCESS[group, target](rest)
        if target not in SCRIPTS.get(group, {}):
            print(f"atlas.py: unknown command {' '.join(argv[:2])}\n\n{_usage()}", file=sys.stderr)
            return 2
        script, flags = SCRIPTS[group][target]
    # Everything after the target is the target's own, including --help.
    return subprocess.run([sys.executable, *flags, str(ROOT / script), *rest], check=False).returncode


if __name__ == "__main__":
    raise SystemExit(main())
