#!/usr/bin/env python3
"""SocketCAN host for the proposed X19 boot protocol v2. See bootloader/README.md."""
from __future__ import annotations

import argparse
import binascii
import secrets
import struct
import sys
import time
import zlib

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

NODES = {"pi_shield": 1, "control_board": 2, "power_slab": 3, "usb_hub": 4}
VERSION = 2
APP_START = 0x08004000
MAX_IMAGE_BYTES = 512 * 1024 - 0x4000  # upper bound from the G474 bench linker script
ALIGNMENT = 16
CHUNK_SIZE = 48
COMMAND = struct.Struct("<BBBBIII")
DATA_BODY = struct.Struct("<BBHI48s6x")


def crc16_ccitt(data: bytes) -> int:
    return binascii.crc_hqx(data, 0xFFFF)


def parse_node_id(value: str | int) -> int:
    if value in NODES:
        return NODES[value]
    node_id = value if isinstance(value, int) else int(value, 0)
    if node_id not in NODES.values():
        raise ValueError(f"Unknown target node {value!r}")
    return node_id


def prepare_image(raw: bytes) -> bytes:
    """Reject malformed images before opening the bus. The receiver must verify its own limits."""
    if not 8 <= len(raw) <= MAX_IMAGE_BYTES:
        raise ValueError(f"Expected 8 to {MAX_IMAGE_BYTES} firmware bytes, got {len(raw)}")
    stack, reset = struct.unpack_from("<II", raw)
    if not 0x20000000 < stack <= 0x20020000 or stack % 8:
        raise ValueError("Invalid initial stack pointer for a G474 application")
    if not reset & 1 or not APP_START + 8 <= (reset & ~1) < APP_START + len(raw):
        raise ValueError(f"Reset vector outside the application at 0x{APP_START:08X}")
    return raw + b"\xff" * (-len(raw) % ALIGNMENT)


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
                or msg.is_error_frame or not msg.is_fd or len(msg.data) != COMMAND.size):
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
        with open(bin_path, "rb") as f:
            image = prepare_image(f.read(MAX_IMAGE_BYTES + 1))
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


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Purdue ROV CAN FD Remote Bootloader Flasher")
    parser.add_argument("--interface", "--channel", dest="interface", default="can0", help="SocketCAN interface / channel (default: can0)")
    parser.add_argument("--target", "--node-id", dest="target", default=None, help="Target node name or numeric ID (e.g. pi_shield or 0x01)")
    parser.add_argument("pos_bin", nargs="?", default=None, help="Path to compiled firmware .bin file (positional)")
    parser.add_argument("--bin", dest="opt_bin", default=None, help="Path to compiled firmware .bin file")
    args = parser.parse_args()

    bin_path = args.opt_bin or args.pos_bin
    if not bin_path:
        parser.error("Binary file path must be specified via positional argument or --bin")
    if not args.target:
        parser.error("Target node must be specified via --target or --node-id")

    if not flash_node(args.interface, args.target, bin_path):
        raise SystemExit(1)
