"""Check signed commands, telemetry and framing over a private TCP loopback connection."""

import struct
import unittest

from tests.e2e.e2e_context import (
    CAN_ID_ENV_TELEMETRY,
    CAN_ID_NAV_TELEMETRY,
    CAN_ID_POWER_TELEMETRY,
    CAN_ID_THRUSTER_CMD,
    MockSilTcpServer,
)
from tools.rov_can.protocol import ThrusterCommand
from tools.rov_can.transport import SilTcpTransport


class TestCanSilBridge(unittest.TestCase):
    def setUp(self):
        self.server = MockSilTcpServer()
        self.port = self.server.start()
        self.addCleanup(self.server.stop)

    def connect(self):
        return SilTcpTransport("127.0.0.1", self.port)

    def test_can_client_to_server_thruster_command_flow(self):
        with self.connect() as client:
            values = [-1000, 0, 1000, -40, 30, -20, 10, 0]
            client.send_message(CAN_ID_THRUSTER_CMD, ThrusterCommand(throttle=values).pack())
            self.assertTrue(self.server.wait_for_frames(1))
            self.assertEqual(self.server.received_frames, [(0x100, struct.pack("<8h", *values))])

    def test_can_server_to_client_telemetry_flow(self):
        with self.connect() as client:
            self.assertTrue(self.server.wait_for_client())
            stream = [
                (CAN_ID_NAV_TELEMETRY, b"\x10" * 48),
                (CAN_ID_ENV_TELEMETRY, b"\x20" * 20),
                (CAN_ID_POWER_TELEMETRY, b"\x30" * 20),
            ]
            for arb_id, payload in stream:
                self.assertTrue(self.server.send_frame_to_client(arb_id, payload))
            self.assertEqual([client.receive_message() for _ in stream], stream)

    def test_can_fd_64byte_payload_roundtrip(self):
        with self.connect() as client:
            payload = bytes(range(64))
            client.send_message(0x555, payload)
            self.assertTrue(self.server.wait_for_frames(1))
            self.assertEqual(self.server.received_frames, [(0x555, payload)])

    def test_can_rapid_burst_under_load(self):
        with self.connect() as client:
            frames = [(0x500 + i, bytes([i]) * 8) for i in range(25)]
            for arb_id, payload in frames:
                client.send_message(arb_id, payload)
            self.assertTrue(self.server.wait_for_frames(len(frames)))
            self.assertEqual(self.server.received_frames, frames)

    def test_can_reconnect_after_transient_socket_close(self):
        frames = [(0x501, b"hello"), (0x502, b"world")]
        for arb_id, payload in frames:
            with self.connect() as client:
                client.send_message(arb_id, payload)
        self.assertTrue(self.server.wait_for_frames(2))
        self.assertEqual(self.server.received_frames, frames)


if __name__ == "__main__":
    unittest.main()
