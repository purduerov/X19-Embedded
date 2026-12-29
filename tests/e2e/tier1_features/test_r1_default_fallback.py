"""Tier 1 Feature Coverage: R1 Default Fallback Execution.

Tests that omitting target arguments defaults cleanly to the configured or
connected hardware target board and node according to workspace rules.
"""

from __future__ import annotations

import unittest

from tests.e2e.e2e_context import check_device_dispatch, run_rov_cli


class TestR1DefaultFallback(unittest.TestCase):
    """Verify default target fallback when positional arguments are omitted."""

    def test_r1_target_resolver_none_contract(self):
        """Contract: resolve_target(None, None, config) returns configured defaults."""
        from tools.rov_cli.config import load_config, resolve_target
        cfg = load_config()

        expected_node = cfg.get("workspace", {}).get("default_node", "pi_shield")
        expected_board = cfg.get("workspace", {}).get("default_board", "f411")

        node, board, file_path = resolve_target(None, None, cfg)
        self.assertEqual(node, expected_node, "Omitted target must resolve to workspace default_node")
        self.assertEqual(board, expected_board, "Omitted board must resolve to workspace default_board")
        self.assertIsNone(file_path, "Default target must not produce a custom file path")

    def test_r1_target_resolver_g474_board_infers_control_board(self):
        """Contract: resolve_target(None, 'g474', config) infers node 'control_board'."""
        from tools.rov_cli.config import load_config, resolve_target
        cfg = load_config()

        node, board, file_path = resolve_target(None, "g474", cfg)
        self.assertEqual(node, "control_board", "G474 board must infer control_board node")
        self.assertEqual(board, "g474")
        self.assertIsNone(file_path)

    def test_r1_target_resolver_f411_board_infers_pi_shield(self):
        """Contract: resolve_target(None, 'f411', config) infers node 'pi_shield'."""
        from tools.rov_cli.config import load_config, resolve_target
        cfg = load_config()

        node, board, file_path = resolve_target(None, "f411", cfg)
        self.assertEqual(node, "pi_shield", "F411 board must infer pi_shield node")
        self.assertEqual(board, "f411")
        self.assertIsNone(file_path)

    def test_r1_default_build_without_arguments(self):
        """Verify: python rov.py build with no arguments executes cleanly."""
        res = run_rov_cli(["build"])
        self.assertEqual(res.returncode, 0, f"Default build failed: {res.stderr}\n{res.stdout}")
        self.assertIn("[SUCCESS]", res.stdout)

    def test_r1_default_run_without_arguments_attempts_flash(self):
        """Verify: python rov.py run with no arguments defaults cleanly."""
        check_device_dispatch(["run", "-t", "0.1"], "control_board", "g474", timeout=0.1)


if __name__ == "__main__":
    unittest.main()
