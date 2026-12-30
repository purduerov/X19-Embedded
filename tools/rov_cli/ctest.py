"""Select the same host checks for dependency discovery and execution."""

from __future__ import annotations

import json
import re
import subprocess
import sys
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


def _selection(query: list[str], root: Path) -> list[tuple[str, list[str]]] | None:
    """Resolve names and labels even on a fresh tree with no executables."""
    try:
        data = subprocess.check_output(query, cwd=root, stderr=subprocess.DEVNULL)
        tests = json.loads(data)["tests"]
        if not isinstance(tests, list):
            return None
        result = []
        for test in tests:
            name = test["name"]
            labels = []
            for prop in test["properties"]:
                if prop["name"] == "LABELS":
                    if not isinstance(prop["value"], list):
                        return None
                    labels.extend(prop["value"])
            if not isinstance(name, str) or not name or not all(isinstance(label, str) for label in labels):
                return None
            result.append((name, labels))
        return result
    except (OSError, subprocess.CalledProcessError, ValueError, TypeError, KeyError):
        return None


def _case_hint() -> None:
    print("No Unity cases matched. Use -R to match a CTest name, or --list without -k to see available cases.",
          file=sys.stderr)


def show_tests(query: list[str], root: Path, contains: str) -> bool:
    selection = _selection(query, root)
    if selection is None:
        print("Could not read the CTest registry. Check the -R expression, preset and CTest installation.",
              file=sys.stderr)
        return False
    if not selection:
        if contains:
            _case_hint()
        else:
            print("No CTest entries matched the selection.", file=sys.stderr)
        return False
    for name, labels in selection:
        # CTest returns all case labels for a selected executable. The Unity
        # harness applies the literal filter once more at case level.
        visible = [label for label in labels if not label.startswith("build:")
                   and (not label.startswith("case:") or contains in label.removeprefix("case:"))]
        print(name, *visible)
    noun = "entry" if len(selection) == 1 else "entries"
    print(f"Selected {len(selection)} CTest {noun}. No tests were run.")
    return True


def build_targets(query: list[str], root: Path, contains: str = "") -> list[str] | None:
    """Return None for a full build and [] for a selection needing no compilation."""
    selection = _selection(query, root)
    if selection is None:
        return None
    if contains and not selection:
        _case_hint()
    targets = set()
    for _, labels in selection:
        # An older CTest or missing metadata must never omit a dependency.
        # CTest still runs with the original filters and reports selection errors.
        build = [label for label in labels if label.startswith("build:")]
        if not build or any(not re.fullmatch(r"build:[A-Za-z_][A-Za-z_0-9]*", label) for label in build):
            return None
        targets.update(label.removeprefix("build:") for label in build)
    return sorted(targets - {"none"})
