import io
import struct
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import tools.can_sniffer as sniffer

try:
    import can
except ModuleNotFoundError as error:
    if error.name != "can":
        raise
    can = None

requires_can = unittest.skipIf(can is None, "Install python-can to check message flags and the mocked bus.")


class TestCanSniffer(unittest.TestCase):

    def test_commands_are_not_confirmation_and_invalid_frames_are_visible(self):
        for can_id, data, expected in (
            (0x100, struct.pack("<8h", *([-1] * 8)), "T1:-1"),
            (0x100, struct.pack("<8h", *([1001] * 8)), "WARNING"),
            (0x110, b"\x01\x00", "Requested"),
            (0x110, b"\x03\x00", "WARNING"),
            (0x110, b"\x01\xfc", "reserved"),
        ):
            with self.subTest(can_id=can_id, data=data), redirect_stdout(io.StringIO()) as out:
                sniffer.decode_frame(can_id, data, 0)
                self.assertIn(expected, out.getvalue())
                self.assertNotIn("Active:", out.getvalue())

    def test_safety_requests_are_not_cutoff_confirmations(self):
        cases = (
            (0x001, "aa5501", "EMERGENCY BREAK REQUEST"),
            (0x001, "aa56", "Malformed"),
            (0x005, "ef01070000000000", "flags 0x07"),
            (0x005, "ef01", "EFUSE FAULT ALERT"),
            (0x005, "07", "unverified"),
        )
        for can_id, data, expected in cases:
            with self.subTest(payload=data), redirect_stdout(io.StringIO()) as out:
                sniffer.decode_frame(can_id, bytes.fromhex(data), 0)
                self.assertIn(expected, out.getvalue())
                self.assertNotIn("SHUTDOWN ACTIVE", out.getvalue())

    def test_format_timestamp_correctness(self):
        # Test that _format_timestamp produces expected time formatting
        ts = 1700000000.123
        expected = time.strftime("%H:%M:%S", time.localtime(ts))
        actual = sniffer._format_timestamp(ts)
        self.assertEqual(actual, expected)

    def test_format_timestamp_caching(self):
        # Test that timestamp caching reuses the string within the same second
        ts1 = 1700000005.100
        ts2 = 1700000005.900
        str1 = sniffer._format_timestamp(ts1)
        str2 = sniffer._format_timestamp(ts2)
        self.assertIs(str1, str2)

        # Test new second updates the cached string
        ts3 = 1700000006.000
        str3 = sniffer._format_timestamp(ts3)
        self.assertEqual(str3, time.strftime("%H:%M:%S", time.localtime(ts3)))

    @requires_can
    def test_decode_msg_handles_valid_messages(self):
        # Test decoding messages without exception
        msg_nav = can.Message(
            arbitration_id=sniffer.CAN_ID_NAV_TELEMETRY,
            is_extended_id=False, is_fd=True,
            data=bytes(33),
            timestamp=1700000010.500,
        )
        sniffer.decode_msg(msg_nav)

        msg_emergency = can.Message(
            arbitration_id=sniffer.CAN_ID_EMERGENCY_BREAK,
            is_extended_id=False,
            data=bytes(8),
            timestamp=1700000010.600,
        )
        sniffer.decode_msg(msg_emergency)

        buf = io.StringIO()
        msg_thr = can.Message(
            arbitration_id=sniffer.CAN_ID_THRUSTER_CMD,
            is_extended_id=False, is_fd=True,
            data=struct.pack("<8h", 0, 200, -200, 1000, -1000, 0, 0, 0),
            timestamp=1700000010.700,
        )
        with redirect_stdout(buf):
            sniffer.decode_msg(msg_thr)
        out = buf.getvalue()
        self.assertIn("T2:+200", out)
        self.assertIn("T3:-200", out)
        self.assertIn("T5:-1000", out)

    @requires_can
    def test_flagged_messages_are_diagnostics_even_when_the_bytes_match_a_stop(self):
        for flags, diagnostic in (
            ({"is_error_frame": True}, "error frame"),
            ({"is_extended_id": True}, "extended frame"),
            ({"is_remote_frame": True}, "remote request"),
        ):
            for arb_id, data in ((1, b"\xaa\x55"), (5, b"\xef\x01\xff")):
                args = {"is_extended_id": False, "arbitration_id": arb_id, "data": data, **flags}
                with self.subTest(args=args), redirect_stdout(io.StringIO()) as output:
                    sniffer.decode_msg(can.Message(**args))
                    text = output.getvalue()
                    self.assertIn(diagnostic, text.lower())
                    self.assertNotIn("EMERGENCY", text)
                    self.assertNotIn("EFUSE", text)
        with redirect_stdout(io.StringIO()) as output:
            sniffer.decode_msg(can.Message(arbitration_id=1, data=b"\xaa\x55", is_extended_id=False))
            self.assertIn("EMERGENCY BREAK REQUEST", output.getvalue())


    @requires_can
    def test_can_fd_padding_preserves_nav_timestamp_and_rail_values(self):
        nav = struct.pack("<Q8fB7x", 1234567, 1, 0, 0, 0, 0, 0, 0, 12.25, 3)
        env = struct.pack("<fffBHH3x", 1000, 44, 25, 0, 5200, 2500)
        for packet, arb_id, text in (
            (nav, 0x200, "ts=1234567us"),
            (nav[:41], 0x200, "Depth=12.25m"),
            (nav[:41] + bytes([1]) + bytes(6), 0x200, "Depth=12.25m"),
            (nav[:41] + bytes([2]) + bytes(6), 0x200, "Depth=pending"),
            (nav[:41] + bytes([3]) + bytes(6), 0x200, "Depth=unavailable"),
            (nav[:40], 0x200, "Malformed"),
            (env, 0x210, "5.20V @ 2500mA"),
            (env[:17], 0x210, "5.20V @ 2500mA"),
            (env[:19], 0x210, "Malformed"),
        ):
            with self.subTest(length=len(packet)), redirect_stdout(io.StringIO()) as out:
                sniffer.decode_msg(can.Message(arbitration_id=arb_id, data=packet, is_extended_id=False, is_fd=True))
                self.assertIn(text, out.getvalue())

    def test_unavailable_imu_does_not_hide_depth_or_print_a_fallback_pose(self):
        for status, w, rate in ((0, 1, 0), (3, 0, 0), (3, 1, float("inf")), (1, float("nan"), 0)):
            data = struct.pack("<Q8fBB6x", 10, w, 0, 0, 0, rate, 0, 0, 1.25, status, 1)
            with self.subTest(data=data), redirect_stdout(io.StringIO()) as out:
                sniffer.decode_frame(0x200, data, 0)
                self.assertIn("Depth=1.25m", out.getvalue())
                self.assertIn("IMU unavailable", out.getvalue())
                self.assertNotIn("Quat=", out.getvalue())

    def test_zeroes_on_a_fault_are_not_confirmed_readings(self):
        with redirect_stdout(io.StringIO()) as out:
            sniffer.decode_frame(0x300, bytes(18) + bytes([1, 0]), 0)
            self.assertIn("Flags=0x0001", out.getvalue())
            self.assertIn("zero", out.getvalue())
            self.assertIn("missing", out.getvalue())

    def test_enclosure_distinguishes_invalid_readings_from_freezing_temperature(self):
        for p, h, t, flags, expected in (
            (0, 0, 0, 0, "BME280 unavailable"),
            (1013, float("nan"), 23, 0, "BME280 unavailable"),
            (float("inf"), 44, 21, 0, "BME280 unavailable"),
            (0, 0, 0, 4, "LEAK ALERT!"),
            (1013, 37, 0, 0, "Status=OK"),
        ):
            for padding in (0, 3):
                data = struct.pack("<3fBHH", p, h, t, flags, 5200, 300) + bytes(padding)
                with self.subTest(data=data), redirect_stdout(io.StringIO()) as out:
                    sniffer.decode_frame(0x210, data, 0)
                    self.assertIn(expected, out.getvalue())
                    if expected != "Status=OK":
                        self.assertNotIn("Status=OK", out.getvalue())
                        self.assertNotIn("Temp=", out.getvalue())
                    else:
                        self.assertIn("Temp= 0.0C", out.getvalue())

    @requires_can
    def test_open_failure_returns_nonzero_and_reports_interface(self):
        with (
            patch.object(sys, "argv", ["sniffer", "--interface", "missing"]),
            patch.object(can, "Bus", side_effect=OSError("no device")),
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(sniffer.main(), 1)
            self.assertIn("missing", err.getvalue())

    @requires_can
    def test_interrupt_closes_bus(self):
        with patch.object(sys, "argv", ["sniffer"]), patch.object(can, "Bus") as bus:
            bus.return_value.__iter__.side_effect = KeyboardInterrupt()
            self.assertEqual(sniffer.main(), 0)
            bus.return_value.shutdown.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
