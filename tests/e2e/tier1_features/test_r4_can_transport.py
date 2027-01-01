"""Check the production CAN transports against a loopback peer and a mock Linux CAN bus."""

import sys
import unittest
from unittest.mock import Mock, patch

from tools.rov_can import protocol, transport as rov_can
from tests.e2e.e2e_context import (
    CAN_ID_EMERGENCY_BREAK,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_THRUSTER_CMD,
    SIL_MAGIC_HEADER,
    MockSilTcpServer,
    unpack_sil_can_frame,
)


class TestR4CanTransport(unittest.TestCase):
    def test_r4_can_transport_base_contract_interface(self):
        self.assertTrue(hasattr(rov_can, "CanTransport"), "CanTransport base class must exist")
        self.assertTrue(hasattr(rov_can, "SocketCanTransport"), "SocketCanTransport must exist")
        self.assertTrue(hasattr(rov_can, "SilTcpTransport"), "SilTcpTransport must exist")

    def test_r4_sil_tcp_frame_packing_contract(self):
        """Verify: 73-byte wire framing complies with ROVC header, id, len, and 64-byte buffer."""
        test_payload = b"\x01\x02\x03\x04\x05\x06\x07\x08"
        packed = protocol.pack_sil_can_frame(CAN_ID_THRUSTER_CMD, test_payload)
        self.assertEqual(len(packed), 73, "Wire packet must be exactly 73 bytes")

        magic, arb_id, length, data = unpack_sil_can_frame(packed)
        self.assertEqual(magic, SIL_MAGIC_HEADER)
        self.assertEqual(arb_id, CAN_ID_THRUSTER_CMD)
        self.assertEqual(length, len(test_payload))
        self.assertEqual(data, test_payload)

    def test_r4_can_fd_64byte_payload_boundary(self):
        """Verify: Full 64-byte CAN FD payload boundary packs and unpacks without truncation."""
        full_fd_payload = bytes(range(64))
        packed = protocol.pack_sil_can_frame(CAN_ID_NAV_TELEMETRY, full_fd_payload)
        self.assertEqual(len(packed), 73)

        magic, arb_id, length, data = unpack_sil_can_frame(packed)
        self.assertEqual(length, 64)
        self.assertEqual(data, full_fd_payload)

        # Oversized payload (>64 bytes) must be rejected
        oversized_payload = bytes(65)
        with self.assertRaises(ValueError):
            protocol.pack_sil_can_frame(CAN_ID_NAV_TELEMETRY, oversized_payload)

    def test_r4_sil_tcp_transport_socket_roundtrip(self):
        """Verify: Client can transmit CAN FD frames to SIL bridge server over TCP."""
        server = MockSilTcpServer()
        port = server.start()
        self.addCleanup(server.stop)
        with rov_can.SilTcpTransport("127.0.0.1", port) as client:
            stop = protocol.ThrusterCommand(pwm_us=[1500] * 8).pack()
            client.send_message(CAN_ID_THRUSTER_CMD, stop)
            self.assertTrue(server.wait_for_frames(1))
            self.assertEqual(server.received_frames, [(0x100, bytes(16))])

            self.assertTrue(server.send_frame_to_client(CAN_ID_EMERGENCY_BREAK, b"\xAA\x55\x01"))
            self.assertEqual(client.receive_message(1.0), (0x001, protocol.EMERGENCY_FRAME))

    def test_r4_socketcan_transport_environment_guard(self):
        bus = Mock()
        bus.Bus.side_effect = OSError("offline")
        with patch.object(sys, "platform", "linux"), patch.dict(sys.modules, {"can": bus}):
            with self.assertRaisesRegex(RuntimeError, "offline.*C542 4000000.*G474 5000000"):
                rov_can.SocketCanTransport("virtual-test")
        bus.Bus.assert_called_once_with(channel="virtual-test", interface="socketcan", fd=True)


if __name__ == "__main__":
    unittest.main()
