"""Purdue ROV CLI - Serial Terminal Monitor."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import rtt
from .config import REPO_ROOT
from .discovery import check_probe_board, find_stm32programmer_cli, get_stlink_probes, select_probe

try:
    import serial
except ImportError:
    serial = None


def open_monitor(port: str, baud: int, timeout: float | None = None) -> None:
    """Open and stream serial communication with hardware target."""
    if sys.platform == "darwin" and port.startswith("/dev/tty."):
        cu_candidate = port.replace("/dev/tty.", "/dev/cu.")
        if os.path.exists(cu_candidate):
            port = cu_candidate

    if serial is None:
        print("\033[1;33mNotice: 'pyserial' package is not installed.\033[0m")
        if sys.platform == "darwin" or sys.platform.startswith("linux"):
            print(f"You can use native terminal monitor: screen {port} {baud}")
            print("Or install pyserial: pip install pyserial\n")
        sys.exit("Error: 'pyserial' package is required for built-in serial monitor.")

    duration_info = f" (for {timeout}s)" if timeout is not None else " (Ctrl+C to exit)"
    print(f"\033[1;32m=== Opening Serial Monitor on {port} @ {baud} baud{duration_info} ===\033[0m\n")
    try:
        ser = serial.Serial(port, baud, timeout=0.1)
        # CRITICAL for ST-Link V2/V3 USB CDC on macOS, Linux, and Windows:
        # DTR (Data Terminal Ready) and RTS (Request To Send) MUST be asserted.
        # Otherwise, the ST-Link CDC firmware buffers data internally and never flushes over USB.
        ser.dtr = True
        ser.rts = True
        ser.reset_input_buffer()
    except (serial.SerialException, PermissionError) as e:
        err_msg = str(e)
        if "PermissionError" in err_msg or "Access is denied" in err_msg or "Resource temporarily unavailable" in err_msg:
            sys.exit(
                f"\033[1;31mError: Port '{port}' is busy or access is denied.\033[0m\n"
                f"Another program (such as esc-configurator.com in your browser, STM32CubeProgrammer, or another terminal) is currently holding this port.\n"
                f"Please disconnect or close the other program and re-run this command."
            )
        sys.exit(f"Failed to open port {port}: {e}")

    start_time = time.monotonic()
    try:
        while True:
            if timeout is not None and (time.monotonic() - start_time) >= timeout:
                break
            data = ser.read(1024)
            if data:
                sys.stdout.write(data.decode("utf-8", errors="replace"))
                sys.stdout.flush()
    except KeyboardInterrupt:
        print("\n\033[1;33mMonitor session terminated by user.\033[0m")
    finally:
        ser.close()


def _find_rtt_cb_from_elf(elf_path: str | None) -> int | None:
    """Resolve _SEGGER_RTT symbol address from an ELF binary using arm-none-eabi-nm."""
    if elf_path is not None:
        candidate = Path(elf_path)
    else:
        candidate = REPO_ROOT / "boards" / "stm32c5_mx2" / "build" / "debug_GCC_STM32C542CCT6" / "stm32c5_mx2.elf"

    if not candidate.is_file():
        return None

    nm_exe = shutil.which("arm-none-eabi-nm") or shutil.which("arm-none-eabi-nm.exe")
    if not nm_exe:
        gcc_exe = shutil.which("arm-none-eabi-gcc") or shutil.which("arm-none-eabi-gcc.exe")
        if gcc_exe:
            nm_candidate = Path(gcc_exe).with_name("arm-none-eabi-nm.exe" if sys.platform == "win32" else "arm-none-eabi-nm")
            if nm_candidate.is_file():
                nm_exe = str(nm_candidate)
    if not nm_exe:
        return None

    res = subprocess.run([nm_exe, "-n", str(candidate)], capture_output=True, text=True, errors="replace", timeout=15)
    if res.returncode != 0:
        return None

    symbols = [parts[0] for line in res.stdout.splitlines() if len(parts := line.split()) == 3
               and parts[1] in ("d", "D") and parts[2] == "_SEGGER_RTT"]
    if len(symbols) != 1:
        return None
    try:
        return int(symbols[0], 16)
    except ValueError:
        return None


def _swd_read_bytes(cli_path: str, sn: str, addr: int, size: int) -> bytes:
    """Use a fresh destination for every transfer. A previous file cannot satisfy this read."""
    with tempfile.TemporaryDirectory() as td:
        out_file = Path(td) / "memory.bin"
        cmd = [
            cli_path,
            "-c", "port=SWD", f"sn={sn}", "mode=HOTPLUG",
            "-u", f"0x{addr:08X}", f"0x{size:X}", str(out_file),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=15)
        if res.returncode != 0 or not out_file.is_file():
            raise RuntimeError(res.stderr or res.stdout or "STM32_Programmer_CLI upload failed")
        data = out_file.read_bytes()
        if len(data) != size:
            raise RuntimeError(f"expected {size} bytes from SRAM, received {len(data)}")
        return data


def _swd_write_u32(cli_path: str, sn: str, addr: int, val: int) -> None:
    """Write a 32-bit word to target memory over SWD in HOTPLUG mode."""
    cmd = [
        cli_path,
        "-c", "port=SWD", f"sn={sn}", "mode=HOTPLUG",
        "-w32", f"0x{addr:08X}", f"0x{val:08X}",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, errors="replace", timeout=15)
    if res.returncode != 0:
        raise RuntimeError(res.stderr or res.stdout or "STM32_Programmer_CLI write32 failed")


def _read_rtt(cli_path: str, sn: str, cb_addr: int) -> None:
    """Acknowledge only data observed in a stable, complete C542 up-buffer."""
    def read_block() -> rtt.UpBuffer:
        return rtt.UpBuffer.decode(cb_addr, _swd_read_bytes(cli_path, sn, cb_addr, rtt.BLOCK_SIZE))

    before = read_block()
    if not before.available:
        return
    ring = _swd_read_bytes(cli_path, sn, before.address, rtt.RING_SIZE)
    data = before.contents(ring, read_block())
    sys.stdout.write(data.decode("utf-8", errors="replace"))
    sys.stdout.flush()
    _swd_write_u32(cli_path, sn, cb_addr + rtt.READ_OFFSET, before.write)


def open_rtt_monitor(elf_path: str | None = None, probe_sn: str | None = None, timeout: float | None = None) -> None:
    """Stream C542 terminal data. A successful read advances the target's read offset."""
    try:
        # An explicit image is a constraint. Validate it before probe discovery.
        if elf_path is not None:
            cb_addr = _find_rtt_cb_from_elf(elf_path)
            if cb_addr is None:
                raise ValueError(f"cannot resolve one initialized _SEGGER_RTT symbol in {elf_path}")
            rtt.check_address(cb_addr)
        cli_path = find_stm32programmer_cli()
        assert cli_path is not None
        probe = select_probe(get_stlink_probes(cli_path), probe_sn)
        check_probe_board(probe, "stm32c5_mx2")
        sn = probe["sn"]
        if elf_path is None:
            cb_addr = _find_rtt_cb_from_elf(None)
            if cb_addr is None:
                print("Scanning target SRAM for _SEGGER_RTT...")
                cb_addr = rtt.locate(_swd_read_bytes(cli_path, sn, rtt.RAM_START, rtt.RAM_SIZE))
            rtt.check_address(cb_addr)
        print(f"C542 RTT on ST-Link {sn} at 0x{cb_addr:08X}. Reads advance the target's read offset.")

        start_time = time.monotonic()
        while timeout is None or time.monotonic() - start_time < timeout:
            _read_rtt(cli_path, sn, cb_addr)
            time.sleep(0.15)
    except KeyboardInterrupt:
        print("\nRTT monitor session terminated by user.")
    except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"RTT monitor stopped. {exc}")
