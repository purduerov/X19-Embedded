"""The Python SIL launcher must count real results and run only the selected host checks."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tools.rov_cli import cli, sil_tests


class TestDashboardDiscovery(unittest.TestCase):
    def discover_without_site_packages(self, folder):
        # Run the real module in a fresh interpreter so an installed Streamlit
        # or an earlier test's imports cannot hide missing dependencies.
        return subprocess.run(
            [sys.executable, "-S", "-m", "unittest", "-v",
             "tests.sil_stimulus.test_dashboard_app.TestDashboardAppModule"],
            cwd=cli.REPO_ROOT, env={**os.environ, "PYTHONPATH": folder},
            capture_output=True, text=True, timeout=20, check=False,
        )

    def test_absent_streamlit_gives_an_actionable_module_skip(self):
        with tempfile.TemporaryDirectory() as folder:
            result = self.discover_without_site_packages(folder)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("skipped=1", result.stderr)
        self.assertIn("pip install", result.stderr)
        self.assertIn("streamlit", result.stderr)

    def test_streamlit_import_fault_is_an_error(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "streamlit.py").write_text('raise RuntimeError("broken streamlit installation")\n')
            result = self.discover_without_site_packages(folder)
        self.assertNotEqual(result.returncode, 0, result.stderr)
        self.assertIn("RuntimeError: broken streamlit installation", result.stderr)
        self.assertNotIn("skipped=", result.stderr)


class TestSilSelection(unittest.TestCase):
    def test_full_and_gateway_groups_build_the_matching_gateway(self):
        for group in ("gateway", "all", "protocol"):
            out = io.StringIO()
            with (
                self.subTest(group=group),
                patch.object(sys, "argv", ["rov", "test", "--python-sil", group, "--dry-run"]),
                redirect_stdout(out),
            ):
                cli.main()
                self.assertIn("--target sil_bridge_server", out.getvalue())
                self.assertEqual(" pi_gateway" in out.getvalue(), group != "protocol")

    def test_dashboard_uses_the_selected_build_and_ignores_old_shell_settings(self):
        with (
            patch.dict(os.environ, {"ROV_TEST_FILTER": "old", "X19_SIL_SERVER": "other"}),
            patch.object(sys, "argv", ["rov", "test", "--python-sil", "dashboard",
                                       "--preset", "sil-sanitize", "--compact"]),
            patch.object(cli, "run_cmd") as command,
            patch.object(sil_tests, "run", return_value=True) as checks,
        ):
            cli.main()
        self.assertEqual([call.args[0] for call in command.call_args_list], [
            ["cmake", "--preset", "sil-sanitize"],
            ["cmake", "--build", "--preset", "sil-sanitize", "--target", "sil_bridge_server"],
        ])
        checks.assert_called_once_with(cli.REPO_ROOT, "build/sil-sanitize", "dashboard", "", True)

    def test_incompatible_filters_fail_before_build(self):
        for selection in (["--target"], ["--node", "all"], ["--suite", "app"], ["-R", "other"]):
            with (
                self.subTest(selection=selection),
                patch.object(sys, "argv", ["rov", "test", "--python-sil", *selection]),
                patch.object(cli, "run_cmd") as command,
                redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                cli.main()
            self.assertEqual(caught.exception.code, 2)
            command.assert_not_called()

    def test_dry_run_shows_the_native_target_and_filter_without_running_tests(self):
        out = io.StringIO()
        with (
            patch.object(sys, "argv", ["rov", "test", "--python-sil", "-k", "busy_port", "--dry-run"]),
            patch.object(cli, "run_cmd") as command,
            patch.object(sil_tests, "run") as run,
            redirect_stdout(out),
        ):
            cli.main()
        command.assert_not_called()
        run.assert_not_called()
        self.assertIn("build-native --target sil_bridge_server", out.getvalue())
        self.assertIn("busy_port", out.getvalue())
        self.assertNotIn("ctest", out.getvalue())

    def test_failed_checks_fail_the_cli(self):
        with (
            patch.object(sys, "argv", ["rov", "test", "--python-sil", "protocol"]),
            patch.object(cli, "run_cmd"),
            patch.object(sil_tests, "run", return_value=False),
            self.assertRaises(SystemExit) as caught,
        ):
            cli.main()
        self.assertEqual(caught.exception.code, 1)


class TestSilResult(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.binary = self.root / "build" / "tests" / ("sil_bridge_server.exe" if os.name == "nt" else "sil_bridge_server")
        self.binary.parent.mkdir(parents=True)
        self.binary.touch(mode=0o755)

    def report(self, suite, group="protocol"):
        out = io.StringIO()
        with (
            patch.object(unittest.TestLoader, "discover", return_value=suite) as discover,
            patch.dict(os.environ, {"X19_SIL_SERVER": "original"}),
            redirect_stdout(out), redirect_stderr(out),
        ):
            success = sil_tests.run(self.root, "build", group, "", True)
            self.assertEqual(os.environ["X19_SIL_SERVER"], "original")
        return success, out.getvalue(), discover

    def test_missing_binary_does_not_fall_back_to_a_previous_tree(self):
        self.binary.unlink()
        success, text, discover = self.report(unittest.TestSuite())
        self.assertFalse(success)
        self.assertIn("sil_bridge_server", text)
        discover.assert_not_called()

    def test_compact_success_uses_real_results_even_if_application_logs_look_like_tests(self):
        def check():
            self.assertEqual(Path(os.environ["X19_SIL_SERVER"]), self.binary)
            print("... skipped bogus reason\n... ok\n" * 1000)

        success, text, _ = self.report(unittest.TestSuite([unittest.FunctionTestCase(check)]))
        self.assertTrue(success, text)
        self.assertIn("ok=1 skipped=0", text)
        self.assertLess(len(text), 200)

    def test_empty_incomplete_skipped_and_broken_runs_fail(self):
        def skipped():
            self.skipTest("missing streamlit")

        def broken():
            self.fail("wrong channel")

        for group, cases, reason in (
            ("dashboard", [], "No Python SIL tests"),
            ("all", [lambda: None], "250"),
            ("dashboard", [skipped], "missing streamlit"),
            ("protocol", [broken], "wrong channel"),
        ):
            with self.subTest(reason=reason):
                suite = unittest.TestSuite(unittest.FunctionTestCase(case) for case in cases)
                success, text, _ = self.report(suite, group)
                self.assertFalse(success, text)
                self.assertIn(reason, text)

    def test_filter_is_literal_and_does_not_match_an_unrelated_test(self):
        selected = []

        class Sample(unittest.TestCase):
            def test_literal(self):
                selected.append(True)

        for term, expected in (("literal", True), ("lit*ral", False), ("absent", False)):
            with (
                self.subTest(term=term),
                patch.object(unittest.TestLoader, "discover",
                             lambda loader, *a, **k: loader.loadTestsFromTestCase(Sample)),
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
            ):
                self.assertEqual(sil_tests.run(self.root, "build", "protocol", term, True), expected)
        self.assertEqual(selected, [True])

    def test_skipped_class_is_visible_even_when_no_individual_case_ran(self):
        class MissingDependency(unittest.TestCase):
            @classmethod
            def setUpClass(cls):
                raise unittest.SkipTest("no streamlit")

            def test_one(self):
                self.fail("must be skipped")

        ok, text, _ = self.report(unittest.TestLoader().loadTestsFromTestCase(MissingDependency))
        self.assertFalse(ok)
        self.assertIn("no streamlit", text)
        self.assertIn("1 skipped", text)

    def test_expected_failure_never_counts_as_a_passing_check(self):
        class BrokenTest(unittest.TestCase):
            @unittest.expectedFailure
            def test_pending(self):
                self.fail("pending")

        ok, text, _ = self.report(unittest.TestLoader().loadTestsFromTestCase(BrokenTest))
        self.assertFalse(ok)
        self.assertIn("pending", text)
        self.assertNotIn("ok=1", text)
