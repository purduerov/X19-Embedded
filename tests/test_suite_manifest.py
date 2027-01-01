"""Drift guard: the suites named in the SIL guide must match CTest.

Run under CTest with the native build tree already configured:
    python tests/test_suite_manifest.py [--build-dir <path>]
It fails when CTest registers a `test_*` suite that the guide omits, or when the
guide advertises a suite CTest does not know about.
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def get_build_dir() -> Path:
    parser = argparse.ArgumentParser(description="Verify CTest manifest against documentation.")
    parser.add_argument("--build-dir", default=None, help="Path to cmake build directory")
    args, remaining = parser.parse_known_args()
    sys.argv = [sys.argv[0]] + remaining

    if args.build_dir:
        return Path(args.build_dir).resolve()

    env_dir = os.environ.get("CMAKE_BINARY_DIR")
    if env_dir:
        return Path(env_dir).resolve()

    for candidate in [
        ROOT / "build" / "sil-debug",
        ROOT / "build" / "sil-release",
        ROOT / "build-native",
        Path.cwd(),
    ]:
        if (candidate / "CTestTestfile.cmake").exists():
            return candidate.resolve()
    return (ROOT / "build-native").resolve()


BUILD_DIR = get_build_dir()


def _guide_suites() -> set[str]:
    text = (ROOT / "docs" / "sil_simulation_guide.md").read_text(encoding="utf-8")
    return set(re.findall(r"`(test_\w+)`", text))


def _ctest_tests(*filters: str) -> list[dict]:
    data = subprocess.check_output(
        ["ctest", "--test-dir", str(BUILD_DIR), "--show-only=json-v1", *filters],
        text=True,
    )
    return json.loads(data)["tests"]


def _ctest_suites(*filters: str) -> set[str]:
    return {test["name"] for test in _ctest_tests(*filters)}


def _binary_names(command: list[str], build_dir: Path) -> set[str]:
    # CMake can retain the symlink used at configure time. Compare physical
    # paths on both sides, including the --build-dir argument of this script.
    root = build_dir.resolve()
    paths = (Path(arg).resolve() for arg in command if Path(arg).is_absolute())
    return {path.stem for path in paths if path != root and path.is_relative_to(root)}


class TestSuiteManifest(unittest.TestCase):
    def test_build_alias_preserves_binary_names_and_excludes_the_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            build = root / "native build"
            (build / "tests").mkdir(parents=True)
            alias = root / "linked build"
            try:
                alias.symlink_to(build, target_is_directory=True)
            except (OSError, NotImplementedError):
                # Windows accounts without symlink privileges can still
                # exercise a non-canonical build root.
                alias = build / "tests" / ".."
            command = [str(root / "python"), "script.py", "--build-dir", str(alias),
                       str(alias / "tests" / "check.exe"), str(root / "native build-old" / "unrelated")]
            self.assertEqual(_binary_names(command, build), {"check"})

    def test_build_labels_cover_the_executables_used_by_filtered_runs(self):
        for test in _ctest_tests():
            with self.subTest(test=test["name"]):
                targets = {label.removeprefix("build:") for prop in test["properties"] if prop["name"] == "LABELS"
                           for label in prop["value"] if label.startswith("build:")}
                self.assertTrue(targets, "Identify the dependency or use build:none for a script")
                # CTest omits the command for executables not yet built. A
                # full CI build can check the names, including script inputs.
                if "command" in test:
                    binaries = _binary_names(test["command"], BUILD_DIR)
                    self.assertEqual(targets, binaries or {"none"})

    def test_guide_lists_every_ctest_suite(self):
        names = {name for name in _ctest_suites() if name.startswith("test_")}
        self.assertTrue(names, f"No host tests registered in {BUILD_DIR}")
        self.assertEqual(_guide_suites(), names)

    def test_target_filters_select_each_boards_contracts(self):
        for index, node in enumerate(("pi_shield", "control_board", "power_slab"), start=1):
            with self.subTest(node=node):
                expected = {f"target_startup_node{index}", f"target_bsp_node{index}"}
                if node == "control_board":
                    expected.update(("target_startup_g474_root", "target_startup_g474_standalone"))
                self.assertEqual(_ctest_suites("-L", "^target$", "-L", f"^node:{node}$", "-L", "^suite:bsp$"),
                                 expected)

    def test_unity_cases_are_addressable_without_running_unrelated_suites(self):
        self.assertEqual(_ctest_suites("-L", "^case:.*heartbeat"), {"test_safety"})
        self.assertEqual(_ctest_suites("-L", "^case:.*beta"), {"test_rov_test_main"})
        self.assertEqual(_ctest_suites("-L", "^case:.*beta", "-L", "^suite:safety$"), set())
        self.assertEqual(_ctest_suites("-L", "^case:.*no_such_unity_case"), set())


if __name__ == "__main__":
    unittest.main()
