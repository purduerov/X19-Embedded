"""Verify the host stop request and run the firmware's native safety checks."""

import subprocess
import unittest

from tests.e2e.e2e_context import REPO_ROOT, SIL_MAGIC_HEADER, unpack_sil_can_frame
from tools.rov_can import protocol
from tools.rov_can.cli import ESTOP_FRAME


class TestSafetyEstopWorkflow(unittest.TestCase):
    def test_emergency_break_packet_framing_and_invariants(self):
        self.assertLess(protocol.CAN_ID_EMERGENCY_BREAK, protocol.CAN_ID_THRUSTER_CMD)
        packet = protocol.pack_sil_can_frame(protocol.CAN_ID_EMERGENCY_BREAK, ESTOP_FRAME)
        self.assertEqual(unpack_sil_can_frame(packet), (SIL_MAGIC_HEADER, 0x001, 3, b"\xAA\x55\x01"))

    def test_sil_safety_test_suite_passes(self):
        """Verify: Host SIL safety suite (test_safety and test_sil_safety) pass 100%."""
        cmd = [
            "ctest",
            "--test-dir",
            str(REPO_ROOT / "build-native"),
            "-L",
            "^suite:safety$",
            "--no-tests=error",
            "--output-on-failure",
        ]
        res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"Safety test suite failed: {res.stdout}")
        self.assertIn("100% tests passed", res.stdout)


if __name__ == "__main__":
    unittest.main()
