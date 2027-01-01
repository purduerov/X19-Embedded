"""The Python SIL launcher must count real results and run only the selected host checks."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from tests.sil_companion_bridge import workspace_paths
from tools.rov_cli import cli, python_tests, sil_tests


class TestCompanionWorkspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.core = self.root / "System_Software/X19-Core"
        self.surface = self.root / "X19-Surface"
        for checkout, package, schema in (
            (self.core, "src/python/messaging", "src/protocols/python/telemetry_pb2.py"),
            (self.surface, "src/zmq/python/messaging", "src/zmq/protocols/python/telemetry_pb2.py"),
        ):
            (checkout / package).mkdir(parents=True)
            (checkout / schema).parent.mkdir(parents=True)
            (checkout / schema).touch()
        workspace = patch.dict(os.environ, {
            "X19_WORKSPACE_ROOT": str(self.root), "X19_CORE_DIR": "", "X19_SURFACE_DIR": "",
        })
        workspace.start()
        self.addCleanup(workspace.stop)

    def test_one_root_can_contain_both_workspace_layouts(self):
        self.assertEqual(workspace_paths.find_x19_repo_dir("X19-Core"), self.core)
        self.assertEqual(workspace_paths.find_x19_repo_dir("X19-Surface"), self.surface)

    def test_explicit_paths_cannot_silently_fall_back_to_another_checkout(self):
        for repo, key in (("X19-Core", "X19_CORE_DIR"), ("X19-Surface", "X19_SURFACE_DIR")):
            with self.subTest(repo=repo), patch.dict(os.environ, {key: str(self.root / "absent")}):
                with self.assertRaisesRegex(FileNotFoundError, key):
                    workspace_paths.find_x19_repo_dir(repo)

    def test_explicit_workspace_excludes_working_directory_and_home_fallbacks(self):
        self.assertEqual(workspace_paths._candidate_roots(), [self.root])

    def test_messaging_tree_alone_cannot_supply_the_required_proto(self):
        (self.core / "src/protocols/python/telemetry_pb2.py").unlink()
        with self.assertRaisesRegex(FileNotFoundError, "telemetry_pb2.py"):
            workspace_paths.find_x19_repo_dir("X19-Core")

    def test_dashboard_uses_the_selected_schema_without_a_messaging_install(self):
        schema = self.core / "src/protocols/python/telemetry_pb2.py"
        schema.write_text("source = 'selected'\n", encoding="utf-8")
        (self.core / "src/python/messaging").rmdir()
        original = list(sys.path)
        with patch.dict(sys.modules, telemetry_pb2=object()):
            self.assertEqual(workspace_paths.load_core_schema().source, "selected")
        self.assertEqual(sys.path, original)
        with self.assertRaises(FileNotFoundError):
            workspace_paths.find_x19_repo_dir("X19-Core")
        with patch.dict(os.environ, X19_CORE_DIR=str(self.root / "missing")):
            with self.assertRaisesRegex(FileNotFoundError, "X19_CORE_DIR"):
                workspace_paths.load_core_schema()

    def test_worktree_gitdir_can_be_relative_to_the_git_file(self):
        checkout = self.root / "linked/tree"
        script = checkout / "tests/sil_companion_bridge/workspace_paths.py"
        script.parent.mkdir(parents=True)
        (checkout / ".git").write_text("gitdir: ../../main/.git/worktrees/test\n", encoding="utf-8")
        with patch.dict(os.environ, {"X19_WORKSPACE_ROOT": ""}), patch.object(workspace_paths, "__file__", str(script)):
            self.assertIn(self.root / "main", workspace_paths._candidate_roots())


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


class TestToolSelection(unittest.TestCase):
    def test_verbose_runner_only_shows_application_output_for_failed_cases(self):
        for group in ("tools", "protocol"):
            for fail in (False, True):
                def simulated_action():
                    print("mock upload complete")
                    print("mock bus connected", file=sys.stderr)
                    if fail:
                        raise AssertionError("sample failure")

                suite = unittest.TestSuite([unittest.FunctionTestCase(simulated_action)])
                with (
                    self.subTest(group=group, fail=fail),
                    redirect_stdout(io.StringIO()) as output, redirect_stderr(io.StringIO()) as error,
                ):
                    passed = python_tests.run_checked(lambda _: suite, group, "", False, required=())
                    log = output.getvalue() + error.getvalue()
                    self.assertEqual(passed, not fail, log)
                    self.assertIn("simulated_action", log)
                    for message in ("mock upload complete", "mock bus connected", "sample failure"):
                        self.assertEqual(message in log, fail, log)

    def test_tool_selection_does_not_configure_or_start_a_simulator(self):
        with (
            patch.object(sys, "argv", ["rov", "test", "--tools", "--compact", "-k", "test_case_filter_is_literal"]),
            patch.object(cli, "run_cmd") as run, patch.object(sil_tests, "selected_server") as server,
            patch.dict(os.environ, ROV_TEST_FILTER="unrelated", X19_SIL_SERVER="stale"),
            redirect_stdout(io.StringIO()) as output,
        ):
            cli.main()
        run.assert_not_called()
        server.assert_not_called()
        self.assertIn("tooling checks: ok=1 skipped=0", output.getvalue())

    def test_tools_dry_run_lists_the_selection_without_importing_suites(self):
        with (
            patch.object(sys, "argv", ["rov", "test", "--tools", "--dry-run"]),
            patch.object(unittest.TestLoader, "loadTestsFromNames") as loader,
            patch.object(cli, "run_cmd") as run, redirect_stdout(io.StringIO()) as output,
        ):
            cli.main()
        run.assert_not_called()
        loader.assert_not_called()
        self.assertIn("tests.test_agent_harness", output.getvalue())
        self.assertIn("tests.test_rov_sil", output.getvalue())
        self.assertNotIn("test_suite_manifest", output.getvalue())

    def test_tools_reject_conflicting_build_commands(self):
        for flags in (["--preset", "sil-debug"], ["--python-sil"], ["--soak", "60"], ["--target"],
                      ["--node", "all"], ["--suite", "shared"], ["-R", "fuzz"]):
            with (
                self.subTest(flags=flags), patch.object(sys, "argv", ["rov", "test", "--tools", *flags]),
                patch.object(cli, "run_cmd") as run, redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                cli.main()
            self.assertEqual(caught.exception.code, 2)
            run.assert_not_called()

    def test_missing_tooling_results_fail_even_if_another_module_passed(self):
        suite = unittest.TestSuite([unittest.FunctionTestCase(lambda: None)])
        with (
            patch.object(sys, "argv", ["rov", "test", "--tools", "--compact"]),
            patch.object(unittest.TestLoader, "loadTestsFromNames", return_value=suite),
            redirect_stderr(io.StringIO()) as error, self.assertRaises(SystemExit) as caught,
        ):
            cli.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("test_can_sniffer", error.getvalue())


class TestPythonListings(unittest.TestCase):
    def listing(self, *options, expected=0):
        with (
            patch.object(sys, "argv", ["rov", "test", "--list", "--compact", *options]),
            patch.dict(os.environ, ROV_TEST_FILTER="stale", X19_SIL_SERVER="stale"),
            patch.object(cli, "run_cmd") as run,
            patch.object(sil_tests, "selected_server") as server,
            patch.object(unittest.TextTestRunner, "run") as runner,
            redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err,
        ):
            try:
                cli.main()
                code = 0
            except SystemExit as exc:
                code = exc.code
        self.assertEqual(code, expected, err.getvalue())
        run.assert_not_called()
        server.assert_not_called()
        runner.assert_not_called()
        return out.getvalue(), err.getvalue()

    def test_lists_real_ids_from_modules_discovery_and_the_loopback_selection(self):
        for options, term in (
            (["--tools"], "test_filter_is_literal_and_does_not_match_an_unrelated_test"),
            (["--python-sil", "gateway"], "test_stop_behind_a_full_receive_batch_blocks_refresh"),
            (["--python-sil", "loopback"], "test_signed_throttle_distinguishes_stop"),
        ):
            with self.subTest(options=options):
                out, _ = self.listing(*options, "-k", term)
                self.assertEqual(out.count(term), 1)
                self.assertIn("tests.", out)
                self.assertNotIn("checks: ok=", out)

    def test_list_dry_run_does_not_import_tests_or_configure_a_build(self):
        with (
            patch.object(unittest.TestLoader, "discover") as discover,
            patch.object(unittest.TestLoader, "loadTestsFromNames") as load,
        ):
            for options in (["--tools"], ["--python-sil", "gateway"]):
                out, _ = self.listing(*options, "--dry-run")
                self.assertIn("test_gateway" if "gateway" in options else "test_rov_sil", out)
                self.assertNotIn("cmake", out)
            discover.assert_not_called()
            load.assert_not_called()

    def test_list_rejects_empty_selections_and_broken_imports(self):
        for options in (["--tools"], ["--python-sil", "protocol"]):
            out, error = self.listing(*options, "-k", "test_*", expected=1)
            self.assertIn("matched", error)
            self.assertEqual(out, "")
        with patch.object(python_tests, "TOOL_MODULES", ("test_rov_sil", "test_missing_in_this_checkout")):
            out, error = self.listing("--tools", "-k", "test_filter_is_literal", expected=1)
        self.assertIn("test_missing_in_this_checkout", error)
        self.assertNotIn("_FailedTest", out)
        self.assertEqual(out, "")

    def test_module_skip_during_discovery_is_not_a_matching_case(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(sys, "path", list(sys.path)):
            (Path(tmp) / "test_missing_feature.py").write_text(
                'import unittest\nraise unittest.SkipTest("optional package unavailable")\n',
                encoding="utf-8",
            )
            skipped = unittest.TestLoader().discover(tmp)
        with patch.object(unittest.TestLoader, "discover", return_value=skipped):
            out, error = self.listing("--python-sil", "protocol", "-k", "missing_case", expected=1)
        self.assertIn("optional package unavailable", error)
        self.assertEqual(out, "")

    def test_list_rejects_a_partial_group_unless_the_user_supplied_a_filter(self):
        selection = unittest.TestSuite([TestToolSelection("test_tools_reject_conflicting_build_commands")])
        with patch.object(unittest.TestLoader, "discover", return_value=selection):
            out, error = self.listing("--python-sil", "dashboard", expected=1)
            self.assertIn("test_dashboard_app", error)
            self.assertEqual(out, "")
            out, _ = self.listing("--python-sil", "dashboard", "-k", "conflicting")
            self.assertIn("test_tools_reject_conflicting_build_commands", out)


class TestSilSelection(unittest.TestCase):
    def test_soak_dry_run_selects_one_server_without_running_it(self):
        with (
            patch.object(sys, "argv", ["rov", "test", "--preset", "sil-sanitize", "--soak", "60",
                                       "--seed", "0", "--dry-run"]),
            patch.object(cli, "run_cmd") as command,
            patch("tests.sil_stimulus.soak.run") as drive,
            redirect_stdout(io.StringIO()) as output,
        ):
            cli.main()
        command.assert_not_called()
        drive.assert_not_called()
        text = output.getvalue()
        self.assertIn("--target sil_bridge_server", text)
        self.assertIn("build/sil-sanitize", text)
        self.assertIn("60", text)
        self.assertIn("seed 0", text)
        self.assertNotIn("pi_gateway", text)
        self.assertNotIn("ctest", text)

    def test_invalid_soak_or_mixed_selection_fails_before_configure(self):
        invalid = [["--soak", v] for v in ("-1", "0", "nan", "inf")]
        invalid += [["--soak", "30", *extra] for extra in (
            ["--target"], ["--node", "all"], ["-R", "foo"], ["--suite", "app"],
            ["--python-sil", "soak"], ["-k", "throttle"],
        )]
        for options in [*invalid, ["--seed", "341"]]:
            with (
                self.subTest(options=options), patch.object(sys, "argv", ["rov", "test", *options]),
                patch.object(cli, "run_cmd") as command, redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit) as caught,
            ):
                cli.main()
            self.assertEqual(caught.exception.code, 2)
            command.assert_not_called()

    def test_groups_using_the_gateway_build_it_from_the_same_tree(self):
        for group in ("gateway", "all", "loopback", "protocol"):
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
            ["cmake", "--preset", "sil-sanitize", f"-DPYTHON3_EXECUTABLE:FILEPATH={sys.executable}"],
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

    def report(self, suite, group="protocol", contains=""):
        out = io.StringIO()
        with (
            patch.object(unittest.TestLoader, "discover", return_value=suite) as discover,
            patch.dict(os.environ, {"X19_SIL_SERVER": "original"}),
            redirect_stdout(out), redirect_stderr(out),
        ):
            success = sil_tests.run(self.root, "build", group, contains, True)
            self.assertEqual(os.environ["X19_SIL_SERVER"], "original")
        return success, out.getvalue(), discover

    def test_missing_binary_does_not_fall_back_to_a_previous_tree(self):
        self.binary.unlink()
        success, text, discover = self.report(unittest.TestSuite())
        self.assertFalse(success)
        self.assertIn("sil_bridge_server", text)
        discover.assert_not_called()

    def test_timed_run_uses_the_requested_binary_and_outputs_one_json_object(self):
        build = self.root / "build-native"
        self.binary.parent.parent.rename(build)
        engine = build / "tests" / self.binary.name
        with (
            patch.object(cli, "REPO_ROOT", self.root),
            patch.object(sys, "argv", ["rov", "test", "--soak", "1.5", "--seed", "4"]),
            patch.dict(os.environ, X19_SIL_SERVER="stale", ROV_TEST_FILTER="old"),
            patch.object(cli, "run_cmd") as command,
            patch("tests.sil_stimulus.soak.run", return_value={"snapshots": 713}) as drive,
            redirect_stdout(io.StringIO()) as out,
        ):
            cli.main()
        self.assertEqual(json.loads(out.getvalue()), {"snapshots": 713})
        drive.assert_called_once_with(1.5, seed=4, executable=engine)
        self.assertEqual(command.call_args.args[0], ["cmake", "--build", "build-native", "--target", "sil_bridge_server"])
        self.assertTrue(all(item.kwargs["compact"] for item in command.call_args_list))

    def test_timed_run_refuses_a_missing_engine_even_with_an_override(self):
        with (
            patch.object(cli, "REPO_ROOT", self.root),
            patch.object(sys, "argv", ["rov", "test", "--soak", "60"]),
            patch.dict(os.environ, X19_SIL_SERVER=str(self.binary)),
            patch.object(cli, "run_cmd"),
            patch("tests.sil_stimulus.soak.run") as drive,
            redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as caught,
        ):
            cli.main()
        self.assertEqual(caught.exception.code, 1)
        self.assertIn("build-native", err.getvalue())
        drive.assert_not_called()

    def test_sibling_integration_is_explicit_and_separate_from_the_single_repo_suite(self):
        for group, folder, pattern in (
            ("all", "sil_stimulus", "test_*.py"),
            ("bridge", "sil_stimulus", "test_companion_link.py"),
            ("companion", "sil_companion_bridge", "test_full_system_sil.py"),
        ):
            with self.subTest(group=group):
                _, _, discovery = self.report(unittest.TestSuite(), group)
                self.assertEqual(Path(discovery.call_args.args[0]), self.root / "tests" / folder)
                self.assertEqual(discovery.call_args.kwargs["pattern"], pattern)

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

    @staticmethod
    def module_suite(modules, count):
        cases = [
            type("Case", (unittest.TestCase,), {
                "__module__": "tests.sil_stimulus." + module, "runTest": lambda self: None,
            })
            for module in modules
        ]
        return unittest.TestSuite(cases[i % len(cases)]() for i in range(count))

    def test_a_large_suite_cannot_hide_missing_dashboard_modules(self):
        other = ["test_stimulus_flows", "test_companion_link", "test_protocol_roundtrip",
                 "test_hil_safety", "test_gateway", "test_soak", "test_stimulus_cli"]
        dashboard = ["test_dashboard_app", "test_dashboard_control"]
        ok, text, _ = self.report(self.module_suite(other, 253), "all")
        self.assertFalse(ok, text)
        for name in dashboard:
            self.assertIn(name, text)
        ok, text, _ = self.report(self.module_suite(other + dashboard, 253), "all")
        self.assertTrue(ok, text)

    def test_a_partial_group_is_only_allowed_with_a_filter(self):
        for group, module, missing in (
            ("dashboard", "test_dashboard_control", "test_dashboard_app"),
            ("stimulus", "test_stimulus_flows", "test_stimulus_cli"),
        ):
            with self.subTest(group=group):
                ok, text, _ = self.report(self.module_suite([module], 2), group)
                self.assertFalse(ok, text)
                self.assertIn(missing, text)
                ok, text, _ = self.report(self.module_suite([module], 2), group, "Case")
                self.assertTrue(ok, text)

    def test_loopback_can_filter_the_windows_selection_without_running_a_server(self):
        for term, expected in (("test_signed_throttle_distinguishes_stop", True), ("no_such_case", False)):
            with self.subTest(term=term):
                ok, text, discovery = self.report(unittest.TestSuite(), "loopback", term)
                discovery.assert_not_called()
                self.assertEqual(ok, expected, text)
                self.assertIn("ok=1" if expected else "No Python SIL tests", text)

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
