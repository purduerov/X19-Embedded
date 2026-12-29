"""Tier 1 Feature Coverage: R1 Redundant Subcommand Removal.

Tests that redundant subcommands (sandbox, scan, sync) are removed from the CLI
and properly rejected with clear error messages.
"""

from __future__ import annotations

import io
import sys
import unittest
from unittest.mock import patch

from tools.rov_cli import cli

from tests.e2e.e2e_context import run_rov_cli


class TestR1SubcommandRemoval(unittest.TestCase):
    """Verify elimination of redundant subcommands: scan, sandbox, sync."""

    def test_removed_subcommands_rejected(self):
        for name in ("sandbox", "scan", "sync"):
            for flags in ([], ["--help"]):
                with (
                    self.subTest(name=name, flags=flags),
                    patch.object(sys, "argv", ["rov", name, *flags]),
                    patch.object(sys, "stderr", new_callable=io.StringIO) as err,
                    patch("subprocess.Popen", side_effect=AssertionError("unexpected subprocess")),
                ):
                    with self.assertRaises(SystemExit) as exc:
                        cli.main()
                    self.assertEqual(exc.exception.code, 2)
                    self.assertIn("invalid choice", err.getvalue())

    def test_r1_help_command_surface_minimal(self):
        """Verify: python rov.py --help lists only the consolidated command surface."""
        res = run_rov_cli(["--help"])
        self.assertEqual(res.returncode, 0)

        # Permitted commands: run, build, flash, monitor, devices, test, generate (and check)
        for valid_cmd in ("run", "build", "flash", "monitor", "devices", "test", "generate"):
            self.assertIn(valid_cmd, res.stdout, f"Help must list consolidated command '{valid_cmd}'")

        # Removed commands must NOT appear in command choices
        help_lower = res.stdout.lower()
        self.assertNotIn("scan", help_lower.split("positional arguments:")[1].split("options:")[0])
        self.assertNotIn("sandbox", help_lower.split("positional arguments:")[1].split("options:")[0])
        self.assertNotIn("sync", help_lower.split("positional arguments:")[1].split("options:")[0])

    def test_r1_format_subcommand_present(self):
        """Verify: python rov.py format --help displays format help and exits 0."""
        res = run_rov_cli(["format", "--help"])
        self.assertEqual(res.returncode, 0)
        self.assertIn("clang-format", res.stdout)


if __name__ == "__main__":
    unittest.main()
