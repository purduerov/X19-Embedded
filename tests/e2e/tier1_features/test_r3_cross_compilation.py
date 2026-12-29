"""Tier 1 Feature Coverage: R3 Hardware Target Cross-Compilation.

Tests that all active hardware targets (g474, f411, f446, stm32c5_mx2) cross-compile cleanly
into valid 32-bit ARM ELF binaries.
"""

from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

from tests.e2e.e2e_context import (
    REPO_ROOT,
    run_rov_cli,
)
from tools.rov_cli.config import load_config

ELF_MAGIC = b"\x7fELF"
ELF_CLASS_32 = 1
ELF_DATA_LSB = 1
EM_ARM = 40  # 0x0028


def _verify_arm_elf(path: Path) -> tuple[bool, str]:
    """Inspect file header to verify it is a valid 32-bit Little-Endian ARM ELF binary."""
    if not path.is_file():
        return False, f"File not found: {path}"
    data = path.read_bytes()
    if len(data) < 52:
        return False, f"File too small for ELF header: {len(data)} bytes"
    if data[:4] != ELF_MAGIC:
        return False, f"Missing ELF magic: {data[:4]}"
    if data[4] != ELF_CLASS_32:
        return False, f"Not 32-bit ELF (ei_class={data[4]})"
    if data[5] != ELF_DATA_LSB:
        return False, f"Not Little-Endian (ei_data={data[5]})"
    e_machine = struct.unpack("<H", data[18:20])[0]
    if e_machine != EM_ARM:
        return False, f"Machine is not ARM (e_machine={e_machine}, expected {EM_ARM})"
    return True, "Valid ARM ELF"


class TestR3CrossCompilation(unittest.TestCase):
    """Verify clean cross-compilation for all active vehicle and bench targets."""

    def _check_bench(self, board: str, node: str, profile: str = "debug") -> None:
        res = run_rov_cli(["build", "-b", board, "-p", profile])
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        binary = load_config()["nodes"][node][f"binary_{board}"]
        if profile == "release":
            binary = binary.replace("arm-m4-debug/", "arm-m4-release/")
        elf = REPO_ROOT / binary
        self.assertIn(str(elf), res.stdout.splitlines()[-1])
        valid, reason = _verify_arm_elf(elf)
        self.assertTrue(valid, f"{board} {profile} image at {elf} failed: {reason}")

    def test_r3_cross_compile_f411_produces_valid_elf(self):
        self._check_bench("f411", "pi_shield")

    def test_r3_cross_compile_f446_produces_valid_elf(self):
        self._check_bench("f446", "pi_shield")

    def test_r3_cross_compile_g474_produces_valid_elf(self):
        self._check_bench("g474", "control_board")

    def test_r3_cross_compile_stm32c5_produces_valid_elf(self):
        """Build the actual CubeMX2 vehicle project and check its declared image."""
        project = REPO_ROOT / "boards/stm32c5_mx2"
        if not all((project / p).is_dir() for p in ("arch/cmsis", "stm32c5xx_dfp", "stm32c5xx_drivers", "utilities/syscalls")):
            self.skipTest("C542 vendor packs missing. See docs/cubemx2_workflow.md")
        res = run_rov_cli(["build", "control_board", "-b", "stm32c5_mx2"], timeout=180)
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        elf_path = REPO_ROOT / load_config()["nodes"]["control_board"]["binary_stm32c5_mx2"]
        is_valid, reason = _verify_arm_elf(elf_path)
        self.assertTrue(is_valid, f"C542 image at {elf_path} failed: {reason}")

    def test_r3_cross_compile_release_profile(self):
        self._check_bench("f411", "pi_shield", "release")

    def test_r3_toolchain_prerequisites_check(self):
        res = run_rov_cli(["check", "--build-only", "--json"])
        self.assertEqual(res.returncode, 0, res.stderr + res.stdout)
        report = json.loads(res.stdout)
        self.assertTrue(report["ok"])
        self.assertEqual(report["scope"], "build")
        for tool in ("arm-none-eabi-gcc", "arm-none-eabi-nm", "cmake", "ninja", "clang++"):
            self.assertTrue(report["tools"][tool]["ok"])
        self.assertNotIn("STM32_Programmer_CLI", report["tools"])


if __name__ == "__main__":
    unittest.main()
