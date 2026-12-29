#!/usr/bin/env python3
"""SocketCAN host for the proposed X19 boot protocol v2. See bootloader/README.md."""
from __future__ import annotations

import argparse
import binascii
import json
import secrets
import struct
import sys
import time
import zlib

if __package__:
    from .firmware_image import ALIGNMENT, APP_START, MAX_IMAGE_BYTES, NODES, parse_node_id, prepare_image
else:
    from firmware_image import ALIGNMENT, APP_START, MAX_IMAGE_BYTES, NODES, parse_node_id, prepare_image

try:
    import can
except ImportError:
    can = None

CAN_ID_BOOT_CMD = 0x700
CAN_ID_BOOT_DATA = 0x701

CMD_PING = 0x01
CMD_ERASE_APP = 0x02
CMD_START_FLASH = 0x03
CMD_VERIFY_APP = 0x04
CMD_JUMP_APP = 0x05
ACK = 0x06
NACK = 0x07
CMD_WRITE = 0x08

VERSION = 2
CHUNK_SIZE = 48
COMMAND = struct.Struct("<BBBBIII")
DATA_BODY = struct.Struct("<BBHI48s6x")


def crc16_ccitt(data: bytes) -> int:
    return binascii.crc_hqx(data, 0xFFFF)


def read_image(bin_path: str, node: int) -> tuple[int, bytes]:
    with open(bin_path, "rb") as f:
        raw = f.read(MAX_IMAGE_BYTES + 1)
    return len(raw), prepare_image(raw, node)


def exchange(bus, node: int, session: int, opcode: int, arg0: int = 0, arg1: int = 0,
             *, chunk: bytes | None = None, timeout: float = 2.0) -> None:
    """Send one request and require its exact, session-specific response before continuing."""
    if chunk is None:
        arb_id = CAN_ID_BOOT_CMD
        packet = COMMAND.pack(opcode, node, VERSION, 0, session, arg0, arg1)
    else:
        arb_id = CAN_ID_BOOT_DATA
        body = DATA_BODY.pack(node, len(chunk), arg0, session, chunk.ljust(CHUNK_SIZE, b"\xff"))
        arg1 = crc16_ccitt(body)
        packet = body + struct.pack("<H", arg1)
    bus.send(can.Message(arbitration_id=arb_id, data=packet, is_extended_id=False,
                         is_fd=True, bitrate_switch=True), timeout=timeout)
    expected = (node, VERSION, opcode, session, arg0, arg1)
    deadline = time.monotonic() + timeout
    while (remaining := deadline - time.monotonic()) > 0:
        msg = bus.recv(timeout=remaining)
        if msg is None:
            break
        if (msg.arbitration_id != CAN_ID_BOOT_CMD or msg.is_extended_id or msg.is_remote_frame
                or msg.is_error_frame or not msg.is_fd or not msg.bitrate_switch
                or msg.dlc != COMMAND.size or len(msg.data) != COMMAND.size):
            continue
        response = COMMAND.unpack(msg.data)
        if response[1:] != expected:
            continue
        if response[0] == ACK:
            return
        if response[0] == NACK:
            raise RuntimeError(f"Node {node} rejected command 0x{opcode:02X} (argument {arg0})")
    raise TimeoutError(f"No matching ACK from node {node} for command 0x{opcode:02X} (argument {arg0})")


def flash_node(interface: str, target_node: str | int, bin_path: str) -> bool:
    try:
        node = parse_node_id(target_node)
        _, image = read_image(bin_path, node)
    except (ValueError, OSError) as exc:
        print(f"Invalid target or firmware: {exc}", file=sys.stderr)
        return False
    if can is None:
        print("Install python-can before using SocketCAN.", file=sys.stderr)
        return False

    session = secrets.randbits(32)
    size = len(image)
    crc = zlib.crc32(image)
    try:
        bus = can.Bus(channel=interface, interface="socketcan", fd=True)
    except Exception as exc:
        print(f"Could not open {interface}: {exc}", file=sys.stderr)
        return False

    try:
        # A v2 receiver must confirm the partition and image size before erase.
        exchange(bus, node, session, CMD_PING, APP_START, size)
        exchange(bus, node, session, CMD_ERASE_APP, APP_START, size, timeout=5.0)
        exchange(bus, node, session, CMD_START_FLASH, size, crc, timeout=3.0)
        start = time.monotonic()
        next_update = start
        for offset in range(0, size, CHUNK_SIZE):
            chunk = image[offset:offset + CHUNK_SIZE]
            exchange(bus, node, session, CMD_WRITE, offset // CHUNK_SIZE, chunk=chunk)
            done = offset + len(chunk)
            now = time.monotonic()
            if now >= next_update or done == size:
                rate = done / 1024 / max(now - start, 1e-6)
                print(f"\r{done}/{size} bytes ({done / size:.0%}) {rate:.1f} KiB/s",
                      end="\n" if done == size else "", flush=True)
                next_update = now + 0.25
        exchange(bus, node, session, CMD_VERIFY_APP, size, crc, timeout=10.0)
        exchange(bus, node, session, CMD_JUMP_APP, APP_START, timeout=5.0)
        print("Image verified and jump acknowledged.")
        return True
    except Exception as exc:
        print(f"Flash operation failed for {target_node}: {exc}", file=sys.stderr)
        return False
    finally:
        try:
            bus.shutdown()
        except Exception as exc:
            print(f"Could not close {interface}: {exc}", file=sys.stderr)


class Once(argparse.Action):
    """Reject duplicate or conflicting options before choosing a device."""

    def __call__(self, parser, namespace, values, option_string=None):
        if getattr(namespace, self.dest) is not None:
            parser.error(f"Specify {self.option_strings[0]} only once")
        setattr(namespace, self.dest, values)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="G474 application image checker and CAN FD v2 host",
                                     allow_abbrev=False)
    parser.add_argument("--interface", "--channel", action=Once, help="SocketCAN interface (default: can0)")
    parser.add_argument("--target", "--node-id", required=True, action=Once, help="Node name or ID (1, 2 or 3)")
    parser.add_argument("--check-only", action="store_true", help="Check the application offline without opening CAN")
    parser.add_argument("--json", action="store_true", help="Print the offline report as JSON (requires --check-only)")
    paths = parser.add_mutually_exclusive_group(required=True)
    paths.add_argument("pos_bin", nargs="?", help="G474 _app.bin file")
    paths.add_argument("--bin", dest="opt_bin", action=Once, help="G474 _app.bin file")
    args = parser.parse_args(argv)
    path = args.opt_bin or args.pos_bin
    if args.json and not args.check_only:
        parser.error("--json requires --check-only")
    if not path or args.interface == "":
        parser.error("A file path and nonempty interface name are required")
    if args.check_only:
        try:
            node = parse_node_id(args.target)
            length, image = read_image(path, node)
        except (ValueError, OSError) as exc:
            print(f"Invalid target or firmware: {exc}", file=sys.stderr)
            return 1
        chunks = (len(image) + CHUNK_SIZE - 1) // CHUNK_SIZE
        crc = zlib.crc32(image)
        if args.json:
            print(json.dumps(dict(node=node, application_start=APP_START, raw_bytes=length, wire_bytes=len(image),
                                  chunks=chunks, crc32=crc)))
        else:
            print(f"G474 node {node} at 0x{APP_START:08X}, {length} bytes, {len(image)} padded, "
                  f"{chunks} chunks, CRC32 0x{crc:08X} (offline)")
        return 0
    return 0 if flash_node(args.interface or "can0", args.target, path) else 1


if __name__ == "__main__":
    sys.exit(main())
