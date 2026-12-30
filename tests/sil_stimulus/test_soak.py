"""Regression coverage for the native, loopback-only endurance check."""

import hashlib
from io import BytesIO
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from tests.sil_stimulus import soak
from tests.sil_stimulus.sil_test_support import require_server_executable
from tools.rov_can import protocol as can


def snapshot(tick, pwm=1500, brake=False, coils=0):
    data = can.SIL_OUTPUT_STATUS_STRUCT.pack(*([pwm] * 8), brake, coils, tick)
    return can.pack_sil_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, data)


class TestSoak(unittest.TestCase):
    def test_invalid_duration_does_not_start_a_simulator(self):
        with patch.object(soak, "SilServerProcess") as server:
            for value in (0, -1, float("inf"), float("nan")):
                with self.subTest(seconds=value), self.assertRaises(ValueError):
                    soak.run(value)
            server.assert_not_called()

    def test_monitor_rejects_invalid_snapshots_and_truncated_frames(self):
        for packet in (snapshot(10, 2001), snapshot(10, coils=3), snapshot(10, 1520, True),
                       snapshot(10, brake=True, coils=1), snapshot(10)[:-1]):
            with self.subTest(packet=packet), self.assertRaises(soak.SoakFailure):
                soak.Monitor().read(BytesIO(packet))

    def test_binary_swapped_during_startup_cannot_get_a_passing_receipt(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(soak, "SilServerProcess") as factory:
            executable = Path(tmp) / "server"
            executable.write_bytes(b"first build")
            server = factory.return_value
            server.port = 8765
            server.server_output.return_value = soak.listener_banner(server.port)
            server.__enter__.side_effect = lambda: executable.write_bytes(b"newer build")
            with self.assertRaisesRegex(soak.SoakFailure, "changed during startup"):
                soak.run(1, executable=executable)
            server.connect_socket.assert_not_called()
            server.__exit__.assert_called_once()

    def test_missing_or_duplicate_tick_is_an_error_and_wrap_is_valid(self):
        for tick in (10, 30):
            monitor = soak.Monitor()
            monitor.read(BytesIO(snapshot(10)))
            with self.subTest(tick=tick), self.assertRaises(soak.SoakFailure):
                monitor.read(BytesIO(snapshot(tick)))
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(0xFFFFFFFA)))
        self.assertEqual(monitor.read(BytesIO(snapshot(4))).tick, 4)

    def test_monitor_distinguishes_slew_limits_and_watchdog_release(self):
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(10, 1610)))
        monitor.read(BytesIO(snapshot(20, 1613)))
        monitor.read(BytesIO(snapshot(30)))
        with self.assertRaisesRegex(soak.SoakFailure, "throttle step"):
            monitor.read(BytesIO(snapshot(40, 1504)))

    def test_latch_cannot_clear_on_reconnect(self):
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(10, brake=True)))
        with self.assertRaisesRegex(soak.SoakFailure, "latch"):
            monitor.read(BytesIO(snapshot(40)), reconnect=True)

    def test_interlock_checks_the_first_fresh_readback_even_with_a_backlog(self):
        target = [1580] * 8
        marker = [1581] + [1580] * 7
        before = soak.Snapshot(target, False, 16, 4000)
        for coils in (0, 16):
            # Reproduce the delayed 0x0030 command. A later timeout returning
            # to neutral must never rescue a missed interlock at the marker.
            seen = iter([before] * 27 + [soak.Snapshot(marker, False, coils, 4280),
                                        soak.Snapshot([1500] * 8, False, 0, 4540)])
            with self.subTest(coils=coils):
                if coils:
                    with self.assertRaisesRegex(soak.SoakFailure, "interlock"):
                        soak.wait_for_marker(seen.__next__, marker, 0)
                else:
                    soak.wait_for_marker(seen.__next__, marker, 0)

    def test_lost_marker_cannot_pass_on_a_watchdog_stop(self):
        with self.assertRaisesRegex(soak.SoakFailure, "marker"):
            soak.wait_for_marker(lambda: soak.Snapshot([1500] * 8, False, 0, 4410), [1580] * 8, 0)

    def test_one_complete_cycle_against_native_firmware(self):
        executable = require_server_executable()
        report = soak.run(0.001, seed=341)
        self.assertEqual(report["seed"], 341)
        self.assertEqual(report["requested_seconds"], 0.001)
        self.assertGreaterEqual(report["drive_seconds"], report["requested_seconds"])
        self.assertGreater(report["elapsed_seconds"], report["drive_seconds"])
        self.assertEqual(report["server_sha256"], hashlib.sha256(executable.read_bytes()).hexdigest())
        self.assertEqual(Path(report["server"]).name, executable.name)
        self.assertGreaterEqual(report["watchdog_stops"], 1)
        self.assertGreaterEqual(report["reconnections"], 1)
        self.assertTrue(report["brake_latched"])
        self.assertGreater(report["snapshots"], 250)
        for channel in ("nav", "environment", "power"):
            self.assertGreater(report[channel], 0)
