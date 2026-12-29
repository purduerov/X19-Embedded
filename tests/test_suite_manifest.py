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


def _ctest_suites(*filters: str) -> set[str]:
    data = subprocess.check_output(
        ["ctest", "--test-dir", str(BUILD_DIR), "--show-only=json-v1", *filters],
        text=True,
    )
    return {test["name"] for test in json.loads(data)["tests"]}


class TestSuiteManifest(unittest.TestCase):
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
