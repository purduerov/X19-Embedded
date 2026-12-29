"""Run the public lint command against a small, isolated checkout."""

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools import check_invariants
from tools.rov_cli import cli
from tools.rov_cli import format as formatting


class LintTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        # A directory above the checkout must not exclude the entire repository.
        self.root = Path(temp.name).resolve() / "build" / "repo"
        self.src = self.root / "drivers" / "src" / "fixture 1.c"
        self.src.parent.mkdir(parents=True)
        self.src.write_text("int x;\n", encoding="utf-8")
        (self.root / ".clang-format").write_text("BasedOnStyle: LLVM\n", encoding="utf-8")
        for module in (cli, formatting, check_invariants):
            self.enterContext(patch.object(module, "REPO_ROOT", self.root))

    def invoke(self, *args):
        with patch.object(sys, "argv", ["rov", "lint", *args]), patch.object(
            sys, "stdout", new_callable=io.StringIO
        ) as output, self.assertRaises(SystemExit) as rc:
            cli.main()
        return rc.exception.code, output.getvalue()

    def report(self, *args):
        status, output = self.invoke("--json", *args)
        result = json.loads(output)
        self.assertEqual(result["passed"], status == 0)
        for level in ("error", "warning"):
            self.assertEqual(result[level + "Count"], sum(v["severity"] == level for v in result["violations"]))
        return result

    def test_invalid_selections_cannot_report_success_or_expand_to_everything(self):
        (self.root / "empty").mkdir()
        (self.root / "build").mkdir()
        (self.root / "build/out.c").touch()
        for paths in ([], ["missing.c"], ["drivers", "missing.c"], ["empty"], ["build/out.c"], [".."]):
            with self.subTest(paths=paths):
                report = self.report("--files", *paths)
                self.assertFalse(report["passed"])
                self.assertEqual(report["violations"][0]["rule"], "input")
        status, text = self.invoke("--files", "missing.c")
        self.assertNotEqual(status, 0)
        self.assertIn("missing.c", text)

    def test_directory_is_checked_once_even_with_overlapping_file_argument(self):
        self.src.write_text("void *bad = malloc(1);\n", encoding="utf-8")
        (self.src.parent / "Drivers").mkdir()
        (self.src.parent / "Drivers/vendor.c").write_text("free(bad);\n", encoding="utf-8")
        report = self.report("--files", "drivers", str(self.src))
        self.assertEqual(report["errorCount"], 1)
        self.assertEqual(report["violations"][0]["rule"], "no-dynamic-alloc")
        self.assertEqual(self.report("--files", "drivers")["violations"], report["violations"])

    def test_explicit_selection_keeps_the_root_ioc_guard(self):
        (self.root / "misplaced.ioc").touch()
        self.src.write_text("free(x);\n", encoding="utf-8")
        report = self.report("--files", "misplaced.ioc")
        self.assertEqual(report["errorCount"], 1)
        self.assertEqual(report["violations"][0]["file"], "misplaced.ioc")

    def test_format_and_invariant_failures_are_one_json_result(self):
        self.src.write_text("void *bad = malloc(1);\n", encoding="utf-8")
        msg = f"{self.src}:3:8: error: code should be clang-formatted [-Wclang-format-violations]\n"
        with patch.object(formatting, "find_clang_format", return_value=Path("clang-format")), patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", msg)
        ) as run:
            report = self.report("--compact", "--format-check", "--files", "drivers")
        self.assertEqual(report["errorCount"], 2)
        self.assertIn("--dry-run", run.call_args.args[0])
        self.assertNotIn("-i", run.call_args.args[0])
        self.assertEqual(report["violations"][1]["file"], "drivers/src/fixture 1.c")
        self.assertEqual(report["violations"][1]["line"], 3)
        self.assertEqual(report["violations"][1]["rule"], "clang-format")

    def test_format_ignores_excluded_parent_outside_checkout(self):
        self.assertEqual(formatting.collect_format_files(), [self.src])

    def test_default_format_covers_the_gateway_and_skips_generated_tools(self):
        gateway = self.root / "tools/pi_gateway"
        gateway.mkdir(parents=True)
        sources = [gateway / name for name in ("main.cpp", "transport.cpp", "transport.hpp")]
        for source in sources:
            source.touch()
        vendor = self.root / "tools/esc_passthrough/Drivers"
        vendor.mkdir(parents=True)
        (vendor / "generated.c").touch()
        self.assertEqual(formatting.collect_format_files(), sorted([self.src, *sources]))

    def test_bad_format_path_cannot_modify_files_outside_the_checkout(self):
        outside = self.root.parent / "neighbor.c"
        outside.touch()
        for name in ("../neighbor.c", str(outside)):
            with (
                self.subTest(name=name),
                patch.object(formatting, "find_clang_format", return_value=Path("clang-format")),
                patch.object(subprocess, "run") as command,
            ):
                result = formatting.format_files(False, ["drivers", name])
                command.assert_not_called()
                self.assertNotEqual(result.status, 0)
                self.assertIn("checkout", result.error)

    def test_format_rejects_a_directory_link_in_an_explicit_path(self):
        neighbor = self.root.parent / "external"
        neighbor.mkdir()
        (neighbor / "outside.c").touch()
        try:
            (self.root / "link").symlink_to(neighbor, target_is_directory=True)
        except OSError as exc:
            self.skipTest(f"directory symlinks unavailable: {exc}")
        for path in ("link", "link/outside.c"):
            with self.subTest(path=path), self.assertRaisesRegex(OSError, "checkout"):
                formatting.collect_format_files([path])

    def test_missing_formatter_or_config_fails_in_json(self):
        with patch.object(formatting, "find_clang_format", return_value=None):
            self.assertEqual(self.report("--format-check")["errorCount"], 1)
        (self.root / ".clang-format").unlink()
        with patch.object(formatting, "find_clang_format", return_value=Path("clang-format")):
            self.assertEqual(self.report("--format-check")["errorCount"], 1)

    def test_compact_caps_human_output_and_keeps_all_json_records(self):
        self.src.write_text("free(p);\n" * 24, encoding="utf-8")
        with patch.dict(os.environ, ROV_COMPACT="1"):
            status, output = self.invoke()
            self.assertEqual(status, 1)
            self.assertEqual(output.count("[no-dynamic-alloc]"), 20)
            self.assertEqual(self.report()["errorCount"], 24)

    def test_strict_turns_warnings_into_failure_without_changing_severity(self):
        (self.root / "GEMINI.md").write_text("\n" * 151, encoding="utf-8")
        self.assertTrue(self.report()["passed"])
        result = self.report("--strict")
        self.assertFalse(result["passed"])
        self.assertEqual(result["warningCount"], 1)

    def database(self, directory, filename):
        db = self.root / directory
        db.mkdir(parents=True)
        row = {"directory": str(db), "file": filename, "command": "cc -c fixture.c"}
        (db / "compile_commands.json").write_text(json.dumps([row]), encoding="utf-8")
        return db

    def test_tidy_requires_targets_and_matching_database(self):
        self.database("build-native", "other.c")
        (self.root / "api.h").touch()
        with patch("shutil.which", return_value="clang-tidy"), patch.object(subprocess, "run") as run:
            for args in ([], ["--files", "api.h"], ["--files", "drivers"]):
                with self.subTest(args=args):
                    self.assertFalse(self.report("--tidy", *args)["passed"])
            run.assert_not_called()

    def test_tidy_is_an_error_when_the_requested_tool_is_unavailable(self):
        with patch("tools.rov_cli.lint.find_llvm_tool", return_value=None):
            report = self.report("--tidy", "--files", "drivers")
        self.assertEqual(report["errorCount"], 1)
        self.assertIn("executable", report["violations"][0]["message"])

    def test_tidy_fails_on_a_broken_database_without_running_any_commands(self):
        db = self.database("build-native", str(self.src))
        (db / "compile_commands.json").write_text("{", encoding="utf-8")
        with patch("shutil.which", return_value="clang-tidy"), patch.object(subprocess, "run") as run:
            report = self.report("--tidy", "--files", "drivers")
            run.assert_not_called()
        self.assertEqual(report["errorCount"], 1)
        self.assertIn("compile_commands.json", report["violations"][0]["message"])

    def test_tidy_uses_matching_database_and_honors_strict(self):
        self.database("build-native", "other.c")
        db = self.database("build/sil-debug", "../../drivers/src/fixture 1.c")
        msg = f"{self.src}:7:9: warning: diagnostic [bugprone-example]\n  7 | code\n"
        with patch("shutil.which", return_value="clang-tidy"), patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 0, msg, "")
        ) as run:
            self.assertTrue(self.report("--tidy", "--files", "drivers")["passed"])
            report = self.report("--strict", "--tidy", "--files", str(self.src))
        self.assertIn(str(db), run.call_args.args[0])
        self.assertEqual(report["warningCount"], 1)
        self.assertFalse(report["passed"])
        self.assertEqual(report["violations"][0]["line"], 7)
        self.assertEqual(report["violations"][0]["file"], "drivers/src/fixture 1.c")

    def test_tidy_handles_windows_paths_and_unrecognized_tool_errors(self):
        self.database("build-native", str(self.src))
        msg = r"C:\dev\foo bar.h:13:2: error: invalid expression [clang-diagnostic-error]"
        for error in (msg, "cannot open compile database"):
            with self.subTest(error=error), patch("shutil.which", return_value="clang-tidy"), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], 1, "", error)
            ):
                report = self.report("--tidy", "--files", str(self.src))
                self.assertEqual(report["errorCount"], 1)
                diagnostic = report["violations"][0]
                if error == msg:
                    self.assertEqual(diagnostic["line"], 13)
                    self.assertIn("foo bar.h", diagnostic["file"])
                else:
                    self.assertIn(error, diagnostic["message"])
