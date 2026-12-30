"""Select the same host checks for dependency discovery and execution."""

from __future__ import annotations

import json
import re
import subprocess
from argparse import Namespace
from pathlib import Path


def command(args: Namespace, build_dir: str) -> list[str]:
    cmd = ["ctest", "--test-dir", build_dir, "--output-on-failure", "--no-tests=error"]
    if args.regex:
        cmd += ["-R", args.regex]
    if args.target:
        cmd += ["-L", "^target$"]
    else:
        cmd += ["-E", "^target_bsp_"]
    if args.node and args.node != "all":
        cmd += ["-L", f"^node:{args.node}$"]
    if args.suite:
        cmd += ["-L", f"^suite:{args.suite}$"]

    if args.filter:
        # Select matching executables first. Unity alone returns success
        # when no case runs and standalone executables ignore this filter.
        cmd += ["-L", "^case:.*" + re.escape(args.filter)]
    return cmd


def build_targets(query: list[str], root: Path) -> list[str] | None:
    """Return None for a full build and [] for a selection needing no compilation."""
    try:
        data = subprocess.check_output(query, cwd=root, stderr=subprocess.DEVNULL)
        tests = json.loads(data)["tests"]
        if not isinstance(tests, list):
            return None
        targets = set()
        for test in tests:
            labels = {label for prop in test["properties"] if prop["name"] == "LABELS"
                      for label in prop["value"] if label.startswith("build:")}
            if not labels or any(not re.fullmatch(r"build:[A-Za-z_][A-Za-z_0-9]*", label) for label in labels):
                return None
            targets.update(label.removeprefix("build:") for label in labels)
        return sorted(targets - {"none"})
    except (OSError, subprocess.CalledProcessError, ValueError, TypeError, KeyError, AttributeError):
        # An older CTest or missing metadata must never omit a dependency.
        # CTest still runs with the original filters and reports selection errors.
        return None
