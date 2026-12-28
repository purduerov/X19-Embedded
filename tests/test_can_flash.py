"""Exercise the host flasher against an in-memory, independently decoded CAN receiver."""

import binascii
import io
import struct
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import mock_open, patch

from bootloader.tools import can_flash as flash


def image(size=97):
    return struct.pack("<II", 0x20020000, 0x08004009) + bytes(i % 251 for i in range(size - 8))


def reply(data, **flags):
    fields = dict(arbitration_id=0x700, data=data, is_extended_id=False, is_error_frame=False,
                  is_remote_frame=False, is_fd=True)
    return SimpleNamespace(**{**fields, **flags})


class Receiver:
    def __init__(self, reject=None):
        self.reject = reject
        self.sent = []
        self.pending = []
        self.closed = False

    def send(self, msg, timeout):
        self.sent.append(msg)
        if msg.arbitration_id == 0x700:
            opcode, node, version, _, session, first, second = struct.unpack("<BBBBIII", msg.data)
        else:
            node, size, first, session, data, second = struct.unpack("<BBHI48s6xH", msg.data)
            opcode, version = 8, 2
        status = 7 if self.reject == opcode else 6
        self.pending.append(reply(struct.pack("<BBBBIII", status, node, version, opcode, session, first, second)))

    def recv(self, timeout):
        return self.pending.pop(0) if self.pending else None

    def shutdown(self):
        self.closed = True


class TestCanFlash(unittest.TestCase):
    def run_flash(self, bus, raw, target="control_board"):
        with (
            patch("builtins.open", mock_open(read_data=raw)),
            patch.object(flash, "can") as can,
            patch.object(flash.secrets, "randbits", return_value=0x01234567),
            redirect_stdout(io.StringIO()),
            redirect_stderr(io.StringIO()),
        ):
            can.Message = SimpleNamespace
            can.Bus.return_value = bus
            result = flash.flash_node("can0", target, "example.bin")
            if can.Bus.called:
                can.Bus.assert_called_once_with(channel="can0", interface="socketcan", fd=True)
                self.assertTrue(bus.closed)
            return result

    def test_flash_round_trip_and_exact_crc_for_partial_writes(self):
        for size in (16, 47, 48, 49, 60, 64, 96, 97):
            with self.subTest(size=size):
                bus = Receiver()
                raw = image(size)
                self.assertTrue(self.run_flash(bus, raw, "0x02"))
                padded = raw + b"\xff" * (-len(raw) % 16)
                self.assertEqual([msg.data[0] for msg in bus.sent if msg.arbitration_id == 0x700],
                                 [1, 2, 3, 4, 5])
                for msg in bus.sent:
                    self.assertTrue(msg.is_fd and msg.bitrate_switch)
                    self.assertFalse(msg.is_extended_id)
                    self.assertEqual(int.from_bytes(msg.data[4:8], "little"), 0x01234567)
                    if msg.arbitration_id == 0x700:
                        op, node, version, reserved, _, a, b = struct.unpack("<BBBBIII", msg.data)
                        self.assertEqual((node, version, reserved), (2, 2, 0))
                        if op in (1, 2):
                            self.assertEqual((a, b), (0x08004000, len(padded)))
                        if op in (3, 4):
                            self.assertEqual((a, b), (len(padded), zlib.crc32(padded)))
                flashed = bytearray()
                for index, msg in enumerate(bus.sent[3:-2]):
                    self.assertEqual(msg.arbitration_id, 0x701)
                    node, n, seq, _, chunk, crc = struct.unpack("<BBHI48s6xH", msg.data)
                    self.assertEqual((node, seq), (2, index))
                    self.assertEqual(n, min(48, len(padded) - len(flashed)))
                    self.assertIn(n, (16, 32, 48))
                    self.assertEqual(chunk[n:], b"\xff" * (48 - n))
                    self.assertEqual(crc, binascii.crc_hqx(msg.data[:62], 0xFFFF))
                    flashed.extend(chunk[:n])
                self.assertEqual(flashed, padded)

    def test_rejection_stops_at_each_stage_including_jump(self):
        for op, count in ((1, 1), (2, 2), (3, 3), (8, 4), (4, 7), (5, 8)):
            with self.subTest(op=op):
                bus = Receiver(reject=op)
                self.assertFalse(self.run_flash(bus, image()))
                self.assertEqual(len(bus.sent), count)

    def test_ignore_legacy_stale_or_wrong_replies_before_erase(self):
        valid = struct.pack("<BBBBIII", 6, 2, 2, 1, 0x01234567, 0x08004000, 112)
        bus = Receiver()
        bus.pending = [reply(b"\x06\x02"), reply(valid, is_extended_id=True), reply(valid, is_fd=False),
                       reply(valid, is_error_frame=True), reply(valid, is_remote_frame=True),
                       reply(valid, arbitration_id=0x701)]
        for position in (1, 2, 3, 4, 8, 12):
            stale = bytearray(valid)
            stale[position] ^= 1
            bus.pending.append(reply(stale))
        # Don't generate any valid response. Only a ping may leave the host.
        with patch.object(bus, "send") as send:
            self.assertFalse(self.run_flash(bus, image()))
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.args[0].data[0], 1)
            self.assertFalse(bus.pending)

    def test_duplicate_write_ack_cannot_confirm_next_chunk(self):
        bus = Receiver()
        send = bus.send

        def duplicate(msg, timeout):
            send(msg, timeout)
            if len(bus.sent) == 4:
                bus.pending.append(bus.pending[0])
            elif len(bus.sent) == 5:
                bus.pending.pop()  # lose ACK for write 1

        bus.send = duplicate
        self.assertFalse(self.run_flash(bus, image()))
        self.assertEqual(len(bus.sent), 5)

    def test_can_error_closes_bus_and_stops(self):
        for method in ("send", "recv"):
            bus = Receiver()
            with self.subTest(method=method), patch.object(bus, method, side_effect=OSError("disconnected")):
                self.assertFalse(self.run_flash(bus, image()))
                self.assertTrue(bus.closed)

    def test_invalid_targets_and_images_never_open_bus(self):
        for target, raw in (
            (0, image()), ("bad", image()), ("0x100", image()), (1, b""),
            (1, bytes(32)), (1, b"x" * (60 * 65536)),
            (1, struct.pack("<II", 0x20020000, 0x08001001) + bytes(24)),
            (1, struct.pack("<II", 0x20020000, 0x08004010) + bytes(24)),
            (1, struct.pack("<II", 0x20020000, 0x08004101) + bytes(24)),
        ):
            with self.subTest(target=target, size=len(raw)):
                bus = Receiver()
                self.assertFalse(self.run_flash(bus, raw, target))
                self.assertFalse(bus.closed)
                self.assertFalse(bus.sent)


if __name__ == "__main__":
    unittest.main()
