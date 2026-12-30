"""Run private Python SIL tests against one specific native build."""

from __future__ import annotations

import glob
import os
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from pathlib import Path

PATTERNS = {
    "all": "test_*.py",
    "bridge": "test_companion_link.py",
    "companion": "test_full_system_sil.py",  # Optional multi-repository workspace.
    "dashboard": "test_dashboard_*.py",
    "gateway": "test_gateway.py",
    "protocol": "test_protocol_roundtrip.py",
    "stimulus": "test_stimulus_*.py",
    "soak": "test_soak.py",
    "hil": "test_hil_safety.py",  # Mock bus and clock only.
}

# Preserve the CI guard against an incomplete discovery or a missing module.
MIN_FULL_SUITE = 250


def selected_server(root: Path, build_dir: str) -> Path | None:
    """Do not fall back to another preset or an old environment override."""
    executable = root / build_dir / "tests" / ("sil_bridge_server.exe" if os.name == "nt" else "sil_bridge_server")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        print(f"Missing or non-executable SIL server at {executable}", file=sys.stderr)
        return None
    return executable


def run(root: Path, build_dir: str, group: str, contains: str, compact: bool) -> bool:
    import unittest
    from unittest.mock import patch

    executable = selected_server(root, build_dir)
    if executable is None:
        return False

    loader = unittest.TestLoader()
    if contains:
        loader.testNamePatterns = ["*" + glob.escape(contains) + "*"]
    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, X19_SIL_SERVER=str(executable), ROV_TEST_FILTER=""))
        if compact:
            sink = stack.enter_context(open(os.devnull, "w"))
            stack.enter_context(redirect_stdout(sink))
            stack.enter_context(redirect_stderr(sink))
        if group == "companion":
            # This directory is intentionally outside single-repo discovery.
            start = top = root / "tests/sil_companion_bridge"
        else:
            start = root / "tests/sil_stimulus"
            top = root
        suite = loader.discover(str(start), pattern=PATTERNS[group], top_level_dir=str(top))
        result = unittest.TextTestRunner(verbosity=2).run(suite)

    ran = result.testsRun
    minimum = MIN_FULL_SUITE if group == "all" and not contains else 1
    if result.wasSuccessful() and not (result.skipped or result.expectedFailures) and ran >= minimum:
        print(f"python SIL checks: ok={ran} skipped=0")
        return True

    print(f"Python SIL {group} ran {ran} tests, {len(result.skipped)} skipped, "
          f"{len(result.failures)} failures, {len(result.errors)} errors.", file=sys.stderr)
    if group == "companion" and result.errors:
        print("The companion suite needs X19-Core, X19-Surface, pyzmq and protobuf. "
              "See docs/sil_simulation_guide.md section 7.6.", file=sys.stderr)
    if result.expectedFailures:
        print(f"Expected failures cannot be counted as passing checks ({len(result.expectedFailures)}).", file=sys.stderr)
    if not ran and not result.errors and not result.skipped:
        print(f"No Python SIL tests matched {contains!r} in {group}.", file=sys.stderr)
    elif minimum > 1 and ran < minimum:
        print(f"Expected at least {minimum} tests in the full suite.", file=sys.stderr)
    if compact:
        problems = [*result.errors, *result.failures, *result.skipped, *result.expectedFailures]
        problems.extend((case, "Unexpected success") for case in result.unexpectedSuccesses)
        for case, detail in problems[:5]:
            detail = detail.strip()
            if len(detail) > 900:
                detail = detail[:300] + "\n...\n" + detail[-590:]
            print(f"{case.id()}\n{detail}", file=sys.stderr)
        if len(problems) > 5:
            print(f"{len(problems) - 5} more results omitted. Rerun without --compact.", file=sys.stderr)
    return False
