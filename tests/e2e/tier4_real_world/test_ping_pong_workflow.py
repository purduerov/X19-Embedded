"""Compare time-sync frames with firmware layouts and run the native bus tests."""

import struct
import subprocess
import unittest

from tests.e2e.e2e_context import REPO_ROOT, unpack_sil_can_frame
from tools.rov_can import protocol


class TestPingPongWorkflow(unittest.TestCase):
    def test_time_sync_request_response_packet_structures(self):
        # Use distinct IDs and sequence numbers so swapping their offsets fails.
        request = protocol.TimeSyncReq(target_node_id=2, seq=7, flags=1, t1_us=500000)
        packet = protocol.pack_sil_can_frame(protocol.CAN_ID_TIME_SYNC_REQ, request.pack())
        _, can_id, length, data = unpack_sil_can_frame(packet)
        self.assertEqual((can_id, length), (0x011, 16))
        self.assertEqual(struct.unpack("<BBHIQ", data), (2, 7, 0, 1, 500000))
        self.assertEqual(protocol.TimeSyncReq.unpack(data), request)

        response = protocol.TimeSyncResp(responder_node_id=2, seq=7, status=0,
                                         t1_us=500000, t2_us=600000, t3_us=650000)
        packet = protocol.pack_sil_can_frame(protocol.CAN_ID_TIME_SYNC_RESP, response.pack())
        _, can_id, length, data = unpack_sil_can_frame(packet)
        self.assertEqual((can_id, length), (0x012, 32))
        self.assertEqual(struct.unpack("<BBHIQQQ", data), (2, 7, 0, 0, 500000, 600000, 650000))
        self.assertEqual(protocol.TimeSyncResp.unpack(data), response)

    def test_multi_node_bus_and_timesync_sil_suites_pass(self):
        """Verify: Multi-node bus integration and time-sync unit tests pass 100%."""
        for suite_name in ("test_multi_node_bus", "test_timesync"):
            cmd = [
                "ctest",
                "--test-dir",
                str(REPO_ROOT / "build-native"),
                "-R",
                f"^{suite_name}$",
                "--output-on-failure",
                "--no-tests=error",
            ]
            res = subprocess.run(cmd, cwd=REPO_ROOT, capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"Suite {suite_name} failed:\n{res.stdout}")
            self.assertIn("Passed", res.stdout)


if __name__ == "__main__":
    unittest.main()
