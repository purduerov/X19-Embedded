"""Strict unittest result checks shared by local tooling, SIL and CI."""

from __future__ import annotations

import glob
import os
import sys
from contextlib import ExitStack, redirect_stderr, redirect_stdout

# CTest owns test_suite_manifest and test_registry_consistency. The DBC
# fidelity script runs separately and requires cantools.
TOOL_MODULES = (
    "test_agent_harness", "test_can_flash", "test_can_sniffer", "test_can_timing",
    "test_e2e_runner", "test_firmware_image", "test_readiness_report", "test_rov_build",
    "test_rov_context", "test_rov_lint", "test_rov_params", "test_rov_sil", "test_rov_size",
)


def run_tools(contains: str, compact: bool, dry_run: bool) -> bool:
    names = [f"tests.{module}" for module in TOOL_MODULES]
    if dry_run:
        print(f"Python tooling, test ID contains {contains!r}")
        print(" ".join(names))
        return True
    return run_checked(lambda loader: loader.loadTestsFromNames(names), "tools", contains, compact,
                       required=TOOL_MODULES)


def run_checked(load_suite, group: str, contains: str, compact: bool, *, required, minimum: int = 1) -> bool:
    import unittest
    from unittest.mock import patch

    loader = unittest.TestLoader()
    missing = set(required)
    if contains:
        loader.testNamePatterns = ["*" + glob.escape(contains) + "*"]
        missing.clear()
        minimum = 1

    class ModuleResult(unittest.TextTestResult):
        def startTest(self, test):
            missing.discard(type(test).__module__.rsplit(".", 1)[-1])
            super().startTest(test)

    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, ROV_TEST_FILTER="", ROV_COMPACT=""))
        if compact:
            sink = stack.enter_context(open(os.devnull, "w"))
            stack.enter_context(redirect_stdout(sink))
            stack.enter_context(redirect_stderr(sink))
        suite = load_suite(loader)
        # Successful tests exercise fake programmers and buses. Printing their
        # logs after OK can look like a real device operation. Keep diagnostics
        # for failures. Compact mode already discards output without storing it.
        result = unittest.TextTestRunner(
            verbosity=0 if compact else 2, buffer=not compact, resultclass=ModuleResult
        ).run(suite)

    ran = result.testsRun
    kind = "tooling" if group == "tools" else "python SIL"
    if result.wasSuccessful() and not (result.skipped or result.expectedFailures or missing) and ran >= minimum:
        print(f"{kind} checks: ok={ran} skipped=0")
        return True

    label = "Tooling" if group == "tools" else f"Python SIL {group}"
    print(f"{label} ran {ran} tests, {len(result.skipped)} skipped, "
          f"{len(result.failures)} failures, {len(result.errors)} errors.", file=sys.stderr)
    if missing:
        print("No tests ran from: " + ", ".join(sorted(missing)), file=sys.stderr)
    if group == "companion" and result.errors:
        print("The companion suite needs X19-Core, X19-Surface, pyzmq and protobuf. "
              "See docs/sil_simulation_guide.md section 7.6.", file=sys.stderr)
    if result.expectedFailures:
        print(f"Expected failures cannot be counted as passing checks ({len(result.expectedFailures)}).", file=sys.stderr)
    if not ran and not result.errors and not result.skipped:
        family = "tooling" if group == "tools" else "Python SIL"
        print(f"No {family} tests matched {contains!r} in {group}.", file=sys.stderr)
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
