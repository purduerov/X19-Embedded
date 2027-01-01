"""Exercise the built Pi gateway against private loopback listeners only."""

import os
import socket
import struct
import subprocess
import unittest

from tests.sil_stimulus.sil_test_support import SilServerProcess, require_server_executable
from tools.rov_can import protocol as can
from tools.rov_can.sil import recv_frames


class TestGateway(unittest.TestCase):
    THRUST = ("--thrust", "0.5", "0", "0", "0", "0", "0")
    NEUTRAL = (can.CAN_ID_THRUSTER_CMD, can.ThrusterCommand(throttle=[0] * 8).pack())
    FORWARD = (can.CAN_ID_THRUSTER_CMD, can.ThrusterCommand(throttle=[500] * 4 + [0] * 4).pack())

    @classmethod
    def setUpClass(cls):
        cls.server = require_server_executable()
        cls.gateway = cls.server.parents[1] / "tools/pi_gateway" / ("pi_gateway.exe" if os.name == "nt" else "pi_gateway")
        if not cls.gateway.is_file():
            raise unittest.SkipTest("Build the companion pi_gateway with python rov.py test --python-sil gateway")

    def setUp(self):
        self.listener = socket.socket()
        self.addCleanup(self.listener.close)
        self.listener.bind(("127.0.0.1", 0))
        self.listener.settimeout(2)
        self.port = self.listener.getsockname()[1]

    def _run(self, *args, port=None):
        return subprocess.run(
            [self.gateway, "--sil", f"127.0.0.1:{self.port if port is None else port}", *args],
            text=True, capture_output=True, timeout=8, check=False,
        )

    def _capture(self, *args):
        # These finite runs fit in the TCP send buffer even if the child exits
        # before the parent is scheduled. Read to EOF and require complete frames.
        self.listener.listen()
        result = self._run(*args)
        self.assertEqual(result.returncode, 0, result.stderr)
        conn, _ = self.listener.accept()
        data = bytearray()
        with conn:
            conn.settimeout(2)
            while chunk := conn.recv(4096):
                data.extend(chunk)
        self.assertEqual(len(data) % can.SIL_PACKET_SIZE, 0)
        return [can.unpack_sil_can_frame(data[i:i + can.SIL_PACKET_SIZE])
                for i in range(0, len(data), can.SIL_PACKET_SIZE)]

    def test_estop_submits_one_dbc_frame_on_its_own_connection(self):
        self.assertEqual(self._capture("--estop"),
                         [(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME.ljust(8, b"\0"))])

    def test_estop_latches_the_simulated_brake_before_the_next_observer(self):
        with SilServerProcess(self.server) as engine:
            result = self._run("--estop", port=engine.port)
            self.assertEqual(result.returncode, 0, result.stderr)
            with engine.connect_socket() as observer:
                snapshots = [can.unpack_sil_output_status(data)
                             for msg, data in recv_frames(observer, 0.5) if msg == can.CAN_ID_SIL_OUTPUT_STATUS]
            self.assertTrue(snapshots)
            self.assertTrue(snapshots[-1][1], "No simulated brake latch after --estop")

    def test_replacement_preserves_stops_queued_by_previous_client(self):
        ordinary = can.pack_sil_can_frame(*self.FORWARD)
        emergency = can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME)
        fault = can.pack_sil_can_frame(can.CAN_ID_EFUSE_FAULT_ALERT, can.EFUSE_SIGNATURE)
        cases = (
            ("one packet", b"", emergency),
            ("split fault", fault[:20], fault[20:]),
            ("behind commands", b"", ordinary * 5 + emergency),
            ("past the handoff budget", b"", ordinary * 64 + emergency),
        )
        for name, prefix, tail in cases:
            with self.subTest(name=name), SilServerProcess(self.server) as engine:
                with engine.connect_socket() as previous:
                    previous.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                    if prefix:
                        previous.sendall(prefix)
                    # The first snapshot proves the old connection was accepted.
                    # Replace it immediately after writing, without a grace period.
                    self.assertTrue(previous.recv(1))
                    previous.sendall(tail)
                    with engine.connect_socket() as observer:
                        snapshots = [can.unpack_sil_output_status(data, validate=True)
                                     for mid, data in recv_frames(observer, 0.25)
                                     if mid == can.CAN_ID_SIL_OUTPUT_STATUS]
                self.assertTrue(snapshots, engine.failure_report())
                self.assertTrue(snapshots[0][1], engine.failure_report())

    def test_replacement_does_not_join_partial_packets_across_clients(self):
        emergency = can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME)
        with SilServerProcess(self.server) as engine, engine.connect_socket() as previous:
            previous.sendall(emergency[:20])
            self.assertTrue(previous.recv(1))
            with engine.connect_socket() as observer:
                observer.sendall(emergency[20:])
                snapshots = [can.unpack_sil_output_status(data, validate=True)
                             for mid, data in recv_frames(observer, 0.25) if mid == can.CAN_ID_SIL_OUTPUT_STATUS]
            self.assertTrue(snapshots, engine.failure_report())
            self.assertFalse(any(snapshot[1] for snapshot in snapshots), engine.failure_report())

    def test_unavailable_endpoint_fails_for_stop_and_monitor(self):
        # The port is reserved by this test but never listens.
        for args in (("--estop",), ("--cycles", "1")):
            with self.subTest(args=args):
                result = self._run(*args)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn("submitted", (result.stdout + result.stderr).lower())

    def test_idle_observer_never_feeds_the_watchdog(self):
        self.assertEqual(self._capture("--cycles", "3"), [])

    def test_verbose_output_distinguishes_missing_sensors_from_stationary_readings(self):
        frames = [
            can.pack_sil_can_frame(0x200, struct.pack("<Q8fBB6x", 100, w, 0, 0, 0, rate, 0, 0, 2.5, imu, 1))
            for w, rate, imu in ((1, 0, 0), (0, 0, 3), (1, float("inf"), 3), (1, 0, 3))
        ]
        frames.append(can.pack_sil_can_frame(0x210, bytes(12) + bytes([2]) + bytes(7)))
        frames.append(can.pack_sil_can_frame(0x300, bytes(18) + bytes([1, 0])))
        self.listener.listen()
        with subprocess.Popen([self.gateway, "--sil", f"127.0.0.1:{self.port}", "--verbose",
                               "--cycles", "20", "--rate", "20"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            conn, _ = self.listener.accept()
            with conn:
                conn.sendall(b"".join(frames))
                out, err = process.communicate(timeout=4)
            self.assertEqual(process.returncode, 0, out + err)
        self.assertEqual(out.count("2.50m"), 4, out)
        self.assertEqual(out.count("IMU unavailable"), 3, out)
        self.assertEqual(out.count("Quat:"), 1, out)
        self.assertIn("BME280 unavailable", out)
        self.assertIn("Leak: 0x02", out)
        self.assertIn("Flags: 0x0001", out)
        self.assertIn("zero", out)
        self.assertIn("missing", out)

    def test_early_exit_releases_exactly_once(self):
        self.assertEqual(self._capture("--cycles", "1", *self.THRUST), [self.FORWARD, self.NEUTRAL])

    def test_expired_sample_releases_once_then_stays_quiet(self):
        frames = self._capture("--cycles", "24", "--rate", "50", *self.THRUST)
        self.assertGreaterEqual(len(frames), 2)
        self.assertEqual(frames[-1], self.NEUTRAL)
        self.assertTrue(all(frame == self.FORWARD for frame in frames[:-1]))
        self.assertLess(len(frames), 24)

    def test_fast_monitor_does_not_queue_motion_ahead_of_release(self):
        frames = self._capture("--cycles", "320", "--rate", "1000", *self.THRUST)
        self.assertGreaterEqual(len(frames), 2)
        self.assertTrue(all(frame == self.FORWARD for frame in frames[:-1]))
        self.assertEqual(frames[-1], self.NEUTRAL)
        # At most 13 sends at 50 Hz within 250 ms, plus one release.
        self.assertLessEqual(len(frames), 14)

    def test_explicit_neutral_does_not_become_a_heartbeat(self):
        self.assertEqual(self._capture("--cycles", "4", "--thrust", *(["0"] * 6)), [self.NEUTRAL])

    def _inject_after_first_command(self, payload, *, release_only=False):
        self.listener.listen()
        with subprocess.Popen([self.gateway, "--sil", f"127.0.0.1:{self.port}", "--cycles", "7",
                               "--rate", "12", *self.THRUST],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            conn, _ = self.listener.accept()
            with conn, conn.makefile("rb") as stream:
                conn.settimeout(4)
                first = stream.read(can.SIL_PACKET_SIZE)
                self.assertEqual(can.unpack_sil_can_frame(first), self.FORWARD)
                conn.sendall(payload)
                data = stream.read()
                self.assertEqual(len(data) % can.SIL_PACKET_SIZE, 0)
                frames = [can.unpack_sil_can_frame(data[i:i + can.SIL_PACKET_SIZE])
                          for i in range(0, len(data), can.SIL_PACKET_SIZE)]
            out, err = process.communicate(timeout=4)
            self.assertEqual(process.returncode, 0, out + err)
            self.assertTrue(frames)
            self.assertEqual(frames[-1], self.NEUTRAL)
            self.assertTrue(all(frame == self.FORWARD for frame in frames[:-1]))
            if release_only:
                self.assertEqual(frames, [self.NEUTRAL])
        self.assertNotIn("DISARMED", err)
        return err

    def test_emergency_request_inhibits_the_gateway(self):
        frame = can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME)
        self.assertIn("emergency stop request", self._inject_after_first_command(frame, release_only=True))

    def test_stop_behind_a_full_receive_batch_blocks_refresh(self):
        batch = can.pack_sil_can_frame(can.CAN_ID_ENV_TELEMETRY, b"") * 32
        stop = can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME)
        err = self._inject_after_first_command(batch + stop, release_only=True)
        self.assertIn("emergency stop request", err)

    def test_incomplete_packet_blocks_refresh_until_release(self):
        stop = can.pack_sil_can_frame(can.CAN_ID_EMERGENCY_BREAK, can.EMERGENCY_FRAME)
        err = self._inject_after_first_command(stop[:40], release_only=True)
        self.assertNotIn("emergency stop request", err)

    def test_fault_after_noise_and_bad_lengths_is_still_read(self):
        # An invalid length must not be truncated into an apparently valid stop.
        invalid = struct.pack(can.SIL_PACKET_FMT, can.SIL_MAGIC_HEADER, can.CAN_ID_EMERGENCY_BREAK,
                              65, can.EMERGENCY_FRAME)
        legacy = struct.pack(can.SIL_PACKET_FMT, can.SIL_MAGIC_HEADER_LEGACY, can.CAN_ID_EFUSE_FAULT_ALERT,
                             2, can.EFUSE_SIGNATURE)
        err = self._inject_after_first_command(b"noise" + invalid + legacy)
        self.assertNotIn("emergency stop request", err)
        self.assertIn("eFuse fault", err)

    def test_short_or_wrong_signatures_do_not_inhibit_the_gateway(self):
        payload = b"".join(can.pack_sil_can_frame(can_id, data)
                           for can_id, signature in can.SAFETY_SIGNATURES.items()
                           for data in (b"", signature[:1], b"\0\0"))
        self.assertNotIn("inhibited", self._inject_after_first_command(payload))

    def test_eof_ends_the_gateway_with_an_error(self):
        self.listener.listen()
        with subprocess.Popen([self.gateway, "--sil", f"127.0.0.1:{self.port}", "--cycles", "25"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as process:
            conn, _ = self.listener.accept()
            conn.close()
            out, err = process.communicate(timeout=5)
            self.assertEqual(process.returncode, 1, out + err)
            self.assertNotIn("Sent neutral", out)

    def test_bad_arguments_do_not_open_the_transport(self):
        self.listener.listen()
        for args in (
            ("--unknown",), ("--estop", *self.THRUST), ("--sil",), ("--sil", ""),
            ("--sil", f"127.0.0.1:{self.port}"), ("--cycles", "1xx"), ("--cycles", "-1"),
            ("--cycles", "4294967296"), ("--rate", "nan"), ("--rate", "inf"),
            ("--rate", "0"), ("--rate", "1hz"), ("--thrust", "1"),
            *(("--thrust", x, "0", "0", "0", "0", "0") for x in ("nan", "inf", "0.2x", "1.1", "-1.1")),
        ):
            with self.subTest(args=args):
                result = self._run(*args)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        for port in ("", "0", "-1", "1foo", self.port + 65536):
            with self.subTest(port=port):
                result = self._run("--estop", port=port)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.listener.setblocking(False)
        with self.assertRaises(BlockingIOError):
            self.listener.accept()
