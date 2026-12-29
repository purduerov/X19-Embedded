"""Safety and reporting contracts for the offline end-to-end suite."""

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest.mock import patch

from tests.e2e import _suite, e2e_context as fixtures, run_all
from tools import check_prereqs
from tools.rov_can import transport


class OfflineTests(unittest.TestCase):
    def test_build_prerequisites_do_not_query_or_require_hardware_tools(self):
        with (
            patch.object(check_prereqs, "find_cube_programmer", side_effect=AssertionError("queried programmer")),
            patch.object(check_prereqs, "find_arm_gcc", return_value=(Path("arm-none-eabi-gcc"), True)),
            patch.object(check_prereqs, "_missing_runtime", return_value=[]),
            patch.object(check_prereqs.shutil, "which", side_effect=lambda name: name),
            patch.object(check_prereqs, "_first_line", return_value="version 3.22.0"),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(check_prereqs.main(build_only=True), 0)
            self.assertNotIn("STM32_Programmer_CLI", output.getvalue())
            self.assertNotIn("pyserial", output.getvalue())

    def test_hardware_commands_are_rejected_before_subprocess_creation(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("launched a command")):
            for command in ("run", "flash", "monitor", "devices", "can", "generate", "unknown"):
                with self.subTest(command=command), self.assertRaisesRegex(ValueError, "offline"):
                    fixtures.run_rov_cli([command])

    def test_can_cli_does_not_allow_physical_or_remote_endpoints(self):
        from tools.rov_can import cli

        with patch("socket.create_connection", side_effect=AssertionError("unexpected connection")) as connect:
            for wrong_sil, message in ((None, "physical CAN"), ("192.0.2.1:1", "Unexpected SIL peer"),
                                       ("127.0.0.1:2", "Unexpected SIL peer")):
                with self.subTest(endpoint=wrong_sil), patch.object(
                    cli, "open_transport", side_effect=lambda *_: transport.open_transport(sil=wrong_sil)
                ), self.assertRaisesRegex(AssertionError, message):
                    fixtures.run_sil_cli(1, "estop")
            connect.assert_not_called()

    def test_mock_dispatch_cannot_launch_programmer(self):
        with patch.object(subprocess, "run", side_effect=AssertionError("real subprocess")) as run:
            fixtures.check_device_dispatch(["flash", "control_board", "-b", "g474"], "control_board", "g474")
            fixtures.check_device_dispatch(["run", "-t", "0.1"], "control_board", "g474", timeout=0.1)
            run.assert_not_called()

    def test_workspace_includes_local_edits_and_excludes_build_trees(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(run_all, "SOURCE_PATHS", ("boards", "rov.toml")):
            root, dest = Path(tmp), Path(tmp) / "copy"
            dest.mkdir()
            (root / "boards/demo/build").mkdir(parents=True)
            local = root / "boards/demo/input.ioc"
            local.write_bytes(b"local edit")
            (root / "boards/demo/build/.ninja_lock").touch()
            (root / "rov.toml").touch()
            run_all.copy_sources(root, dest)
            copied = dest / "boards/demo/input.ioc"
            self.assertEqual(copied.read_bytes(), b"local edit")
            copied.write_bytes(b"changed")
            self.assertEqual(local.read_bytes(), b"local edit")
            self.assertFalse((dest / "boards/demo/build").exists())

    def test_tempdir_inside_source_does_not_copy_itself(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(run_all, "SOURCE_PATHS", ("boards",)):
            root = Path(tmp)
            dest = root / "boards" / "tmp"
            dest.mkdir(parents=True)
            with self.assertRaisesRegex(ValueError, "temporary"):
                run_all.copy_sources(root, dest)

    def test_mock_server_rejects_external_interface(self):
        with self.assertRaisesRegex(ValueError, "loopback"):
            fixtures.MockSilTcpServer("0.0.0.0")

    def test_mock_wire_format_rejects_wrong_magic_and_oversize_length(self):
        packet = fixtures.pack_sil_can_frame(1, b"")
        for data in (bytes(4) + packet[4:], packet[:8] + b"\x41" + packet[9:]):
            with self.subTest(packet=data), self.assertRaises(ValueError):
                fixtures.unpack_sil_can_frame(data)


class ReportTests(unittest.TestCase):
    def report(self, cases, *flags):
        with (
            patch.object(sys, "argv", ["run_all.py", "--tier", "2", "--json", *flags]),
            patch.object(unittest.TestLoader, "discover", return_value=unittest.TestSuite(cases)),
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()),
        ):
            code = _suite.main()
        return code, json.loads(output.getvalue())

    def test_empty_selection_cannot_succeed(self):
        code, report = self.report([unittest.FunctionTestCase(lambda: None)], "-k", "typo_no_such_test")
        self.assertNotEqual(code, 0)
        self.assertEqual(report["overall"]["status"], "FAIL")
        self.assertEqual(report["overall"]["total"], 0)

    def test_strict_rejects_skips_and_default_rejects_all_skipped(self):
        def skip():
            raise unittest.SkipTest("missing dependency")

        for flags, passed, expected in (([], 1, 0), (["--strict"], 1, 1), ([], 0, 1)):
            with self.subTest(flags=flags, passed=passed):
                cases = [unittest.FunctionTestCase(skip)]
                if passed:
                    cases.append(unittest.FunctionTestCase(lambda: print("incidental stdout")))
                code, report = self.report(cases, *flags)
                self.assertEqual(code, expected)
                self.assertEqual(report["overall"]["skipped"], 1)
                self.assertEqual(report["overall"]["passed"], passed)

    def test_failure_has_diagnostics_and_nonzero_exit_in_json(self):
        def fail():
            print("unexpected stdout from compiler fixture")
            raise AssertionError("firmware regression")

        code, report = self.report([unittest.FunctionTestCase(fail)])
        self.assertNotEqual(code, 0)
        self.assertEqual(report["overall"]["failed"], 1)
        [tier] = report["tiers"].values()
        self.assertIn("firmware regression", tier["records"][0]["error"])
        self.assertIn("unexpected stdout", tier["records"][0]["error"])

    def test_missing_tier_fails_full_run_but_allows_focused_filter(self):
        def present():
            pass

        for flags, expected in (([], 1), (["-k", "present"], 0)):
            tiers = [unittest.TestSuite([unittest.FunctionTestCase(present)]), unittest.TestSuite()]
            with (
                self.subTest(flags=flags),
                patch.object(_suite, "TIERS", {1: ("one", "one"), 2: ("two", "two")}),
                patch.object(sys, "argv", ["run_all.py", "--strict", "--json", *flags]),
                patch.object(unittest.TestLoader, "discover", side_effect=tiers),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(_suite.main(), expected)
                self.assertEqual(json.loads(output.getvalue())["overall"]["passed"], 1)
