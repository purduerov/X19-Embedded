"""SIL bridge discovery and windowed reads used by tools and tests."""

import os
import socket
import time
import weakref
from pathlib import Path
from typing import List, Optional, Tuple

from .protocol import SIL_PACKET_SIZE, read_sil_frames

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_STEM = "sil_bridge_server"
SERVER_START_TIMEOUT_S = 5.0
SERVER_SHUTDOWN_TIMEOUT_S = 2.0

_BUILD_DIR_CANDIDATES = ("build-native", "build", "build-test", "build-host")

# socket.socket is a C type without a __dict__, so read-ahead buffers live in a
# weak map keyed by socket identity and disappear when the socket is closed.
_RX_BUFFERS: "weakref.WeakKeyDictionary[socket.socket, bytearray]" = weakref.WeakKeyDictionary()


def server_executable() -> Optional[Path]:
    """
    Locate the native ``sil_bridge_server`` binary.

    ``X19_SIL_SERVER`` wins when set.  Returns ``None`` when the binary has not
    been built so callers can skip instead of failing spuriously.
    """
    configured = os.environ.get("X19_SIL_SERVER")
    if configured:
        candidate = Path(configured)
        return candidate if candidate.is_file() else None

    for build_dir in _BUILD_DIR_CANDIDATES:
        for name in (f"{SERVER_STEM}.exe", SERVER_STEM):
            candidate = REPO_ROOT / build_dir / "tests" / name
            if candidate.is_file():
                return candidate
    return None


def _rx_buffer(sock: socket.socket) -> bytearray:
    """Per-socket read-ahead buffer so partial TCP reads survive across calls."""
    buffer = _RX_BUFFERS.get(sock)
    if buffer is None:
        buffer = bytearray()
        _RX_BUFFERS[sock] = buffer
    return buffer


def recv_frames(sock: socket.socket, timeout: float) -> List[Tuple[int, bytes]]:
    """
    Drain-window read: collect every complete SIL frame available for up to
    ``timeout`` seconds.

    This is not a read-one-frame primitive.  It keeps reading until the window
    closes, so a burst is returned in one call and an idle period costs the full
    ``timeout``.  Return value semantics:

    * Frames arrive in order, and only whole ``SIL_PACKET_SIZE`` packets are
      returned; a trailing partial packet is retained, not emitted.
    * An exhausted window with nothing complete yields ``[]`` so callers can
      poll without exception handling.
    * A closed peer ends the window early and returns whatever was collected.

    Cross-call buffering: leftover bytes are kept per-socket in
    ``_RX_BUFFERS`` (a :class:`weakref.WeakKeyDictionary`), so a frame straddling
    two calls is reassembled.  The buffer must not be per-call; that would drop
    the partial tail and desynchronise every later frame boundary.

    Malformed stream bytes are skipped until the next valid frame header.
    """
    buffer = _rx_buffer(sock)
    frames: List[Tuple[int, bytes]] = []
    deadline = time.monotonic() + max(0.0, timeout)

    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0.0:
            break
        sock.settimeout(remaining)
        try:
            chunk = sock.recv(SIL_PACKET_SIZE * 4)
        except (socket.timeout, TimeoutError):
            break
        if not chunk:
            break

        frames.extend(read_sil_frames(buffer, chunk))

    return frames
