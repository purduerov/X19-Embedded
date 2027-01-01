#!/usr/bin/env python3
"""Check X19 build products offline using the ARM GNU toolchain. No probe or CAN access."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import struct
import subprocess
import sys
import tempfile


NODES = {"pi_shield": 1, "control_board": 2, "power_slab": 3}
FLASH_BASE = 0x08000000
APP_START = 0x08004000
MAX_IMAGE_BYTES = 512 * 1024 - (APP_START - FLASH_BASE)
ALIGNMENT = 16
APP_INFO = struct.Struct("<2sBBI")
G474_VECTORS = struct.Struct("<118I")
C542_VECTORS = struct.Struct("<105I4x")  # .vectors ends on an eight-byte boundary
RESERVED_CORE = {7, 8, 9, 10, 13}
G474_RESERVED = RESERVED_CORE | {101}
C542_RESERVED = RESERVED_CORE | {43, 44, 45, 46, 49, 57, 66, 69, 76, 77, 86, 87, 98, 99, 100, 101}


def parse_node_id(value: str | int) -> int:
    if isinstance(value, str):
        if value in NODES:
            return NODES[value]
        try:
            value = int(value, 0)
        except ValueError:
            raise ValueError(f"Unknown target node {value!r}") from None
    if type(value) is not int or value not in NODES.values():
        raise ValueError(f"Unknown target node {value!r}")
    return value


def check_vectors(raw, vectors, reserved, stack, start, end):
    initial, *handlers = vectors.unpack_from(raw)
    if initial != stack:
        raise ValueError("Initial stack pointer does not match the linker script")
    for index, address in enumerate(handlers, start=1):
        if index in reserved:
            if address != 0:
                raise ValueError(f"Reserved vector {index} must be zero")
        elif not address & 1 or not start <= (address & ~1) <= end - 2:
            raise ValueError(f"Invalid Thumb handler 0x{address:08X} in vector {index}")


def prepare_image(raw: bytes, target_node: str | int | None = None) -> bytes:
    """Validate a raw G474 offset application before adding transport padding."""
    prefix = G474_VECTORS.size + APP_INFO.size
    if not prefix + 2 <= len(raw) <= MAX_IMAGE_BYTES:
        raise ValueError(f"Expected {prefix + 2} to {MAX_IMAGE_BYTES} firmware bytes, got {len(raw)}")
    family, layout, node, length = APP_INFO.unpack_from(raw, G474_VECTORS.size)
    if family != b"G4" or layout != 1:
        raise ValueError("Missing G474 application record. Rebuild the explicit g474_node*_app target")
    parse_node_id(node)
    if target_node is not None and node != parse_node_id(target_node):
        raise ValueError(f"Image is for node {node}, requested {target_node!r}")
    if length != len(raw):
        raise ValueError(f"Image declares {length} bytes, got {len(raw)} before padding")
    check_vectors(raw, G474_VECTORS, G474_RESERVED, 0x20020000, APP_START + prefix, APP_START + length)
    return raw + b"\xff" * (-len(raw) % ALIGNMENT)


def read_elf(path: Path) -> tuple[bytes, str, str]:
    """Inspect the final linked file and reproduce its load bytes in a scratch directory."""
    elf = str(path.resolve(strict=True))
    env = dict(os.environ, LC_ALL="C")  # The GNU header labels are localized.
    headers = subprocess.check_output(["arm-none-eabi-objdump", "-hf", elf], text=True, env=env)
    symbols = subprocess.check_output(
        ["arm-none-eabi-nm", "--defined-only", "--extern-only", elf], text=True, env=env
    )
    with tempfile.TemporaryDirectory() as temp:
        binary = Path(temp) / "image.bin"
        subprocess.run(["arm-none-eabi-objcopy", "-O", "binary", elf, binary], check=True)
        with binary.open("rb") as stream:
            return stream.read(512 * 1024 + 1), headers, symbols


def validate_linked(profile: str, node: int, raw: bytes, headers: str, symbols: str) -> None:
    """Cross-check GNU section VMAs/LMAs, symbols, entry point and the actual table."""
    app = profile == "g474-app"
    vehicle = profile == "c542"
    if profile not in ("g474-app", "g474-swd", "c542") or (vehicle and node != 2):
        raise ValueError(f"Unsupported profile {profile!r} for node {node}")
    base = APP_START if app else FLASH_BASE
    arch = "armv8-m.main" if vehicle else "armv7e-m"
    if "file format elf32-littlearm" not in headers or f"architecture: {arch}," not in headers:
        raise ValueError(f"Expected a little-endian {arch} ELF")
    entry = re.search(r"^start address 0x([0-9a-fA-F]+)", headers, re.MULTILINE)
    sections = {}
    for line in headers.splitlines():
        fields = line.split()
        if len(fields) >= 6 and fields[0].isdigit():
            sections[fields[1]] = tuple(int(value, 16) for value in fields[2:5])
    entries = re.findall(r"^([0-9a-fA-F]+) (\w) (\S+)$", symbols, re.MULTILINE)
    names = {name: (int(value, 16), kind) for value, kind, name in entries}
    for name in (f"node{node}_app_init", f"node{node}_app_step"):
        if name not in names or names[name][1] != "T":
            raise ValueError(f"Missing strong {name}")
    vectors = C542_VECTORS if vehicle else G474_VECTORS
    section, symbol = (".vectors", "__Vectors") if vehicle else (".isr_vector", "g_pfnVectors")
    if sections.get(section) != (vectors.size, base, base) or names.get(symbol, (None,))[0] != base:
        raise ValueError(f"Expected {vectors.size} bytes of {section} at 0x{base:08X}")
    record = (APP_INFO.size, base + vectors.size, base + vectors.size) if app else None
    if sections.get(".x19_info") != record:
        raise ValueError("Unexpected application record location or size")
    capacity = (256 if vehicle else 512) * 1024 - (base - FLASH_BASE)
    text_size, text_start, load = sections.get(".text", (0, 0, 0))
    text_end = text_start + text_size
    if (text_start != load or text_start < base + vectors.size + (APP_INFO.size if app else 0)
            or not text_start < text_end <= base + len(raw) <= base + capacity):
        raise ValueError("Invalid .text location, length or flash capacity")
    stack = names.get("_estack", (0,))[0]
    expected = names.get("__StackTop", (0,))[0] if vehicle else 0x20020000
    if stack != expected or stack % 8 or (vehicle and not 0x20000000 < stack <= 0x20010000):
        raise ValueError("Unexpected linker stack location")
    check_vectors(raw, vectors, C542_RESERVED if vehicle else G474_RESERVED, stack, text_start, text_end)
    reset = struct.unpack_from("<I", raw, 4)[0]
    if not entry or int(entry[1], 16) != reset or names.get("Reset_Handler", (None,))[0] != (reset & ~1):
        raise ValueError("Reset vector, Reset_Handler and ELF entry point disagree")
    if app:
        prepare_image(raw, node)


def check_image(profile: str, node: int, elf: Path) -> int:
    raw, headers, symbols = read_elf(elf)
    validate_linked(profile, node, raw, headers, symbols)
    if profile == "g474-app":
        with elf.with_suffix(".bin").open("rb") as stream:
            if stream.read(len(raw) + 1) != raw:
                raise ValueError("The application .bin does not match the linked ELF")
    return len(raw)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--profile", choices=("g474-app", "g474-swd", "c542"), required=True)
    parser.add_argument("--target", type=parse_node_id, required=True)
    parser.add_argument("elf", type=Path)
    args = parser.parse_args()
    try:
        size = check_image(args.profile, args.target, args.elf)
    except (OSError, subprocess.CalledProcessError, ValueError) as exc:
        print(f"{args.elf}: {exc}", file=sys.stderr)
        return 1
    print(f"{args.elf.name} ({args.profile}, node {args.target}) checked {size} bytes offline")
    return 0


if __name__ == "__main__":
    sys.exit(main())
