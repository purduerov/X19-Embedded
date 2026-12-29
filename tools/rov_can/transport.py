"""CAN transports behind one interface.

SocketCanTransport  - real bus via Linux SocketCAN (can0), CAN FD with BRS.
SilTcpTransport     - host SIL bridge over TCP (73-byte ROVC framing).
"""

from __future__ import annotations

import socket
import sys
import time
from abc import ABC, abstractmethod
from typing import Optional, Tuple

from tools.rov_params import (
    ROV_CAN_ARBITRATION_BITRATE_BPS,
    ROV_CAN_DATA_BITRATE_BPS,
    ROV_CAN_G474_DATA_BITRATE_BPS,
)

from . import protocol

MAX_FD_PAYLOAD = 64
DEFAULT_SIL_PORT = 8765

Frame = Tuple[int, bytes]


class CanTransport(ABC):
    """Send/receive CAN frames; usable as a context manager."""

    @abstractmethod
    def send_message(self, can_id: int, payload: bytes) -> None: ...

    @abstractmethod
    def receive_message(self, timeout_s: float = 1.0) -> Optional[Frame]:
        """Return (can_id, payload), or None on timeout. Never blocks past timeout_s."""

    @abstractmethod
    def close(self) -> None: ...

    def __enter__(self) -> "CanTransport":
        return self

    def __exit__(self, *exc) -> None:
        self.close()


def checked_payload(can_id: int, payload: bytes, *, physical: bool) -> bytes:
    if not isinstance(can_id, int) or isinstance(can_id, bool):
        raise TypeError("CAN id must be an integer")
    if not 0 <= can_id <= 0x7FF:
        raise ValueError(f"CAN id 0x{can_id:X} outside 11-bit range")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError("CAN payload must be bytes")
    payload = bytes(payload)
    if len(payload) > MAX_FD_PAYLOAD:
        raise ValueError(f"payload {len(payload)} B exceeds CAN FD max {MAX_FD_PAYLOAD} B")
    if physical:
        protocol.require_can_fd_length(payload)
    return payload


class SocketCanTransport(CanTransport):
    """Linux SocketCAN. Fails loudly (not silently) anywhere SocketCAN is absent."""

    def __init__(self, interface: str = "can0") -> None:
        if sys.platform != "linux":
            raise RuntimeError(
                f"SocketCAN needs Linux (running on {sys.platform}). "
                "Run this on the Raspberry Pi, or use --sil HOST[:PORT] for the simulator."
            )
        try:
            import can
        except ImportError as exc:
            raise RuntimeError("python-can is not installed: pip install python-can") from exc
        self._can = can
        try:
            self._bus = can.Bus(channel=interface, interface="socketcan", fd=True)
        except Exception as exc:
            raise RuntimeError(
                f"could not open {interface}: {exc}. Verify a single CAN FD data rate on this bus "
                f"(C542 {ROV_CAN_DATA_BITRATE_BPS}, isolated G474 {ROV_CAN_G474_DATA_BITRATE_BPS}, "
                f"arbitration {ROV_CAN_ARBITRATION_BITRATE_BPS} bit/s). Run 'rov can timing' offline."
            ) from exc
        self.interface = interface

    def send_message(self, can_id: int, payload: bytes) -> None:
        payload = checked_payload(can_id, payload, physical=True)
        self._bus.send(
            self._can.Message(
                arbitration_id=can_id,
                data=payload,
                is_extended_id=False,
                is_fd=True,
                bitrate_switch=True,
            )
        )

    def receive_message(self, timeout_s: float = 1.0) -> Optional[Frame]:
        msg = self._bus.recv(timeout=max(0.0, timeout_s))
        return None if msg is None else (int(msg.arbitration_id), bytes(msg.data))

    def close(self) -> None:
        try:
            self._bus.shutdown()
        except Exception:
            pass


class SilTcpTransport(CanTransport):
    """TCP link to the host SIL bridge (sil_bridge_server)."""

    def __init__(self, host: str = "127.0.0.1", port: int = DEFAULT_SIL_PORT, connect_timeout_s: float = 2.0) -> None:
        self._buf = bytearray()
        try:
            self._sock = socket.create_connection((host, port), timeout=connect_timeout_s)
        except OSError as exc:
            raise RuntimeError(f"no SIL bridge listening on {host}:{port} ({exc})") from exc

    def send_message(self, can_id: int, payload: bytes) -> None:
        payload = checked_payload(can_id, payload, physical=False)
        self._sock.sendall(protocol.pack_sil_can_frame(can_id, payload))

    def receive_message(self, timeout_s: float = 1.0) -> Optional[Frame]:
        deadline = time.monotonic() + max(0.0, timeout_s)
        while True:
            self._sock.settimeout(max(0.0, deadline - time.monotonic()))
            try:
                chunk = self._sock.recv(protocol.SIL_PACKET_SIZE - len(self._buf))
            except (socket.timeout, BlockingIOError):
                return None
            if not chunk:
                raise ConnectionError("SIL bridge closed the connection")
            frames = protocol.read_sil_frames(self._buf, chunk)
            if frames:
                return frames[0]
            if time.monotonic() >= deadline:
                return None

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass


def open_transport(interface: str = "can0", sil: Optional[str] = None) -> CanTransport:
    """Only an omitted SIL option selects SocketCAN. Keep :PORT as loopback."""
    if sil is not None:
        if not sil or any(c.isspace() or c in "/\\\0" for c in sil):
            raise ValueError("--sil requires HOST, HOST:PORT or :PORT")
        host, sep, port = sil.partition(":")
        if sep and not (port.isascii() and port.isdecimal() and len(port) <= 5 and 1 <= int(port) <= 65535):
            raise ValueError("--sil port must be an integer from 1 to 65535")
        return SilTcpTransport(host or "127.0.0.1", int(port) if sep else DEFAULT_SIL_PORT)
    if not interface or not interface.strip():
        raise ValueError("--interface requires a SocketCAN interface name")
    return SocketCanTransport(interface)
