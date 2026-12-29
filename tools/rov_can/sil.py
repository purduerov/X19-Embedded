"""SIL bridge discovery, child process ownership and windowed reads."""

import os
import queue
import socket
import subprocess
import threading
import time
import weakref
from pathlib import Path
from typing import Callable, List, Optional, Tuple

from .protocol import SIL_PACKET_SIZE, read_sil_frames

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_STEM = "sil_bridge_server"
SERVER_START_TIMEOUT_S = 5.0
SERVER_SHUTDOWN_TIMEOUT_S = 2.0

_BUILD_DIR_CANDIDATES = (
    "build-native", "build/sil-debug", "build/sil-release", "build/sil-sanitize",
    "build", "build-test", "build-host",
)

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
        return candidate.resolve() if candidate.is_file() else None

    names = (f"{SERVER_STEM}.exe", SERVER_STEM) if os.name == "nt" else (SERVER_STEM,)
    for build_dir in _BUILD_DIR_CANDIDATES:
        for name in names:
            candidate = REPO_ROOT / build_dir / "tests" / name
            if candidate.is_file():
                return candidate
    return None


class SilBindError(ConnectionError):
    """The requested loopback address was unavailable to the new child."""


def validate_port(port: int) -> int:
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise ValueError("SIL port must be an integer from 1 through 65535")
    return port


def listener_banner(port: int) -> str:
    """Flushed by sil_bridge_server.c only after its successful listen()."""
    return f"Listening for Dashboard / Pi Companion on 127.0.0.1:{port}"


def stop_server(child: Optional[subprocess.Popen]) -> None:
    """Reap only a child launched by this caller."""
    if child is None or child.poll() is not None:
        return
    try:
        child.terminate()
        child.wait(timeout=SERVER_SHUTDOWN_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait(timeout=SERVER_SHUTDOWN_TIMEOUT_S)


def launch_server(
    executable: Path, port: int, *, on_line: Optional[Callable[[str], None]] = None,
    timeout_s: float = SERVER_START_TIMEOUT_S,
) -> subprocess.Popen:
    """Require this child's listener before dialing. A TCP probe evicts the current client."""
    validate_port(port)
    args = [str(executable), "--port", str(port), "--cycles", "0"]
    if on_line is None:
        args.append("--quiet")
    child = subprocess.Popen(
        args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding="utf-8", errors="replace", bufsize=1,
    )
    expected = listener_banner(port)
    startup = queue.Queue(maxsize=1)

    def drain() -> None:
        # Keep draining after startup so console output cannot block the engine.
        announced = False
        try:
            with child.stdout as stream:
                for line in stream:
                    line = line.strip()
                    if not announced and line == expected:
                        startup.put(None)
                        announced = True
                    elif not announced and line.startswith("SIL Bridge: Failed to bind"):
                        startup.put(SilBindError(line))
                        announced = True
                    if on_line is not None and line:
                        on_line(line)
        finally:
            if not announced:
                startup.put(ConnectionError(f"{SERVER_STEM} exited before listening on 127.0.0.1:{port}"))

    try:
        threading.Thread(target=drain, name="sil-console", daemon=True).start()
        try:
            error = startup.get(timeout=timeout_s)
        except queue.Empty:
            raise ConnectionError(f"{SERVER_STEM} did not confirm 127.0.0.1:{port} within {timeout_s:g} s") from None
        if error is not None:
            raise error
        if child.poll() is not None:
            raise ConnectionError(f"{SERVER_STEM} exited after announcing 127.0.0.1:{port}")
        return child
    except BaseException:
        stop_server(child)
        raise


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
