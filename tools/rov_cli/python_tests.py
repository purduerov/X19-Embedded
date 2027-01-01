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
    "test_e2e_runner", "test_firmware_image", "test_gen_repo_map", "test_readiness_report", "test_rov_build",
    "test_rov_context", "test_rov_lint", "test_rov_monitor", "test_rov_params", "test_rov_sil", "test_rov_size",
)


def run_tools(contains: str, compact: bool, dry_run: bool, *, list_tests: bool = False) -> bool:
    names = [f"tests.{module}" for module in TOOL_MODULES]
    if dry_run:
        print(f"Python tooling, test ID contains {contains!r}")
        print(" ".join(names))
        return True
    return run_checked(lambda loader: loader.loadTestsFromNames(names), "tools", contains, compact,
                       required=TOOL_MODULES, list_tests=list_tests)


def _cases(suite):
    import unittest

    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from _cases(test)
        else:
            yield test


def _short_detail(detail: str) -> str:
    detail = detail.strip()
    return detail if len(detail) <= 900 else detail[:300] + "\n...\n" + detail[-590:]


def _discover_ids(loader, load_suite, record_module):
    import unittest

    suite = load_suite(loader)
    errors = list(loader.errors)
    names = []
    for case in _cases(suite):
        # unittest inserts synthetic cases for failed or skipped imports.
        # A module-level SkipTest bypasses both -k and loader.errors.
        if type(case).__module__ == unittest.loader.__name__:
            name = case.id().rsplit(".", 1)[-1]
            method = getattr(case, name, None)
            reason = getattr(method, "__unittest_skip_why__", None)
            if reason or not loader.errors:
                errors.append(f"Cannot discover {name}: {reason or 'module unavailable'}")
            continue
        record_module(case)
        names.append(case.id())
    return names, errors


def run_checked(load_suite, group: str, contains: str, compact: bool, *, required,
                minimum: int = 1, list_tests: bool = False) -> bool:
    import unittest
    from unittest.mock import patch

    loader = unittest.TestLoader()
    missing = set(required)
    if contains:
        loader.testNamePatterns = ["*" + glob.escape(contains) + "*"]
        missing.clear()
        minimum = 1

    def record_module(test):
        missing.discard(type(test).__module__.rsplit(".", 1)[-1])

    def explain_selection(count, *, broken=False):
        if missing:
            print("Missing tests from: " + ", ".join(sorted(missing)), file=sys.stderr)
        if group == "companion" and broken:
            print("The companion suite needs X19-Core, X19-Surface, pyzmq and protobuf. "
                  "See docs/sil_simulation_guide.md section 7.6.", file=sys.stderr)
        if not count and not broken:
            family = "tooling" if group == "tools" else "Python SIL"
            print(f"No {family} tests matched {contains!r} in {group}.", file=sys.stderr)
        elif minimum > 1 and count < minimum:
            print(f"Expected at least {minimum} tests in the full suite.", file=sys.stderr)

    class ModuleResult(unittest.TextTestResult):
        def startTest(self, test):
            record_module(test)
            super().startTest(test)

    with ExitStack() as stack:
        stack.enter_context(patch.dict(os.environ, ROV_TEST_FILTER="", ROV_COMPACT=""))
        if list_tests:
            # Discovery imports the same modules and applies exactly the same
            # filter as a run. Never invoke fixtures or enter a test runner.
            names, errors = _discover_ids(loader, load_suite, record_module)
            if errors or missing or len(names) < minimum:
                for error in errors:
                    print(_short_detail(error) if compact else error.rstrip(), file=sys.stderr)
                explain_selection(len(names), broken=bool(errors))
                return False
            print("\n".join(names))
            if not compact:
                noun = "test" if len(names) == 1 else "tests"
                print(f"Selected {len(names)} Python {noun}. No tests were run.")
            return True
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
    explain_selection(ran, broken=bool(result.errors or result.skipped))
    if result.expectedFailures:
        print(f"Expected failures cannot be counted as passing checks ({len(result.expectedFailures)}).", file=sys.stderr)
    if compact:
        problems = [*result.errors, *result.failures, *result.skipped, *result.expectedFailures]
        problems.extend((case, "Unexpected success") for case in result.unexpectedSuccesses)
        for case, detail in problems[:5]:
            print(f"{case.id()}\n{_short_detail(detail)}", file=sys.stderr)
        if len(problems) > 5:
            print(f"{len(problems) - 5} more results omitted. Rerun without --compact.", file=sys.stderr)
    return False
