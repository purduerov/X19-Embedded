"""Process-level checks for the CAN stimulus entry point without a real transport."""

import os
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "can_stimulus.py"


def run_cli(*args, cwd=ROOT, as_module=False):
    entry = ["-m", "tools.can_stimulus"] if as_module else [str(SCRIPT)]
    return subprocess.run(
        [sys.executable, *entry, *args],
        cwd=cwd,
        env={**os.environ, "X19_SIL_SERVER": str(ROOT / "no-such-sil-bridge-server")},
        capture_output=True,
        text=True,
        timeout=10,
    )


class TestStimulusCLI(unittest.TestCase):
    def test_help_from_an_unrelated_directory_matches_module_entry(self):
        with tempfile.TemporaryDirectory() as cwd:
            script = run_cli("--help", cwd=cwd)
        module = run_cli("--help", as_module=True)
        self.assertEqual(script.returncode, 0, script.stderr)
        self.assertEqual(module.returncode, 0, module.stderr)
        self.assertEqual(script.stdout, module.stdout)
        self.assertIn("usage: can_stimulus.py", script.stdout)
        for flag in ("--node2-thruster", "--node2-depth", "--auto", "--attach-existing"):
            self.assertIn(flag, script.stdout)

    def test_usage_errors_exit_two_before_opening_transport(self):
        for args in ((), ("--unknown",), ("--node2-thruster", "1"), ("--node2-solenoid", "zzz"),
                     ("--sniff", "inf"), ("--sniff", "nan"), ("--sniff", "-1"),
                     ("--node2-depth", "1e400"), ("--node2-depth", "nan"), ("--node2-depth", "-1"),
                     ("--port", "0", "--node1-env"), ("--port", "65536", "--node1-env")):
            with self.subTest(args=args):
                result = run_cli(*args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertNotIn("X19 CAN stimulus", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_auto_refuses_unowned_simulation_or_hardware(self):
        for args in (("--attach-existing",), ("--mode", "can"), ("--mode", "uart")):
            with self.subTest(args=args):
                result = run_cli("--auto", *args)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("[FAIL]", result.stdout)
                self.assertNotIn("X19 CAN stimulus", result.stdout)

    def test_hex_mask_parses_and_closed_transport_exits_one(self):
        with tempfile.TemporaryDirectory() as directory:
            # A bound loopback port excludes any existing simulator and refuses connections.
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                result = run_cli("--node2-solenoid", "0x0001", "--port", str(sock.getsockname()[1]), cwd=directory)
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertIn("X19 CAN stimulus", result.stdout)
        self.assertIn("[FAIL]", result.stdout)
        self.assertNotIn("[PASS]", result.stdout)

    def test_cli_does_not_depend_on_dashboard_or_test_fixtures(self):
        result = subprocess.run(
            [sys.executable, "-c", "import sys, tools.can_stimulus; "
             "assert not any('dashboard' in m or 'sil_test_support' in m for m in sys.modules)"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
