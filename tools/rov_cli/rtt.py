"""Decode the C542 platform_rtt.c layout before consuming its terminal ring."""

from __future__ import annotations

import struct
from dataclasses import dataclass

# STM32C542CCT6/stm32c542xc_flash.ld and platform/platform_rtt.c in the C542 project.
RAM_START = 0x20000000
RAM_SIZE = 0x10000
ROM_START = 0x08000000
ROM_SIZE = 0x40000
RING_SIZE = 1024
_MAGIC = b"SEGGER RTT".ljust(16, b"\0")
_BLOCK = struct.Struct("<16sii6I")
BLOCK_SIZE = _BLOCK.size
READ_OFFSET = struct.calcsize("<16sii4I")


def check_address(address: int) -> None:
    if address % 4 or not RAM_START <= address <= RAM_START + RAM_SIZE - BLOCK_SIZE:
        raise ValueError(f"_SEGGER_RTT at 0x{address:08X} is unaligned or outside C542 SRAM")


@dataclass(frozen=True)
class UpBuffer:
    name: int
    address: int
    write: int
    read: int

    @classmethod
    def decode(cls, address: int, raw: bytes) -> UpBuffer:
        check_address(address)
        if len(raw) != BLOCK_SIZE:
            raise ValueError("incomplete _SEGGER_RTT control block")
        magic, up, down, name, buf, size, write, read, flags = _BLOCK.unpack(raw)
        if (magic, up, down, size, flags) != (_MAGIC, 1, 0, RING_SIZE, 0):
            raise ValueError("live _SEGGER_RTT layout does not match C542 platform_rtt.c")
        if not ROM_START <= name <= ROM_START + ROM_SIZE - len(b"Terminal\0"):
            raise ValueError("RTT terminal name is outside C542 flash")
        if not RAM_START <= buf <= RAM_START + RAM_SIZE - size:
            raise ValueError("RTT ring is outside C542 SRAM")
        if buf < address + BLOCK_SIZE and address < buf + size:
            raise ValueError("RTT ring overlaps its control block")
        if write >= size or read >= size:
            raise ValueError("RTT offsets are outside the ring")
        return cls(name, buf, write, read)

    @property
    def available(self) -> int:
        return (self.write - self.read) % RING_SIZE

    def contents(self, ring: bytes, latest: UpBuffer) -> bytes:
        """The producer may append while we read, but it cannot reclaim unread bytes."""
        if len(ring) != RING_SIZE:
            raise ValueError("incomplete RTT ring read")
        if (self.name, self.address, self.read) != (latest.name, latest.address, latest.read) or (
            latest.available < self.available
        ):
            raise ValueError("RTT consumer or buffer changed during the read")
        if self.read <= self.write:
            return ring[self.read:self.write]
        return ring[self.read:] + ring[:self.write]


def locate(sram: bytes) -> int:
    """Select a single complete, valid control block, ignoring incidental strings."""
    if len(sram) != RAM_SIZE:
        raise ValueError("incomplete C542 SRAM scan")
    found = None
    pos = sram.find(_MAGIC)
    while pos != -1:
        address = RAM_START + pos
        try:
            UpBuffer.decode(address, sram[pos:pos + BLOCK_SIZE])
        except ValueError:
            pass
        else:
            if found is not None:
                raise ValueError("multiple valid RTT blocks in SRAM. Select the matching firmware with --elf")
            found = address
        pos = sram.find(_MAGIC, pos + len(_MAGIC))
    if found is None:
        raise ValueError("no valid _SEGGER_RTT block in SRAM. Check the linked image for RTT support")
    return found
