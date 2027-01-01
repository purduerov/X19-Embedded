"""End-to-End Test Harness & Shared Fixtures for X19-Embedded.

Provides test helpers for CLI execution, temporary scratch files, mock boards,
and SIL CAN TCP bridge communication.
"""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import socket
import stat
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Generator, Optional, Tuple
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# SIL CAN packet constants matching tests/sil_bridge_server.c
SIL_MAGIC_HEADER = 0x524F5643        # "ROVC" in ASCII
SIL_MAGIC_HEADER_LEGACY = 0x58313943 # "X19C" in ASCII
SIL_CAN_PACKET_FORMAT = "<IIB64s"    # magic(4), id(4), len(1), data(64) = 73 bytes
SIL_CAN_PACKET_SIZE = struct.calcsize(SIL_CAN_PACKET_FORMAT)

# Standard protocol CAN identifiers
CAN_ID_EMERGENCY_BREAK = 0x001
CAN_ID_EFUSE_FAULT_ALERT = 0x005
CAN_ID_TIME_SYNC_MASTER = 0x010
CAN_ID_TIME_SYNC_REQ = 0x011
CAN_ID_TIME_SYNC_RESP = 0x012
CAN_ID_THRUSTER_CMD = 0x100
CAN_ID_SOLENOID_CMD = 0x110
CAN_ID_NAV_TELEMETRY = 0x200
CAN_ID_ENV_TELEMETRY = 0x210
CAN_ID_POWER_TELEMETRY = 0x300
CAN_ID_USB_HUB_TELEMETRY = 0x310
CAN_ID_OUTPUT_STATUS = 0x7FE

# Valid scratch C file template implementing app_main()
VALID_SCRATCH_C = """#include <stdint.h>
#include <stdbool.h>

void app_main(void) {
    volatile uint32_t counter = 0;
    for (int i = 0; i < 10; ++i) {
        counter += (uint32_t)i;
    }
}
"""

SYNTAX_ERROR_C = """#include <stdint.h>
void app_main(void) {
    this is completely invalid C code syntax missing semicolon
}
"""

MISSING_APP_MAIN_C = """#include <stdint.h>
int helper_function(void) {
    return 42;
}
"""

PREPROCESSOR_ERROR_C = """#include <stdint.h>
#error "Deliberate preprocessor compilation failure"
void app_main(void) {}
"""


def pack_sil_can_frame(arb_id: int, data: bytes, magic: int = SIL_MAGIC_HEADER) -> bytes:
    """Pack an arbitration ID and payload into a 73-byte SIL CAN packet."""
    length = len(data)
    if length > 64:
        raise ValueError(f"CAN FD payload exceeds 64 bytes: {length}")
    padded_data = data.ljust(64, b"\x00")
    return struct.pack(SIL_CAN_PACKET_FORMAT, magic, arb_id, length, padded_data)


def unpack_sil_can_frame(buffer: bytes) -> Tuple[int, int, int, bytes]:
    """Unpack a 73-byte SIL CAN packet into (magic, arb_id, length, data)."""
    if len(buffer) < SIL_CAN_PACKET_SIZE:
        raise ValueError(f"Buffer too short for SIL frame: {len(buffer)} < {SIL_CAN_PACKET_SIZE}")
    magic, arb_id, length, raw_data = struct.unpack(SIL_CAN_PACKET_FORMAT, buffer[:SIL_CAN_PACKET_SIZE])
    if magic not in (SIL_MAGIC_HEADER, SIL_MAGIC_HEADER_LEGACY) or length > 64:
        raise ValueError(f"Invalid SIL header {magic:#x} or length {length}")
    return magic, arb_id, length, raw_data[:length]


def run_rov_cli(args: list[str], timeout: float = 60.0) -> subprocess.CompletedProcess:
    """Only launch offline commands. Device dispatch and generators use mocks below."""
    if args[:1] not in (["build"], ["test"]) and args not in (
        ["check", "--build-only"], ["check", "--build-only", "--json"], ["--help"], ["format", "--help"],
    ):
        raise ValueError(f"Not an offline CLI command: {args!r}")
    cmd = [sys.executable, str(REPO_ROOT / "rov.py")] + args
    env = os.environ.copy()
    for key in ("ROV_TEST_FILTER", "ROV_COMPACT"):
        env.pop(key, None)
    msys_bin = Path(r"C:\msys64\ucrt64\bin")
    if msys_bin.is_dir() and str(msys_bin) not in env.get("PATH", ""):
        env["PATH"] = f"{msys_bin};{env.get('PATH', '')}"

    return subprocess.run(
        cmd,
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def build_scratch(source: Path, board: str, profile: str = "debug") -> Path:
    """Compile a scratch file and require the exact ELF named in the manifest."""
    from tools.rov_cli.config import load_config

    result = run_rov_cli(["build", str(source), "-b", board, "-p", profile])
    if result.returncode:
        raise AssertionError(result.stderr + result.stdout)
    binary = load_config()["nodes"]["sandbox"][f"binary_{board}"]
    elf = REPO_ROOT / binary.replace("-debug/", f"-{profile}/")
    if not elf.is_file() or str(elf) not in result.stdout:
        raise AssertionError(f"Expected scratch image {elf}, got {result.stdout}")
    return elf


def run_sil_cli(port: int, *args: str) -> subprocess.CompletedProcess:
    """Use the real parser and TCP codec. Only the designated loopback peer can be reached."""
    from tools.rov_can import transport
    from tools.rov_cli import cli

    argv = ["rov", "can", "--sil", f"127.0.0.1:{port}", *args]
    connect = socket.create_connection

    def loopback(address, **kwargs):
        if address != ("127.0.0.1", port):
            raise AssertionError(f"Unexpected SIL peer: {address}")
        return connect(address, **kwargs)

    with (
        patch.object(sys, "argv", argv),
        patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected subprocess")),
        patch.object(transport, "SocketCanTransport", side_effect=AssertionError("physical CAN requested")),
        patch.object(socket, "create_connection", side_effect=loopback),
        contextlib.redirect_stdout(io.StringIO()) as out,
        contextlib.redirect_stderr(io.StringIO()) as err,
    ):
        try:
            cli.main()
        except SystemExit as exc:
            return subprocess.CompletedProcess(argv, exc.code, out.getvalue(), err.getvalue())
        raise AssertionError("CAN CLI did not report its result")


def check_device_dispatch(args: list[str], node: str, board: str, *, source: Path | None = None,
                          timeout: float | None = None) -> None:
    """Exercise argument parsing, probe selection and SWD arguments without executing a program."""
    from tools.rov_cli import cli, flash

    probes = [{"sn": "test-probe", "board": board.upper()}]
    with (
        patch.object(sys, "argv", ["rov", *args]),
        patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected subprocess")),
        patch.object(cli, "get_stlink_probes", return_value=probes),
        patch.object(cli, "build_target", return_value="test.elf") as build,
        patch.object(flash, "find_stm32programmer_cli", return_value="fake-programmer"),
        patch.object(flash, "get_stlink_probes", return_value=probes),
        patch.object(flash, "run_cmd") as program,
        patch.object(cli, "match_serial_port", return_value="test-port") as match,
        patch.object(cli, "open_monitor") as monitor,
        contextlib.redirect_stdout(io.StringIO()),
    ):
        cli.main()
        build.assert_called_once_with(node, board, "debug", source.resolve().as_posix() if source else None)
        program.assert_called_once_with(["fake-programmer", "-c", "port=SWD", "sn=test-probe",
                                         "mode=UR", "reset=HWrst", "-d", "test.elf", "-v", "-rst"])
        if args[0] == "run":
            match.assert_called_once_with("test-probe")
            monitor.assert_called_once_with("test-port", 115200, timeout)
        else:
            match.assert_not_called()
            monitor.assert_not_called()


def scaffold_offline(board: str) -> str:
    """Exercise the no-CubeMX generation path even if the developer has CubeMX installed."""
    from tools.rov_cli import build, cli

    with (
        patch.object(sys, "argv", ["rov", "generate", board]),
        patch.object(build, "find_cubemx", return_value=None),
        patch.object(build, "find_cubemx2_cli", return_value=None),
        patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected generator")),
        contextlib.redirect_stdout(io.StringIO()) as output,
    ):
        cli.main()
        return output.getvalue()


@contextlib.contextmanager
def temp_scratch_file(
    content: str = VALID_SCRATCH_C,
    prefix: str = "test_scratch_",
    suffix: str = ".c",
    directory: Optional[Path] = None,
) -> Generator[Path, None, None]:
    """Create a temporary C scratch file and automatically unlink on exit."""
    target_dir = directory or REPO_ROOT
    fd, path_str = tempfile.mkstemp(prefix=prefix, suffix=suffix, dir=target_dir)
    os.close(fd)
    path = Path(path_str)
    try:
        path.write_text(content, encoding="utf-8")
        yield path
    finally:
        if path.is_file():
            for _ in range(10):
                try:
                    path.unlink()
                    break
                except OSError:
                    time.sleep(0.1)


def _remove_test_board(path: Path, original: os.stat_result) -> None:
    """Retry temporary Windows file locks, without disturbing other builds."""
    def retry_readonly(func, file_path, _error):
        os.chmod(file_path, stat.S_IWRITE)
        func(file_path)

    for attempt in range(30):
        try:
            if not os.path.samestat(path.lstat(), original):
                raise RuntimeError(f"Test board directory was replaced during the test: {path}")
            if sys.version_info >= (3, 12):
                shutil.rmtree(path, onexc=retry_readonly)
            else:
                shutil.rmtree(path, onerror=retry_readonly)
            return
        except OSError:
            if not path.exists():
                return
            if os.name != "nt" or attempt == 29:
                raise
            time.sleep(0.15)


@contextlib.contextmanager
def temp_board(
    board_name: str = "test_board_tmp",
    mcu: str = "STM32F411RET6",
    family: str = "STM32F4",
) -> Generator[Path, None, None]:
    """Create a temporary board folder with an .ioc file inside boards/ and clean up on exit."""
    if not board_name or board_name in (".", "..") or Path(board_name).name != board_name:
        raise ValueError("A test board needs a single directory name")
    board_dir = REPO_ROOT / "boards" / board_name
    board_dir.mkdir(parents=True, exist_ok=False)
    original = board_dir.lstat()
    ioc_file = board_dir / f"{board_name}.ioc"
    ioc_content = f"""# MicroXplorer Configuration
Mcu.CPN={mcu}
Mcu.Family={family}
Mcu.Name={mcu}
Mcu.Package=LQFP64
"""
    try:
        ioc_file.write_text(ioc_content, encoding="utf-8")
        yield board_dir
    finally:
        _remove_test_board(board_dir, original)


class MockSilTcpServer:
    """Lightweight in-process TCP server emulating the SIL CAN bridge for unit tests."""

    def __init__(self, host: str = "127.0.0.1", port: int = 0):
        if host != "127.0.0.1":
            raise ValueError("Mock SIL requires IPv4 loopback")
        self.host = host
        self.port = port
        self.server_socket: Optional[socket.socket] = None
        self.actual_port: int = port
        self.received_frames: list[Tuple[int, bytes]] = []
        self._frames_ready = threading.Condition()
        self.disconnected = threading.Event()
        self.running = False
        self.thread: Optional[threading.Thread] = None
        self._client_socket: Optional[socket.socket] = None
        self._invalid_frame: Optional[ValueError] = None

    def start(self) -> int:
        self.server_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server_socket.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server_socket.bind((self.host, self.port))
        self.actual_port = self.server_socket.getsockname()[1]
        self.server_socket.listen(5)
        self.server_socket.settimeout(0.5)
        self.running = True
        self.thread = threading.Thread(target=self._serve_loop, daemon=True)
        self.thread.start()
        return self.actual_port

    def _serve_loop(self) -> None:
        while self.running:
            try:
                client_sock, _ = self.server_socket.accept()
                client_sock.settimeout(0.5)
                self._client_socket = client_sock
                self.disconnected.clear()
                try:
                    with client_sock:
                        self._handle_client(client_sock)
                except ValueError as exc:
                    self._invalid_frame = exc
                finally:
                    self._client_socket = None
                    self.disconnected.set()
            except (socket.timeout, OSError):
                continue

    def _handle_client(self, sock: socket.socket) -> None:
        buf = bytearray()
        while self.running:
            try:
                data = sock.recv(1024)
                if not data:
                    break
                buf.extend(data)
                while len(buf) >= SIL_CAN_PACKET_SIZE:
                    packet_bytes = bytes(buf[:SIL_CAN_PACKET_SIZE])
                    del buf[:SIL_CAN_PACKET_SIZE]
                    _, arb_id, _, payload = unpack_sil_can_frame(packet_bytes)
                    with self._frames_ready:
                        self.received_frames.append((arb_id, payload))
                        self._frames_ready.notify_all()
            except socket.timeout:
                continue
            except OSError:
                break

    def wait_for_frames(self, count: int, timeout: float = 2.0) -> bool:
        """Wait for complete frames without relying on the TCP reader's scheduling."""
        with self._frames_ready:
            return self._frames_ready.wait_for(lambda: len(self.received_frames) >= count, timeout)

    def wait_for_client(self, timeout: float = 2.0) -> bool:
        """Wait until a client has connected and been accepted."""
        t_end = time.monotonic() + timeout
        while time.monotonic() < t_end:
            if self._client_socket is not None:
                return True
            time.sleep(0.01)
        return False

    def send_frame_to_client(self, arb_id: int, data: bytes) -> bool:
        client = self._client_socket
        if client is None:
            return False
        try:
            packet = pack_sil_can_frame(arb_id, data)
            client.sendall(packet)
            return True
        except OSError:
            return False

    def stop(self) -> None:
        self.running = False
        client = self._client_socket
        if client:
            try:
                client.close()
            except OSError:
                pass
        if self.server_socket:
            try:
                self.server_socket.close()
            except OSError:
                pass
        if self.thread and self.thread.is_alive():
            self.thread.join(timeout=1.0)
            if self.thread.is_alive():
                raise RuntimeError("Mock SIL thread did not stop")
        if self._invalid_frame is not None:
            raise self._invalid_frame
