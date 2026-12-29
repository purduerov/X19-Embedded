"""Regression coverage for the native, loopback-only endurance check."""

from io import BytesIO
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

    def test_one_complete_cycle_against_native_firmware(self):
        require_server_executable()
        report = soak.run(0.001, seed=341)
        self.assertGreaterEqual(report["watchdog_stops"], 1)
        self.assertGreaterEqual(report["reconnections"], 1)
        self.assertTrue(report["brake_latched"])
        self.assertGreater(report["snapshots"], 250)
        for channel in ("nav", "environment", "power"):
            self.assertGreater(report[channel], 0)
