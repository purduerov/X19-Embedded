"""Exercise the host flasher against an in-memory, independently decoded CAN receiver."""

import binascii
import io
import json
import struct
import unittest
import zlib
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import mock_open, patch

from bootloader.tools import can_flash as flash


def image(size=97, node=2):
    # Match the G474 startup table and the eight-byte record before .text.
    # 480 is also a multiple of 48, so payload lengths cover chunk edges.
    vectors = [0x20020000] + [0x080041E1] * 117
    for i in (7, 8, 9, 10, 13, 101):
        vectors[i] = 0
    header = struct.pack("<118I2sBBI", *vectors, b"G4", 1, node, 480 + size)
    return header + bytes(i % 251 for i in range(size))


def reply(data, **flags):
    fields = dict(arbitration_id=0x700, data=data, is_extended_id=False, is_error_frame=False,
                  is_remote_frame=False, is_fd=True, bitrate_switch=True, dlc=len(data))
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
        for op, count in ((1, 1), (2, 2), (3, 3), (8, 4), (4, 17), (5, 18)):
            with self.subTest(op=op):
                bus = Receiver(reject=op)
                self.assertFalse(self.run_flash(bus, image()))
                self.assertEqual(len(bus.sent), count)

    def test_ignore_legacy_stale_or_wrong_replies_before_erase(self):
        valid = struct.pack("<BBBBIII", 6, 2, 2, 1, 0x01234567, 0x08004000, 592)
        bus = Receiver()
        bus.pending = [reply(b"\x06\x02"), reply(valid, is_extended_id=True), reply(valid, is_fd=False),
                       reply(valid, is_error_frame=True), reply(valid, is_remote_frame=True),
                       reply(valid, arbitration_id=0x701), reply(valid, bitrate_switch=False),
                       reply(valid, dlc=15), reply(valid, dlc=17)]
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
            (2, struct.pack("<II", 0x20020000, 0x08004009) + b"x"),
            (1, image()), ("power_slab", image()), (2, image(node=1)),
            (4, image(node=4)), ("usb_hub", image(node=4)), (True, image(node=1)),
            (2, image()[:-1]), (2, image() + b"\xff"),
        ):
            with self.subTest(target=target, size=len(raw)):
                bus = Receiver()
                self.assertFalse(self.run_flash(bus, raw, target))
                self.assertFalse(bus.closed)
                self.assertFalse(bus.sent)

    def test_invalid_vectors_and_metadata_never_open_bus(self):
        for offset, replacement in (
            (0, 0x20000C80), (0, 0x20020004), (4, 0x080041E0), (4, 0x080041D9),
            (4, 0x08004241), (8, 0), (12, 0xFFFFFFFF), (16, 0x080001E1),
            (7 * 4, 0x080041E1), (117 * 4, 0x0801FFFF),
            (472, 0), (472, 0x02023447), (476, 0xFFFFFFFF),
        ):
            raw = bytearray(image())
            struct.pack_into("<I", raw, offset, replacement)
            with self.subTest(offset=offset, value=replacement):
                bus = Receiver()
                self.assertFalse(self.run_flash(bus, bytes(raw)))
                self.assertFalse(bus.closed)

    def test_boundary_size_and_every_supported_node(self):
        for name, node in (("pi_shield", 1), ("control_board", 2), ("power_slab", 3)):
            with self.subTest(node=node):
                self.assertTrue(self.run_flash(Receiver(), image(node=node), name))
        largest = image(512 * 1024 - 0x4000 - 480)
        self.assertEqual(flash.prepare_image(largest), largest)
        with self.assertRaises(ValueError):
            flash.prepare_image(largest + b"\0")

    def test_check_only_reports_wire_values_without_python_can(self):
        raw = image()
        with (
            patch("builtins.open", mock_open(read_data=raw)),
            patch.object(flash, "can", None),
            patch.object(flash, "flash_node", side_effect=AssertionError("transfer attempted")),
            redirect_stdout(io.StringIO()) as out,
        ):
            self.assertEqual(flash.main(["--node-id", "0x02", "--check-only", "--json", "test.bin"]), 0)
        report = json.loads(out.getvalue())
        self.assertEqual(report["node"], 2)
        self.assertEqual(report["raw_bytes"], 577)
        self.assertEqual(report["wire_bytes"], 592)
        self.assertEqual(report["chunks"], 13)
        self.assertEqual(report["crc32"], zlib.crc32(raw + b"\xff" * 15))

    def test_cli_rejects_ambiguous_targets_interfaces_and_paths(self):
        for args in (
            ["image.bin", "--bin", "other.bin"], ["--bin", "one.bin", "--bin", "two.bin"],
            ["image.bin", "--node-id", "3"], ["image.bin", "--channel", "can0", "--interface", "can1"],
            ["image.bin", "--json"], ["image.bin", "--check"],
        ):
            with self.subTest(args=args), patch.object(flash, "flash_node") as program:
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
                    flash.main(["--target", "control_board", *args])
                self.assertEqual(error.exception.code, 2)
                program.assert_not_called()

    def test_failed_preflight_never_opens_an_interface_or_emits_a_report(self):
        missing = mock_open()
        missing.side_effect = FileNotFoundError("missing")
        for fail in (mock_open(read_data=image(node=3)), mock_open(read_data=image()[:-1]), missing):
            with (
                patch("builtins.open", fail),
                patch.object(flash, "can") as can,
                patch.object(flash, "flash_node") as program,
                redirect_stderr(io.StringIO()) as err,
                redirect_stdout(io.StringIO()) as out,
            ):
                self.assertEqual(flash.main(["--target", "2", "--check-only", "--bin", "file", "--json"]), 1)
                program.assert_not_called()
                can.Bus.assert_not_called()
                self.assertEqual(out.getvalue(), "")
                self.assertIn("Invalid target or firmware", err.getvalue())

    def test_explicit_transfer_dispatches_only_once(self):
        with patch.object(flash, "flash_node", return_value=True) as program:
            args = ["--channel", "test0", "--target", "pi_shield", "--bin", "image.bin"]
            self.assertEqual(flash.main(args), 0)
            program.assert_called_once_with("test0", "pi_shield", "image.bin")


if __name__ == "__main__":
    unittest.main()
