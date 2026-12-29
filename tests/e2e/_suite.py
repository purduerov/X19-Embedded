"""Test discovery and reporting for the temporary workspace created by run_all.py."""

import argparse
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import sys
import time
import unittest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT))

TIERS = {
    1: ("tier1_features", "Tier 1: Feature Coverage"),
    2: ("tier2_boundaries", "Tier 2: Boundary & Corner Cases"),
    3: ("tier3_combinations", "Tier 3: Cross-Feature Combinations"),
    4: ("tier4_real_world", "Tier 4: Real-World Scenarios"),
}


class TestResult(unittest.TextTestResult):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.records = []

    def addSuccess(self, test):
        super().addSuccess(test)
        self.records.append({"name": test.id(), "status": "PASSED"})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.records.append({"name": test.id(), "status": "SKIPPED", "reason": reason})


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def run_tier(directory: str, pattern: str, verbose: bool) -> dict:
    suite = unittest.TestLoader().discover(
        start_dir=str(REPO_ROOT / "tests/e2e" / directory), top_level_dir=str(REPO_ROOT)
    )
    if pattern:
        # Never hide an import failure behind a name filter.
        suite = unittest.TestSuite(case for case in cases(suite)
                                   if pattern.casefold() in case.id().casefold() or case.id().startswith("unittest.loader."))
    runner = unittest.TextTestRunner(
        stream=sys.stderr if verbose else io.StringIO(), verbosity=2 if verbose else 0,
        resultclass=TestResult, buffer=True,
    )
    start = time.monotonic()
    result = runner.run(suite)
    records = result.records
    for status, errors in (("FAILED", result.failures), ("ERROR", result.errors)):
        for test, error in errors:
            records.append({"name": test.id(), "status": status, "error": error})
    for test in result.unexpectedSuccesses:
        records.append({"name": test.id(), "status": "FAILED", "error": "Unexpected success"})
    return {
        "total": result.testsRun,
        "passed": sum(record["status"] == "PASSED" for record in records),
        "skipped": len(result.skipped),
        "failed": len(result.failures) + len(result.errors) + len(result.unexpectedSuccesses),
        "elapsed_sec": round(time.monotonic() - start, 3),
        "records": records,
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="tests/e2e/run_all.py", description="Run X19 E2E checks in a temporary checkout")
    parser.add_argument("--tier", type=int, choices=TIERS, help="Run just one tier")
    parser.add_argument("-k", "--filter", default="", help="Match this literal substring in a test ID")
    parser.add_argument("-v", "--verbose", action="store_true", help="Show individual results on stderr")
    parser.add_argument("--strict", action="store_true", help="Fail on any skipped test")
    parser.add_argument("--json", action="store_true", help="Print a single JSON report on stdout")
    args = parser.parse_args()

    start = time.monotonic()
    tiers = {}
    for number, (directory, title) in TIERS.items():
        if args.tier and number != args.tier:
            continue
        # unittest mirrors buffered stdout for failures. Keep stdout valid JSON
        # even when a compiler diagnostic or an imported module prints a line.
        with redirect_stdout(sys.stderr):
            result = run_tier(directory, args.filter, args.verbose)
        tiers[title] = result
        if not args.json:
            print(f"{title}  {result['passed']} passed, {result['skipped']} skipped, "
                  f"{result['failed']} failed ({result['elapsed_sec']:.2f}s)", flush=True)
            if not args.verbose:
                for record in result["records"]:
                    if record["status"] != "PASSED":
                        error = record.get("reason") or record.get("error", "")
                        if len(error) > 2400:
                            error = error[:1200] + "\n... use -v for full output ...\n" + error[-1200:]
                        print(record["name"], error, file=sys.stderr)

    overall = {k: sum(t[k] for t in tiers.values()) for k in ("total", "passed", "skipped", "failed")}
    overall["elapsed_sec"] = round(time.monotonic() - start, 3)
    if overall["failed"]:
        reason = "End-to-end test failure"
    elif not overall["total"]:
        reason = "No tests matched the selection"
    elif not args.filter and any(t["total"] == 0 for t in tiers.values()):
        reason = "An end-to-end tier contained no tests"
    elif not overall["passed"] or (args.strict and overall["skipped"]):
        reason = "Skipped tests prevented verification"
    else:
        reason = ""
    overall["status"] = "FAIL" if reason else "PASS"
    if reason:
        overall["reason"] = reason
    if args.json:
        print(json.dumps({"overall": overall, "tiers": tiers}, indent=2))
    else:
        print(f"[{overall['status']}] {overall['total']} tests, {overall['passed']} passed, "
              f"{overall['skipped']} skipped, {overall['failed']} failed ({overall['elapsed_sec']:.2f}s)")
        if reason:
            print(reason, file=sys.stderr)
    return 1 if reason else 0


if __name__ == "__main__":
    sys.exit(main())
