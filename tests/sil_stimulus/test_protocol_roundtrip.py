"""
Framing round-trip tests for the SIL stimulus harness.

These tests pin the Python view of the SIL wire format that the native
``sil_bridge_server`` speaks.  Framing is defined once in
``tools/rov_can/protocol.py``; nothing here redefines it.
"""

import io
import os
import socket
import struct
import subprocess
import tempfile
from unittest.mock import Mock, patch
import time
import unittest
from pathlib import Path

import sys

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tests.sil_stimulus.sil_test_support import (
    SilServerProcess,
    free_tcp_port,
    require_server_executable,
    send_raw_frame,
)
from tools.rov_can.protocol import (
    CAN_ID_SIL_OUTPUT_STATUS,
    CAN_ID_SOLENOID_CMD,
    CAN_ID_THRUSTER_CMD,
    SIL_PACKET_SIZE,
    SolenoidCommand,
    ThrusterCommand,
    pack_sil_can_frame,
    read_sil_frames,
    unpack_sil_can_frame,
    unpack_sil_output_status,
)
from tools.rov_can.sil import SERVER_STEM, recv_frames, server_executable

NEUTRAL_PWMS = [1500, 1500, 1500, 1500, 1500, 1500, 1500, 1500]


def _port_refuses_connections(port: int, timeout: float = 1.0) -> bool:
    """Return True when nothing is listening on ``port`` (connect is refused)."""
    try:
        probe = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    except OSError:
        return True
    probe.close()
    return False


class TestSilProtocolRoundtrip(unittest.TestCase):
    """The pure framing layer; no native binary required."""

    def test_signed_throttle_distinguishes_stop_from_the_pwm_view(self):
        self.assertEqual(ThrusterCommand(pwm_us=[1500] * 8).pack(), bytes(16))
        values = [-1000, -999, -1, 0, 1, 2, 999, 1000]
        self.assertEqual(ThrusterCommand(throttle=values).pack(), struct.pack("<8h", *values))
        for invalid in (-1001, 1001, 1500):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ThrusterCommand(throttle=[0] * 7 + [invalid]).pack()

    def test_odd_throttles_match_mock_dshot_readback_without_changing_wire_units(self):
        values = [-1000, -999, -3, -1, 0, 1, 999, 1000]
        cmd = ThrusterCommand.unpack(struct.pack("<8h", *values))
        self.assertEqual(cmd.pwm_us, [1000, 1001, 1499, 1500, 1500, 1500, 1999, 2000])
        self.assertEqual(cmd.pack(), struct.pack("<8h", *values))

    def test_invalid_pwm_must_never_saturate_to_full_throttle(self):
        self.assertEqual(ThrusterCommand(pwm_us=[1500.0] * 8).pack(), bytes(16))
        for invalid in (0, 999, 2001, 1500.5, float("inf"), float("nan"), 10 ** 400):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                ThrusterCommand(pwm_us=[1500] * 7 + [invalid]).pack()
        for invalid in (True, False, "1500", None):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                ThrusterCommand(pwm_us=[1500] * 7 + [invalid]).pack()
        with self.assertRaises(ValueError):
            ThrusterCommand(pwm_us=[1500] * 8, throttle=[1000] * 8).pack()

    def test_wire_commands_reject_invalid_types_and_inconsistent_views(self):
        for invalid in (False, 1.5, "1"):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                ThrusterCommand(throttle=[0] * 7 + [invalid]).pack()
        with self.assertRaises(ValueError):
            ThrusterCommand.unpack(struct.pack("<8h", *([1001] * 8)))
        cmd = ThrusterCommand(pwm_us=[1800] * 8)
        cmd.pwm_us[0] = 1500
        with self.assertRaises(ValueError):
            cmd.pack()

    def test_command_frame_roundtrip(self):
        payload = ThrusterCommand(
            pwm_us=[1500, 1600, 1400, 1500, 1500, 1500, 1500, 1500]
        ).pack()
        can_id, decoded = unpack_sil_can_frame(
            pack_sil_can_frame(CAN_ID_THRUSTER_CMD, payload)
        )
        self.assertEqual(can_id, CAN_ID_THRUSTER_CMD)
        self.assertEqual(
            ThrusterCommand.unpack(decoded).pwm_us,
            [1500, 1600, 1400, 1500, 1500, 1500, 1500, 1500],
        )

    def test_control_feedback_rejects_impossible_outputs_but_raw_inspection_still_works(self):
        from tools.rov_can.protocol import SIL_OUTPUT_STATUS_STRUCT, sil_tick_advanced

        def packet(pwm=1500, brake=0, coils=0):
            return SIL_OUTPUT_STATUS_STRUCT.pack(*([pwm] * 8), brake, coils, 20)

        for raw in (packet(999), packet(2001), packet(brake=2), packet(coils=1024), packet(coils=3),
                    packet(pwm=1501, brake=1), packet(brake=1, coils=1), packet() + b"extra"):
            with self.subTest(raw=raw):
                self.assertEqual(unpack_sil_output_status(raw)[3], 20)
                with self.assertRaises(ValueError):
                    unpack_sil_output_status(raw, validate=True)
        self.assertEqual(unpack_sil_output_status(packet(brake=1), validate=True), (NEUTRAL_PWMS, True, 0, 20))
        self.assertTrue(sil_tick_advanced(0xFFFFFFFA, 4))
        self.assertFalse(sil_tick_advanced(30, 30))
        with self.assertRaises(ValueError):
            sil_tick_advanced(30, 20)

    def test_output_status_roundtrip(self):
        payload = struct.pack("<8H", 1500, 1600, 1400, 1500, 1500, 1500, 1500, 1500) + struct.pack(
            "<BHI", 1, 0x0123, 4321
        )
        pwms, brake, solenoids, sim_ms = unpack_sil_output_status(payload)
        self.assertEqual(pwms, [1500, 1600, 1400, 1500, 1500, 1500, 1500, 1500])
        self.assertTrue(brake)
        self.assertEqual(solenoids, 0x0123)
        self.assertEqual(sim_ms, 4321)

    def test_solenoid_command_frame_roundtrip(self):
        payload = SolenoidCommand(solenoid_mask=0x0155).pack()
        can_id, decoded = unpack_sil_can_frame(
            pack_sil_can_frame(CAN_ID_SOLENOID_CMD, payload)
        )
        self.assertEqual(can_id, CAN_ID_SOLENOID_CMD)
        self.assertEqual(SolenoidCommand.unpack(decoded).solenoid_mask, 0x0155)

    def test_command_decoders_require_the_exact_wire_length(self):
        for codec, expected in ((ThrusterCommand, 16), (SolenoidCommand, 2)):
            for length in range(65):
                payload = bytes(length)
                with self.subTest(codec=codec, length=length):
                    if length == expected:
                        self.assertEqual(codec.unpack(payload).pack(), payload)
                    else:
                        with self.assertRaises(ValueError):
                            codec.unpack(payload)

    def test_solenoid_pack_rejects_hidden_or_conflicting_bits(self):
        for invalid in (-1, True, 0x0401, 0x10000, 3, 3 << 8):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                SolenoidCommand(invalid).pack()
        # Node 2 masks reserved receive bits, then rejects opposing coils.
        self.assertEqual(SolenoidCommand.unpack(b"\x01\xfc").solenoid_mask, 1)
        with self.assertRaises(ValueError):
            SolenoidCommand.unpack(b"\x03\xfc")

    def test_output_status_survives_sil_frame_wrapping(self):
        """The native server sends 23 status bytes inside a 73-byte SIL packet."""
        payload = struct.pack("<8H", *NEUTRAL_PWMS) + struct.pack("<BHI", 0, 0x0000, 100)
        packet = pack_sil_can_frame(CAN_ID_SIL_OUTPUT_STATUS, payload)
        self.assertEqual(len(packet), SIL_PACKET_SIZE)

        can_id, decoded = unpack_sil_can_frame(packet)
        self.assertEqual(can_id, CAN_ID_SIL_OUTPUT_STATUS)
        pwms, brake, solenoids, sim_ms = unpack_sil_output_status(decoded)
        self.assertEqual(pwms, NEUTRAL_PWMS)
        self.assertFalse(brake)
        self.assertEqual(solenoids, 0)
        self.assertEqual(sim_ms, 100)

    def test_unpack_rejects_invalid_magic(self):
        corrupted = bytearray(
            pack_sil_can_frame(CAN_ID_THRUSTER_CMD, b"\x00" * 16)
        )
        corrupted[0:4] = b"\xDE\xAD\xBE\xEF"
        with self.assertRaises(ValueError):
            unpack_sil_can_frame(bytes(corrupted))

    def test_sil_frames_require_standard_ids_and_byte_payloads(self):
        for can_id in (True, False, 1.0, "1"):
            with self.subTest(can_id=can_id), self.assertRaises(TypeError):
                pack_sil_can_frame(can_id, b"\xaa\x55")
        for can_id in (-1, 0x800, 0x1FFFFFFF):
            with self.subTest(can_id=can_id), self.assertRaises(ValueError):
                pack_sil_can_frame(can_id, b"")
        for payload in (16, "stop", [0, 1]):
            with self.subTest(payload=payload), self.assertRaises(TypeError):
                pack_sil_can_frame(1, payload)
        for can_id, payload in ((0, b""), (0x7FF, bytes(64)), (0x100, bytes(15))):
            self.assertEqual(unpack_sil_can_frame(pack_sil_can_frame(can_id, memoryview(payload))), (can_id, payload))

    def test_bad_identifier_drops_only_its_own_packet(self):
        good = pack_sil_can_frame(0x100, bytes(16))
        # A complete bad packet has a known boundary, even if its payload
        # happens to contain the start of another packet.
        bad = bytearray(pack_sil_can_frame(0, good[:64]))
        struct.pack_into("<I", bad, 4, 0x800)
        with self.assertRaises(ValueError):
            unpack_sil_can_frame(bad)
        buffer = bytearray()
        self.assertEqual(read_sil_frames(buffer, bad[:8]), [])
        self.assertEqual(read_sil_frames(buffer, bad[8:] + good), [(0x100, bytes(16))])
        self.assertFalse(buffer)


class TestFrameIoHelpers(unittest.TestCase):
    """send_raw_frame / recv_frames must survive split TCP reads."""

    def test_free_tcp_port_is_bindable(self):
        port = free_tcp_port()
        self.assertGreater(port, 0)
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", port))

    def test_recv_frames_reassembles_split_packets(self):
        """A frame straddling two recv_frames calls must survive the call boundary.

        The first write is deliberately cut mid-frame (100 bytes = one whole
        73-byte packet plus 27 bytes of the next).  A function-local buffer
        would drop those 27 bytes, so the second call could never reconstruct
        the trailing packet.
        """
        expected = [
            (CAN_ID_THRUSTER_CMD, b"\x01\x02\x03\x04"),
            (CAN_ID_SIL_OUTPUT_STATUS, b"\x05\x06\x07\x08"),
            (CAN_ID_SOLENOID_CMD, b"\x09\x0A"),
        ]
        stream = b"".join(
            pack_sil_can_frame(can_id, payload) for can_id, payload in expected
        )
        packet_size = SIL_PACKET_SIZE
        self.assertEqual(len(stream), 3 * packet_size)

        # Cut point sits 27 bytes into the second frame.
        cut = packet_size + 27
        self.assertEqual(len(stream) - cut, 119)

        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)

        left.sendall(stream[:cut])
        first_batch = recv_frames(right, 0.5)
        self.assertEqual(
            first_batch,
            expected[:1],
            "The first call must decode exactly the one complete frame and keep the "
            "27 trailing bytes buffered",
        )

        left.sendall(stream[cut:])
        second_batch = recv_frames(right, 0.5)
        self.assertEqual(
            second_batch,
            expected[1:],
            "The second call must reuse the 27 bytes held over from the first call to "
            "reconstruct the remaining frames; a per-call buffer loses them",
        )

    def test_recv_frames_returns_empty_list_on_timeout(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        self.assertEqual(recv_frames(right, 0.2), [])

    def test_recv_frames_recovers_after_invalid_magic_and_truncated_packet(self):
        left, right = socket.socketpair()
        self.addCleanup(left.close)
        self.addCleanup(right.close)
        left.sendall(b"\xDE\xAD\xBE\xEF" + b"\x00" * (SIL_PACKET_SIZE - 4))
        packet = pack_sil_can_frame(CAN_ID_THRUSTER_CMD, b"good")
        broken = bytearray(packet[:12])
        broken[8] = 65
        left.sendall(broken + packet)
        left.shutdown(socket.SHUT_WR)
        self.assertEqual(recv_frames(right, 1.0), [(CAN_ID_THRUSTER_CMD, b"good")])

    def test_stream_buffer_stays_bounded_and_retains_partial_frame(self):
        buffer = bytearray()
        packet = pack_sil_can_frame(CAN_ID_THRUSTER_CMD, b"good")
        read = read_sil_frames
        self.assertEqual(read(buffer, b"x" * 100000 + packet[:7]), [])
        self.assertEqual(buffer, packet[:7])
        self.assertEqual(read(buffer, packet[7:]), [(CAN_ID_THRUSTER_CMD, b"good")])
        self.assertFalse(buffer)
        legacy = b"C91X" + packet[4:]
        self.assertEqual(read(buffer, b"junk" * 1000 + legacy[:2]), [])
        self.assertLessEqual(len(buffer), 3)
        self.assertEqual(read(buffer, legacy[2:] + packet), [(CAN_ID_THRUSTER_CMD, b"good")] * 2)
        self.assertFalse(buffer)


class TestSilServerProcess(unittest.TestCase):
    """Exercises the real native server; skipped when the binary is unbuilt."""

    @staticmethod
    def _pump_until(sock, predicate, timeout_sec=8.0):
        deadline = time.monotonic() + timeout_sec
        collected = []
        while time.monotonic() < deadline:
            collected.extend(recv_frames(sock, 0.2))
            if predicate(collected):
                return True, collected
        return False, collected

    def test_server_discovery_respects_explicit_path(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / SERVER_STEM
            alias = Path(directory) / "nested"
            alias.mkdir()
            with patch.dict(os.environ, {"X19_SIL_SERVER": str(alias / ".." / SERVER_STEM)}):
                self.assertIsNone(server_executable())
                binary.touch()
                selected = server_executable()
                self.assertTrue(selected.is_absolute())
                self.assertNotIn("..", selected.parts)
                # Windows can expand an 8.3 TEMP directory during resolution.
                self.assertTrue(selected.samefile(binary))

    def test_server_discovery_uses_native_build_by_default(self):
        with tempfile.TemporaryDirectory() as directory:
            binary = Path(directory) / "build-native" / "tests" / SERVER_STEM
            binary.parent.mkdir(parents=True)
            binary.touch()
            with patch.dict(os.environ, {"X19_SIL_SERVER": ""}), patch(
                "tools.rov_can.sil.REPO_ROOT", Path(directory)
            ):
                self.assertEqual(server_executable(), binary)

    def test_server_discovery_includes_the_cmake_host_presets(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(
            os.environ, {"X19_SIL_SERVER": ""}
        ), patch("tools.rov_can.sil.REPO_ROOT", Path(directory)):
            for preset in ("sil-debug", "sil-release", "sil-sanitize"):
                with self.subTest(preset=preset):
                    binary = Path(directory) / "build" / preset / "tests" / SERVER_STEM
                    binary.parent.mkdir(parents=True)
                    binary.touch()
                    self.assertEqual(server_executable(), binary)
                    binary.unlink()

    def test_wrong_port_banner_cannot_confirm_server_start(self):
        from tools.rov_can.sil import launch_server

        child = Mock(stdout=io.StringIO("Listening for Dashboard / Pi Companion on 127.0.0.1:8764\n"))
        child.poll.return_value = None
        with patch("subprocess.Popen", return_value=child):
            with self.assertRaisesRegex(ConnectionError, "8765"):
                launch_server(Path("fake"), 8765)
        child.terminate.assert_called_once()
        child.wait.assert_called_once()

    def test_a_closed_child_cannot_claim_a_live_port_with_an_old_banner(self):
        from tools.rov_can.sil import launch_server

        child = Mock(stdout=io.StringIO("Listening for Dashboard / Pi Companion on 127.0.0.1:8765\n"))
        child.poll.return_value = 1
        with patch("subprocess.Popen", return_value=child):
            with self.assertRaisesRegex(ConnectionError, "8765"):
                launch_server(Path("fake"), 8765)

    def test_native_options_cannot_wrap_or_silently_skip_numeric_validation(self):
        executable = require_server_executable()
        for option, value in (("--port", "65537"), ("--port", "0"), ("--port", "80x"),
                              ("--cycles", "-1"), ("--cycles", "999999999999999999999"),
                              ("--fast-forward", "0"), ("--fast-forward", "typo"),
                              ("--unexpected", "1")):
            with self.subTest(option=option, value=value):
                # Even the old parser stays in headless mode during this check.
                result = subprocess.run(
                    [executable, option, value, "--fast-forward", "1"],
                    capture_output=True, text=True, timeout=3,
                )
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertIn(option, result.stderr)
                self.assertNotIn("Listening", result.stdout)

    def test_server_starts_streams_and_stops(self):
        executable = require_server_executable()

        with SilServerProcess(executable) as server:
            self.assertIsNotNone(server.process)
            self.assertIsNone(server.process.poll(), "SIL server must stay alive while in use")

            with server.connect_socket() as sock:
                ready, frames = self._pump_until(
                    sock,
                    lambda got: any(can_id == CAN_ID_SIL_OUTPUT_STATUS for can_id, _ in got),
                    timeout_sec=10.0,
                )
                self.assertTrue(
                    ready,
                    f"SIL server must stream CAN ID 0x{CAN_ID_SIL_OUTPUT_STATUS:03X}; saw {sorted({hex(c) for c, _ in frames})}",
                )

                statuses = [
                    payload
                    for can_id, payload in frames
                    if can_id == CAN_ID_SIL_OUTPUT_STATUS
                ]
                first = unpack_sil_output_status(statuses[0])
                self.assertEqual(len(first[0]), 8)
                self.assertTrue(all(1000 <= pwm <= 2000 for pwm in first[0]))
                self.assertGreaterEqual(first[3], 0)

                # Neutral command traffic must not disturb the stream.
                send_raw_frame(
                    sock,
                    CAN_ID_THRUSTER_CMD,
                    ThrusterCommand(pwm_us=NEUTRAL_PWMS).pack(),
                )
                send_raw_frame(
                    sock,
                    CAN_ID_SOLENOID_CMD,
                    SolenoidCommand(solenoid_mask=0x0000).pack(),
                )
                still_alive, more = self._pump_until(
                    sock,
                    lambda got: any(can_id == CAN_ID_SIL_OUTPUT_STATUS for can_id, _ in got),
                    timeout_sec=5.0,
                )
                self.assertTrue(still_alive, "Status streaming must continue after command frames")

                later = [
                    payload
                    for can_id, payload in more
                    if can_id == CAN_ID_SIL_OUTPUT_STATUS
                ]
                self.assertTrue(later)
                self.assertGreaterEqual(
                    unpack_sil_output_status(later[-1])[3],
                    first[3],
                    "Virtual simulation time must be monotonic",
                )

        self.assertIsNone(server.process, "stop() must clear the process handle")

    def test_context_manager_terminates_server_on_failure(self):
        """A raising test body must still leave no live child and no live listener.

        ``stop()`` unconditionally sets ``self.process = None``, so the handle
        being cleared proves nothing.  These assertions check the OS-level facts
        instead: the child really exited, and nothing is still serving the port.
        The post-teardown connect check is preferred over a rebind probe because
        the C server sets ``SO_REUSEADDR`` (``sil_bridge_server.c:184``), which on
        Windows lets a second ``bind()`` succeed against a still-listening stale
        server and hand ``accept()`` traffic to the first listener.
        """
        executable = require_server_executable()
        captured = SilServerProcess(executable)

        with self.assertRaises(ZeroDivisionError):
            with captured:
                proc = captured.process
                self.assertIsNotNone(proc, "start() must publish a process handle")
                # Prove the port is genuinely served while the block is alive, so
                # the refusal asserted below is a real signal, not a vacuous pass.
                self.assertFalse(
                    _port_refuses_connections(captured.port),
                    "The SIL server must be accepting connections while the with block runs",
                )
                1 / 0

        self.assertIsNone(captured.process, "stop() must clear the process handle")
        self.assertIsNotNone(
            proc.poll(),
            f"SIL server child must have exited after teardown; returncode={proc.poll()}",
        )
        self.assertTrue(
            _port_refuses_connections(captured.port),
            f"Port {captured.port} must no longer be served: a stale listener survived teardown",
        )


if __name__ == "__main__":
    unittest.main()
