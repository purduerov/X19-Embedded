"""Exercise the offline size command without an ARM toolchain or a real firmware build."""
from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from tools.rov_cli import cli, size_audit


def measure(args, **kwargs):
    lines = ["   text    data     bss     dec     hex filename"]
    for path in args[3:]:
        lines.append(f"  23040     112    3088   26240    6680 {path}")
    return subprocess.CompletedProcess(args, 0, "\n".join(lines), "")


class SizeAuditTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "project"
        self.root.mkdir()

    def run_cli(self, *options, effect=measure, tool="arm-none-eabi-size"):
        with (
            patch.object(size_audit, "REPO_ROOT", self.root),
            patch.object(size_audit, "_find_arm_size", return_value=tool),
            patch.object(subprocess, "run", side_effect=effect) as child,
            patch.object(sys, "argv", ["rov", "size", *options]),
            redirect_stdout(io.StringIO()) as output,
            redirect_stderr(io.StringIO()) as errors,
            self.assertRaises(SystemExit) as result,
        ):
            cli.main()
        return result.exception.code, output.getvalue(), errors.getvalue(), child

    def image(self, directory, name="test.elf"):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / name).write_bytes(b"example fixture")

    def test_default_finds_standalone_and_root_outputs_with_one_measurement(self):
        vehicle = self.root / "boards/stm32c5_mx2/build/debug_GCC_STM32C542CCT6"
        self.image(vehicle, "control board.elf")
        (vehicle / "CMakeCache.txt").touch()
        self.image(self.root / "build/arm-m4-debug")
        self.image(self.root / "nodes/node2_control_board/build/Debug")
        self.image(self.root / "nodes/testing_and_rnd/Projects/build/Debug")
        self.image(self.root / "archive")  # unrelated files stay out of the report
        (vehicle / "one.su").write_text(
            f"{self.root}/a.c:1:1:a\t12\tstatic\n{self.root}/b.c:3:5:b\t96\tdynamic,bounded\n",
            encoding="utf-8",
        )
        status, out, err, child = self.run_cli("--json", "--top", "1")
        self.assertEqual((status, err), (0, ""))
        child.assert_called_once()
        data = json.loads(out)
        self.assertEqual(len(data["images"]), 4)
        image = next(row for row in data["images"] if "control board.elf" in row["path"])
        self.assertTrue(image["path"].startswith("boards/"))
        self.assertEqual((image["text"], image["data"], image["bss"]), (23040, 112, 3088))
        self.assertEqual((image["flash_bytes"], image["ram_bytes"]), (23152, 3200))
        self.assertEqual(data["stack_files"], 1)
        self.assertEqual(len(data["stack"]), 1)
        self.assertEqual(data["stack"][0]["bytes"], 96)
        self.assertEqual(data["stack"][0]["location"], "b.c:3:5:b")
        self.assertEqual(data["stack"][0]["kind"], "dynamic,bounded")
        self.assertEqual(data["stack"][0]["build"], vehicle.relative_to(self.root).as_posix())

    def test_explicit_external_directory_is_scoped_and_readable(self):
        external = self.root.parent / "outside build"
        self.image(external, "out of tree.elf")
        self.image(self.root / "build", "not included.elf")
        code, out, err, _ = self.run_cli("--build-dir", str(external))
        self.assertEqual((code, err), (0, ""))
        self.assertIn("out of tree.elf", out)
        self.assertNotIn("not included", out)
        self.assertIn("23152", out)

    def test_missing_directory_or_library_only_tree_fails_without_subprocess(self):
        (self.root / "build").mkdir()
        (self.root / "build/only.a").write_bytes(b"archive")
        for path in ("build", "absent", str(self.root.parent / "missing")):
            with self.subTest(path=path):
                code, out, err, child = self.run_cli("--build-dir", path)
                self.assertNotEqual(code, 0)
                self.assertIn("build control_board -b stm32c5_mx2", err)
                self.assertNotIn("Traceback", out + err)
                child.assert_not_called()

    def test_missing_tool_bad_elf_and_incomplete_result_do_not_report_success(self):
        self.image(self.root / "build")
        self.image(self.root / "build", "other.elf")
        for tool, effect, reason in (
            (None, measure, "arm-none-eabi-size"),
            ("tool", lambda *a, **k: subprocess.CompletedProcess([], 1, "", "bad ELF"), "bad ELF"),
            ("tool", lambda *a, **k: measure(a[0][:-1]), "2"),
            ("tool", OSError("tool unavailable"), "tool unavailable"),
        ):
            with self.subTest(reason=reason):
                code, out, _, _ = self.run_cli("--json", tool=tool, effect=effect)
                self.assertNotEqual(code, 0)
                self.assertIn(reason, json.loads(out)["error"])

    def test_invalid_stack_record_fails_unless_stack_reading_is_disabled(self):
        self.image(self.root / "build")
        (self.root / "build/broken.su").write_text("malformed\n", encoding="utf-8")
        status, _, err, _ = self.run_cli()
        self.assertNotEqual(status, 0)
        self.assertIn("broken.su", err)
        status, out, _, _ = self.run_cli("--json", "--top", "0")
        self.assertEqual(status, 0)
        self.assertEqual(json.loads(out)["stack"], [])
        status, _, _, child = self.run_cli("--top", "-1")
        self.assertNotEqual(status, 0)
        child.assert_not_called()


if __name__ == "__main__":
    unittest.main()
