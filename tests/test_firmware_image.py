"""Offline linked-image checks, independent of ARM tools and CAN."""
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from bootloader.tools import firmware_image as fw
from tests.test_can_flash import image


def g474():
    raw = image()
    headers = """fixture.elf: file format elf32-littlearm
architecture: armv7e-m, flags 0x00000112:
start address 0x080041e1
  0 .isr_vector 000001d8 08004000 08004000 00001000 2**0
  1 .x19_info   00000008 080041d8 080041d8 000011d8 2**0
  2 .text       00000060 080041e0 080041e0 000011e0 2**4
"""
    symbols = """080041e0 W Reset_Handler
20020000 R _estack
08004000 R g_pfnVectors
08004200 T node2_app_init
08004220 T node2_app_step
"""
    return raw, headers, symbols


def c542():
    vectors = [0x20000C80] + [0x080001A9] * 104
    for i in (7, 8, 9, 10, 13, 43, 44, 45, 46, 49, 57, 66, 69, 76, 77, 86, 87, 98, 99, 100, 101):
        vectors[i] = 0
    raw = struct.pack("<105I4x64x", *vectors)
    headers = """vehicle.elf: file format elf32-littlearm
architecture: armv8-m.main, flags 0x00000112:
start address 0x080001a9
  0 .vectors 000001a8 08000000 08000000 00001000 2**2
  1 .text    00000040 080001a8 080001a8 000011a8 2**2
"""
    symbols = """080001a8 W Reset_Handler
20000c80 B __StackTop
20000c80 B _estack
08000000 R __Vectors
080001b0 T node2_app_init
080001c0 T node2_app_step
"""
    return raw, headers, symbols


class FirmwareImageTests(unittest.TestCase):
    def test_g474_offset_and_vehicle_cannot_be_interchanged(self):
        for profile, fixture in [("g474-app", g474), ("c542", c542)]:
            fw.validate_linked(profile, 2, *fixture())
            for other in {"g474-app", "g474-swd", "c542"} - {profile}:
                with self.subTest(other=other), self.assertRaises(ValueError):
                    fw.validate_linked(other, 2, *fixture())
            with self.assertRaises(ValueError):
                fw.validate_linked(profile, 1, *fixture())

    def test_g474_vectors_are_checked_against_the_elf(self):
        raw, headers, symbols = g474()
        for key, changed in [
            ("08004000 08004000", "08004000 08000000"),
            ("000001d8", "000001dc"),
            ("0x080041e1", "0x080041e3"),
            (".x19_info", ".unused"),
            ("00000060", "00000064"),
            ("armv7e-m", "armv8-m.main"),
            ("T node2_app_init", "T node1_app_init"),
            ("T node2_app_step", "W node2_app_step"),
            ("080041e0 W", "080041e2 W"),
            ("R g_pfnVectors", "R unknown"),
        ]:
            with self.subTest(key=key), self.assertRaises(ValueError):
                fw.validate_linked("g474-app", 2, raw, headers.replace(key, changed), symbols.replace(key, changed))

    def test_vehicle_stack_and_handler_bounds(self):
        raw, headers, symbols = c542()
        for index, value in ((0, 0x20010000), (1, 0x080001AB), (2, 0), (3, 0x080001E9),
                             (43, 0x080001AB), (104, 0x080001AC)):
            bad = bytearray(raw)
            struct.pack_into("<I", bad, 4 * index, value)
            with self.subTest(vector=index), self.assertRaises(ValueError):
                fw.validate_linked("c542", 2, bad, headers, symbols)
        with self.assertRaises(ValueError):
            fw.validate_linked("c542", 2, raw, headers, symbols.replace("__StackTop", "missing"))
        with self.assertRaises(ValueError):
            fw.validate_linked("c542", 2, raw.ljust(0x40001, b"\0"), headers, symbols)

    def test_g474_binary_must_match_every_byte(self):
        raw, headers, symbols = g474()
        with tempfile.TemporaryDirectory() as root, patch.object(fw, "read_elf", return_value=(raw, headers, symbols)):
            elf = Path(root) / "demo.elf"
            binary = elf.with_suffix(".bin")
            with self.assertRaises(FileNotFoundError):
                fw.check_image("g474-app", 2, elf)
            binary.write_bytes(raw[:-1] + bytes([raw[-1] ^ 1]))
            with self.assertRaisesRegex(ValueError, "match"):
                fw.check_image("g474-app", 2, elf)
            binary.write_bytes(raw)
            fw.check_image("g474-app", 2, elf)


if __name__ == "__main__":
    unittest.main()
