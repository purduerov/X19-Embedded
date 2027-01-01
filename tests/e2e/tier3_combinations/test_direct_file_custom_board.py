"""Tier 3 Cross-Feature Combinations: Direct File Execution with Custom Board Targets.

Tests pairwise interaction between direct scratch C file execution and various hardware
board targets (F411, G474, STM32C5, auto-discovered boards, profiles).
"""

from __future__ import annotations

import unittest

from tests.e2e.e2e_context import (
    VALID_SCRATCH_C,
    run_rov_cli,
    build_scratch,
    temp_scratch_file,
)


class TestDirectFileCustomBoard(unittest.TestCase):
    """Verify pairwise interactions between custom .c files and board targets."""

    def test_direct_file_with_f411_board(self):
        """Verify: Building a custom scratch C file targeting F411 produces sandbox ELF."""
        with temp_scratch_file(VALID_SCRATCH_C) as scratch:
            elf = build_scratch(scratch, "f411", "debug")
            self.assertTrue(elf.is_file(), f"Binary must exist: {elf}")
            self.assertIn("f411", elf.name.lower())

    def test_direct_file_with_g474_board(self):
        """Verify: Building a custom scratch C file targeting G474 produces sandbox ELF."""
        with temp_scratch_file(VALID_SCRATCH_C) as scratch:
            elf = build_scratch(scratch, "g474", "debug")
            self.assertTrue(elf.is_file(), f"Binary must exist: {elf}")
            self.assertIn("g474", elf.name.lower())

    def test_c542_rejects_scratch_code_instead_of_building_the_vehicle_app(self):
        with temp_scratch_file(VALID_SCRATCH_C) as scratch:
            res = run_rov_cli(["build", str(scratch), "-b", "stm32c5_mx2"])
            self.assertNotEqual(res.returncode, 0)
            self.assertIn("sandbox' is not configured for board 'stm32c5_mx2", res.stderr)
            self.assertNotIn("[SUCCESS]", res.stdout)

    def test_direct_file_with_release_profile_on_g474(self):
        """Verify: Building a scratch C file on G474 with release profile compiles."""
        with temp_scratch_file(VALID_SCRATCH_C) as scratch:
            elf = build_scratch(scratch, "g474", "release")
            self.assertTrue(elf.is_file())

    def test_positional_cli_direct_file_with_board_override(self):
        """Verify: python rov.py build <file.c> -b g474 compiles via positional CLI."""
        with temp_scratch_file(VALID_SCRATCH_C) as scratch:
            res = run_rov_cli(["build", str(scratch), "-b", "g474"])
            self.assertEqual(res.returncode, 0)
            self.assertIn("[SUCCESS]", res.stdout)


if __name__ == "__main__":
    unittest.main()
