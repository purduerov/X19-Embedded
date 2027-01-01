"""Regression coverage for the native, loopback-only endurance check."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
from io import BytesIO, StringIO
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from tests.sil_stimulus import soak
from tests.sil_stimulus.sil_test_support import require_server_executable
from tools.rov_can import protocol as can


def snapshot(tick, pwm=1500, brake=False, coils=0):
    data = can.SIL_OUTPUT_STATUS_STRUCT.pack(*([pwm] * 8), brake, coils, tick)
    return can.pack_sil_can_frame(can.CAN_ID_SIL_OUTPUT_STATUS, data)


def power(currents=(400,) * 4, *, tether_ma=670, flags=0, logic_mv=5200, temp=250):
    return struct.pack("<8HhH", 48000, tether_ma, logic_mv, 2500, *currents, temp, flags)


def navigation(tick, *, depth_status=1, depth=0, q_w=1, imu=3):
    return struct.pack("<Q8fBB6x", tick * 1000, q_w, 0, 0, 0, 0, 0, 0, depth, imu, depth_status)


def advance_idle(monitor, tick, brake=False):
    for now in range(monitor.last.tick + 10, tick + 1, 10):
        nav = can.pack_sil_can_frame(can.CAN_ID_NAV_TELEMETRY, navigation(now - 10))
        monitor.read(BytesIO(nav + snapshot(now, brake=brake and now == tick)))


class TestSoak(unittest.TestCase):
    def test_power_checks_load_sequence_tether_balance_and_latched_stop(self):
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(100)))
        monitor._telemetry(can.CAN_ID_POWER_TELEMETRY, power((0,) * 4, tether_ma=271))
        advance_idle(monitor, 650)
        monitor._telemetry(can.CAN_ID_POWER_TELEMETRY, power((400, 0, 0, 0), tether_ma=371))
        advance_idle(monitor, 1150)
        monitor._telemetry(can.CAN_ID_POWER_TELEMETRY, power())
        monitor.read(BytesIO(snapshot(1160, brake=True)))
        monitor._telemetry(can.CAN_ID_POWER_TELEMETRY, power((0,) * 4, tether_ma=271, flags=1))
        self.assertEqual(monitor.counts["power"], 4)
        self.assertEqual(monitor.counts["power_ready"], 1)
        self.assertEqual(monitor.counts["power_stopped"], 1)

    def test_a_decodable_but_inconsistent_slab_report_fails_the_soak(self):
        for tick, brake, payload in (
            (100, False, power()),
            (650, False, power((0, 400, 0, 0), tether_ma=371)),
            (1100, False, power((0,) * 4, tether_ma=271)),
            (1100, False, power(tether_ma=300)),
            (1100, False, power(flags=1)),
            (1100, False, power(logic_mv=0)),
            (1100, False, power(temp=0)),
            (1100, False, power() + b"extra"),
            (1100, True, power(flags=1)),
            (1100, True, power((0,) * 4, tether_ma=271)),
        ):
            monitor = soak.Monitor()
            monitor.read(BytesIO(snapshot(10)))
            advance_idle(monitor, tick, brake)
            with self.subTest(tick=tick, brake=brake, payload=payload), self.assertRaises(soak.SoakFailure):
                monitor._telemetry(can.CAN_ID_POWER_TELEMETRY, payload)

    def test_navigation_health_and_time_follow_the_snapshot_across_wrap(self):
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(0xFFFFFFFA)))
        monitor._telemetry(can.CAN_ID_NAV_TELEMETRY, navigation(0xFFFFFFFA, depth_status=2))
        monitor.read(BytesIO(snapshot(4)))
        monitor._telemetry(can.CAN_ID_NAV_TELEMETRY, navigation(0x100000004))
        monitor.read(BytesIO(snapshot(14)))
        for payload in (
            navigation(0x100000004), navigation(14), navigation(0x10000000E, imu=0),
            navigation(0x10000000E, depth_status=2), navigation(0x10000000E, depth_status=3),
            navigation(0x10000000E, depth=-1), navigation(0x10000000E, q_w=0),
        ):
            with self.subTest(payload=payload), self.assertRaises(soak.SoakFailure):
                monitor._telemetry(can.CAN_ID_NAV_TELEMETRY, payload)

    def test_enclosure_needs_a_live_rail_and_a_valid_hold_state(self):
        monitor = soak.Monitor()
        monitor.read(BytesIO(snapshot(50)))
        for mv, state in ((0, 0), (5200, 4), (5200, 5), (5200, 255)):
            packet = struct.pack("<3fBHHB2x", 1013.25, 35, 20, 0, mv, 2500, state)
            with self.subTest(mv=mv, state=state), self.assertRaises(soak.SoakFailure):
                monitor._telemetry(can.CAN_ID_ENV_TELEMETRY, packet)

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
            log = StringIO()
            with redirect_stderr(log), self.assertRaisesRegex(soak.SoakFailure, "changed during startup"):
                soak.run(1, executable=executable)
            self.assertNotIn("soak_started", log.getvalue())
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

    def test_failure_records_host_gap_without_hiding_the_bad_tick_or_passing(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(soak, "SilServerProcess") as factory:
            executable = Path(folder) / "server"
            executable.write_bytes(b"fake server")
            server = factory.return_value
            server.port = 8790
            server.server_output.return_value = soak.listener_banner(server.port)
            stream = BytesIO(snapshot(100) + snapshot(110) + snapshot(120, 1510, coils=2))
            server.connect_socket.return_value.__enter__.return_value.makefile.return_value = stream
            result, log = StringIO(), StringIO()
            with redirect_stdout(result), redirect_stderr(log), patch.object(
                soak.time, "time_ns", side_effect=[0, 10_000_000, 410_000_000]
            ):
                code = soak.print_report(1, 341, executable=executable)
            self.assertEqual(code, 1)
            self.assertEqual(result.getvalue(), "")
            events = [json.loads(line) for line in log.getvalue().splitlines() if line.startswith("{")]
            self.assertEqual([event["event"] for event in events], ["soak_started", "soak_failed"])
            failed = events[-1]
            self.assertEqual(failed["max_wall_gap_ms"], 400)
            self.assertEqual(failed["gap_after_tick_ms"], 110)
            self.assertEqual(failed["snapshots"], 2)
            self.assertEqual(failed["watchdog_stops"], 0)
            self.assertEqual(failed["seed"], 341)
            self.assertEqual(failed["server_sha256"], events[0]["server_sha256"])
            self.assertIn("Excessive throttle step", failed["error"])
            self.assertIn("tick=120", failed["error"])
            self.assertIn("Simulation failed:", log.getvalue())

    def test_one_complete_cycle_against_native_firmware(self):
        executable = require_server_executable()
        result, log = StringIO(), StringIO()
        with redirect_stdout(result), redirect_stderr(log), patch.object(soak, "REPORT_INTERVAL_S", 0):
            code = soak.print_report(0.001, 341)
        self.assertEqual(code, 0, log.getvalue())
        report = json.loads(result.getvalue())
        started, *progress = map(json.loads, log.getvalue().splitlines())
        self.assertEqual(started.pop("event"), "soak_started")
        self.assertEqual(set(started), {"server", "server_sha256", "started_utc", "seed", "requested_seconds"})
        self.assertEqual(started, {key: report[key] for key in started})
        self.assertTrue(progress)
        self.assertEqual(progress[-1]["event"], "soak_progress")
        self.assertEqual(progress[-1]["watchdog_stops"], report["watchdog_stops"])
        self.assertLess(progress[-1]["simulated_ms"], report["simulated_ms"])
        self.assertLess(progress[-1]["snapshots"], report["snapshots"])
        self.assertEqual(report["seed"], 341)
        self.assertEqual(report["requested_seconds"], 0.001)
        self.assertGreaterEqual(report["drive_seconds"], report["requested_seconds"])
        self.assertGreater(report["elapsed_seconds"], report["drive_seconds"])
        self.assertEqual(report["server_sha256"], hashlib.sha256(executable.read_bytes()).hexdigest())
        self.assertEqual(Path(report["server"]).name, executable.name)
        self.assertGreaterEqual(report["watchdog_stops"], 1)
        self.assertGreaterEqual(report["reconnections"], 1)
        self.assertTrue(report["brake_latched"])
        self.assertGreater(report["power_ready"], 0)
        self.assertGreater(report["power_stopped"], 0)
        self.assertGreater(report["snapshots"], 250)
        self.assertGreater(report["max_wall_gap_ms"], 0)
        self.assertIsInstance(report["gap_after_tick_ms"], int)
        for channel in ("nav", "environment", "power"):
            self.assertGreater(report[channel], 0)
