"""Offline monitor tests. Every programmer operation uses a synthetic SRAM image."""

import io
import struct
import subprocess
import sys
import tempfile
import unittest
from contextlib import contextmanager, redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from tools.rov_cli import cli, discovery, monitor

BASE = 0x20000000
CONTROL = BASE + 0x80
BUFFER = BASE + 0x1000
SIZE = 1024


def control_block(*, magic=b"SEGGER RTT", up=1, down=0, name=0x08001234, buf=BUFFER,
                  size=SIZE, write=5, read=0, flags=0):
    # The C542 port defines one 32-bit RTT up-buffer in platform_rtt.c.
    return struct.pack("<16sii6I", magic, up, down, name, buf, size, write, read, flags)


class FakeRtt:
    def __init__(self, **fields):
        self.memory = bytearray(65536)
        self.memory[BUFFER - BASE:BUFFER - BASE + 5] = b"hello"
        self.memory[BUFFER - BASE + SIZE - 3:BUFFER - BASE + SIZE] = b"hi "
        self.control(**fields)
        self.reads = []
        self.writes = []
        self.after_ring = None

    def control(self, address=CONTROL, **fields):
        offset = address - BASE
        self.memory[offset:offset + 48] = control_block(**fields)

    def read(self, program, serial, address, size, *_):
        self.reads.append((serial, address, size))
        start = address - BASE
        data = bytes(self.memory[start:start + size])
        if address == BUFFER and self.after_ring is not None:
            self.after_ring()
        return data

    def write(self, program, serial, address, value):
        self.writes.append((serial, address, value))

    @contextmanager
    def session(self, address=CONTROL, board="STM32C542CCT6"):
        with (
            patch.object(monitor, "find_stm32programmer_cli", return_value="mock"),
            patch.object(monitor, "get_stlink_probes", return_value=[{"sn": "A", "board": board}]),
            patch.object(monitor, "_find_rtt_cb_from_elf", return_value=address),
            patch.object(monitor, "_swd_read_bytes", side_effect=self.read),
            patch.object(monitor, "_swd_write_u32", side_effect=self.write),
            patch.object(monitor.subprocess, "run", side_effect=AssertionError("unexpected process")),
            patch.object(monitor.time, "sleep", side_effect=KeyboardInterrupt),
            redirect_stdout(io.StringIO()) as output,
        ):
            yield output


class TestRttMonitor(unittest.TestCase):
    def test_read_and_acknowledge_only_the_selected_ring(self):
        for address in (None, CONTROL):
            for read, expected in ((0, "hello"), (SIZE - 3, "hi hello")):
                target = FakeRtt(read=read)
                with self.subTest(address=address, read=read), target.session(address) as log:
                    monitor.open_rtt_monitor(probe_sn="A")
                    self.assertIn(expected, log.getvalue())
                    self.assertTrue(all(sn == "A" for sn, _, _ in target.reads))
                    self.assertEqual(target.writes, [("A", CONTROL + 40, 5)])

    def test_stale_elf_cannot_turn_unrelated_sram_into_an_rtt_buffer(self):
        for fields in (
            {"magic": b"OLD PROGRAM"}, {"up": 0}, {"up": 2}, {"down": 1},
            {"name": 0}, {"name": 0x08040000}, {"buf": CONTROL - 16},
            {"buf": CONTROL + 44}, {"buf": BASE - 1}, {"buf": BASE + 65536 - SIZE + 1},
            {"size": 0}, {"size": SIZE + 1}, {"size": 0xFFFFFFFF},
            {"read": SIZE}, {"write": SIZE}, {"flags": 1},
        ):
            target = FakeRtt(**fields)
            with self.subTest(fields=fields), target.session(), self.assertRaises(SystemExit):
                monitor.open_rtt_monitor()
            self.assertEqual(target.writes, [])
            self.assertTrue(all(address == CONTROL and size == 48 for _, address, size in target.reads))

    def test_reject_unaligned_or_out_of_range_control_block_before_reading(self):
        for address in (CONTROL + 1, BASE - 4, BASE + 65536 - 44):
            target = FakeRtt()
            with self.subTest(address=address), target.session(address), self.assertRaises(SystemExit):
                monitor.open_rtt_monitor()
            self.assertEqual(target.reads, [])
            self.assertEqual(target.writes, [])

    def test_different_board_model_cannot_start_a_c542_sram_scan(self):
        target = FakeRtt()
        with target.session(None, "NUCLEO-G474RE"), self.assertRaisesRegex(SystemExit, "does not match"):
            monitor.open_rtt_monitor()
        self.assertEqual(target.reads, [])
        self.assertEqual(target.writes, [])

    def test_scan_ignores_false_signatures_and_rejects_ambiguous_rings(self):
        target = FakeRtt()
        target.control(BASE, size=24)
        with target.session(None):
            monitor.open_rtt_monitor()
        self.assertEqual(target.writes, [("A", CONTROL + 40, 5)])

        target = FakeRtt()
        target.control(BASE, buf=BUFFER + SIZE)
        with target.session(None), self.assertRaisesRegex(SystemExit, "multiple|ambiguous"):
            monitor.open_rtt_monitor()
        self.assertEqual(target.writes, [])

    def test_no_ack_if_target_restarts_or_a_second_reader_consumes_the_data(self):
        for fields in ({"magic": b""}, {"buf": BUFFER + SIZE}, {"read": 1}, {"write": 0}):
            target = FakeRtt()
            target.after_ring = lambda: target.control(**fields)
            with self.subTest(fields=fields), target.session() as log, self.assertRaises(SystemExit):
                monitor.open_rtt_monitor()
            self.assertNotIn("hello", log.getvalue())
            self.assertEqual(target.writes, [])

    def test_producer_can_advance_while_reading_without_losing_bytes(self):
        target = FakeRtt()
        target.after_ring = lambda: target.control(write=7)
        with target.session() as log:
            monitor.open_rtt_monitor()
        self.assertIn("hello", log.getvalue())
        self.assertEqual(target.writes, [("A", CONTROL + 40, 5)])

    def test_an_explicit_unresolved_image_never_falls_back_to_an_sram_scan(self):
        target = FakeRtt()
        with target.session(None), patch.object(monitor, "get_stlink_probes") as probe, self.assertRaisesRegex(
            SystemExit, "_SEGGER_RTT"
        ):
            monitor.open_rtt_monitor(elf_path="no-rtt.elf")
        probe.assert_not_called()
        self.assertEqual(target.reads, [])
        self.assertEqual(target.writes, [])

    def test_empty_ring_needs_no_payload_read_or_write(self):
        target = FakeRtt(write=3, read=3)
        with target.session():
            monitor.open_rtt_monitor()
        self.assertEqual(target.reads, [("A", CONTROL, 48)])
        self.assertEqual(target.writes, [])

    def test_incomplete_data_or_timeout_never_advances_the_consumer(self):
        for where in ("scan", "block", "data", "recheck", "timeout"):
            target = FakeRtt()

            def partial(*args):
                data = target.read(*args)
                if where == "timeout":
                    raise subprocess.TimeoutExpired("mock", 15)
                return data[:-1] if len(target.reads) == {"scan": 1, "block": 1, "data": 2, "recheck": 3}[where] else data

            with (
                self.subTest(where=where),
                target.session(None if where == "scan" else CONTROL),
                patch.object(monitor, "_swd_read_bytes", side_effect=partial),
                self.assertRaisesRegex(SystemExit, "RTT"),
            ):
                monitor.open_rtt_monitor()
            self.assertEqual(target.writes, [])

    def test_uploads_cannot_reuse_previous_data_or_accept_a_short_file(self):
        def upload(cmd, **kwargs):
            self.assertIn("sn=A", cmd)
            self.assertGreater(kwargs["timeout"], 0)
            dest = Path(cmd[-1])
            self.assertFalse(dest.exists())
            if data is not None:
                dest.write_bytes(data)
            return Mock(returncode=0, stdout="", stderr="")

        with patch.object(monitor.subprocess, "run", side_effect=upload):
            data = b"abcd"
            self.assertEqual(monitor._swd_read_bytes("mock", "A", BASE, 4), data)
            for data in (None, b"xy", b"abcde"):
                with self.subTest(data=data), self.assertRaises(RuntimeError):
                    monitor._swd_read_bytes("mock", "A", BASE, 4)

    def test_only_initialized_data_symbols_in_the_named_elf_are_candidates(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(monitor.shutil, "which", return_value="mock-nm"),
            patch.object(monitor.subprocess, "run") as nm,
        ):
            image = Path(directory) / "firmware.elf"
            image.touch()
            nm.return_value.returncode = 0
            for symbol_type in ("T", "U", "B", "R", "D", "d"):
                with self.subTest(symbol_type=symbol_type):
                    nm.return_value.stdout = f"20000080 {symbol_type} _SEGGER_RTT\n"
                    expected = CONTROL if symbol_type in ("D", "d") else None
                    self.assertEqual(monitor._find_rtt_cb_from_elf(str(image)), expected)


class TestMonitorSelection(unittest.TestCase):
    def test_invalid_arguments_never_discover_or_program_a_target(self):
        invalid = (
            ["--port", ""], ["--port", "  "], ["--serial-number", ""], ["-s", "a b"],
            ["--timeout", "nan"], ["-t", "inf"], ["--timeout", "-1"],
            ["--baud", "0"], ["--baud", "-9600"],
        )
        cases = [[command, *args] for args in invalid for command in ("run", "monitor")]
        cases += [["monitor", "--rtt", "--port", "COM1"], ["monitor", "--elf", "fake.elf"],
                  ["flash", "-s", ""], ["run", "-b", "g474", "-t", "inf"]]
        cases += [[command, *args] for args in ([""], ["-f", ""], ["--node", " "], ["--board", ""])
                  for command in ("build", "run", "flash")]
        with (
            patch.object(cli, "get_stlink_probes", return_value=[{"sn": "1", "board": "G474"}]) as scan,
            patch.object(cli, "match_serial_port", return_value="COM1") as match,
            patch.object(cli, "build_target") as build,
            patch.object(cli, "flash_binary") as flash,
            patch.object(cli, "open_rtt_monitor") as rtt,
            patch.object(cli, "open_monitor") as uart,
            redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()),
        ):
            for args in cases:
                with self.subTest(args=args), patch.object(sys, "argv", ["rov", *args]):
                    with self.assertRaises(SystemExit) as result:
                        cli.main()
                    self.assertEqual(result.exception.code, 2)
            for action in (scan, match, build, flash, rtt, uart):
                action.assert_not_called()

    def test_explicit_port_and_zero_timeout_remain_unambiguous(self):
        with (
            patch.object(sys, "argv", ["rov", "monitor", "--port", "COM5", "--timeout", "0"]),
            patch.object(cli, "get_stlink_probes") as scan,
            patch.object(cli, "open_monitor") as uart,
        ):
            cli.main()
            uart.assert_called_once_with("COM5", 115200, 0.0)
            scan.assert_not_called()

    def test_an_empty_serial_or_multiple_candidates_cannot_pick_the_first_device(self):
        board = SimpleNamespace(device="COM1", vid=0x0483, description="STLink", serial_number="A")
        other = SimpleNamespace(device="COM2", vid=0x0483, description="STLink", serial_number="B")
        with patch.object(discovery, "serial") as serial, patch.object(discovery.glob, "glob", return_value=[]):
            serial.tools.list_ports.comports.return_value = [board]
            self.assertIsNone(discovery.match_serial_port(""))
            self.assertEqual(discovery.match_serial_port(), "COM1")
            for candidates in ([board, other], [other, board]):
                serial.tools.list_ports.comports.return_value = candidates
                self.assertIsNone(discovery.match_serial_port())
                self.assertEqual(discovery.match_serial_port("b"), "COM2")
            board.vid = other.vid = None
            self.assertIsNone(discovery.match_serial_port())

    def test_device_fallback_requires_one_candidate_even_without_metadata(self):
        for platform, paths in (("linux", ["/dev/ttyACM0", "/dev/ttyACM1"]),
                                ("darwin", ["/dev/cu.usbmodem1", "/dev/cu.usbmodem2"])):
            with (
                self.subTest(platform=platform),
                patch.object(sys, "platform", platform),
                patch.object(discovery, "serial") as serial,
                patch.object(discovery.glob, "glob") as match,
            ):
                serial.tools.list_ports.comports.return_value = []
                match.return_value = paths
                self.assertIsNone(discovery.match_serial_port())
                self.assertIsNone(discovery.match_serial_port("A"))
                match.return_value = paths[:1]
                self.assertEqual(discovery.match_serial_port(), paths[0])
