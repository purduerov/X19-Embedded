"""Tier 1 Feature Coverage: R3 Host SIL CTest Test Execution & Scope.

Tests that all required host tests pass with 100% success and zero regressions,
and that filtering flags (--suite, --node, -R, -k) operate accurately.
"""

from __future__ import annotations

import json
import re
import subprocess
import unittest

from tests.e2e.e2e_context import (
    REPO_ROOT,
    run_rov_cli,
)


class TestR3SilCTest(unittest.TestCase):
    """Verify Host SIL CTest test execution, scope resolution, and filter arguments."""

    def test_r3_rov_test_scope_runs_all_suites_by_default(self):
        """Compare the tests actually started against CTest discovery, including startup checks."""
        res = run_rov_cli(["test"], timeout=180)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        listing = subprocess.run(
            ["ctest", "--test-dir", "build-native", "--show-only=json-v1"],
            cwd=REPO_ROOT, capture_output=True, text=True, check=True,
        )
        registered = {case["name"] for case in json.loads(listing.stdout)["tests"]}
        expected = {name for name in registered if not name.startswith("target_bsp_")}
        started = set(re.findall(r"(?m)^\s*Start\s+\d+: (\S+)", res.stdout))
        self.assertIn("target_startup_node2", expected)
        self.assertIn("test_safety", expected)
        self.assertEqual(started, expected)
        self.assertIn("100% tests passed", res.stdout)

    def test_r3_rov_test_literal_filter_and_empty_selection(self):
        match = run_rov_cli(["test", "-k", "heartbeat"])
        self.assertEqual(match.returncode, 0, match.stderr + match.stdout)
        self.assertIn("test_safety", match.stdout)
        miss = run_rov_cli(["test", "-k", "unknown_test_zzz", "--compact"])
        self.assertNotEqual(miss.returncode, 0)
        self.assertIn("No tests", miss.stderr)

    def test_r3_rov_test_filter_by_suite(self):
        """Verify: python rov.py test --suite safety filters test execution to safety suite."""
        res = run_rov_cli(["test", "--suite", "safety"])
        self.assertEqual(res.returncode, 0, f"rov test --suite safety failed:\n{res.stderr}\n{res.stdout}")
        self.assertIn("suite:safety", res.stdout)
        self.assertIn("100% tests passed", res.stdout)

    def test_r3_rov_test_filter_by_node(self):
        """Verify: python rov.py test --node control_board filters to control board tests."""
        res = run_rov_cli(["test", "--node", "control_board"])
        self.assertEqual(res.returncode, 0, f"rov test --node control_board failed:\n{res.stderr}\n{res.stdout}")
        self.assertIn("node:control_board", res.stdout)
        self.assertIn("100% tests passed", res.stdout)

    def test_r3_rov_test_filter_by_regex(self):
        """Verify: python rov.py test -R 'test_driver_bme280' runs only matching test."""
        res = run_rov_cli(["test", "-R", "test_driver_bme280"])
        self.assertEqual(res.returncode, 0, f"rov test -R failed:\n{res.stderr}\n{res.stdout}")
        self.assertIn("test_driver_bme280", res.stdout)
        self.assertIn("1/1 Test", res.stdout)


if __name__ == "__main__":
    unittest.main()
