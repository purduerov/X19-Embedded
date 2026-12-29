"""Purdue ROV CLI - Serial Terminal Monitor."""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from .config import REPO_ROOT
from .discovery import find_stm32programmer_cli, get_stlink_probes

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

    duration_info = f" (for {timeout}s)" if timeout else " (Ctrl+C to exit)"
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
    if elf_path:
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

    res = subprocess.run([nm_exe, "-n", str(candidate)], capture_output=True, text=True, errors="replace")
    if res.returncode != 0:
        return None

    for line in res.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[2] == "_SEGGER_RTT":
            try:
                return int(parts[0], 16)
            except ValueError:
                return None
    return None


def _swd_read_bytes(cli_path: str, sn: str, addr: int, size: int, out_file: Path) -> bytes:
    """Read memory bytes from target over SWD in HOTPLUG mode."""
    cmd = [
        cli_path,
        "-c", "port=SWD", f"sn={sn}", "mode=HOTPLUG",
        "-u", f"0x{addr:08X}", f"0x{size:X}", str(out_file),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if res.returncode != 0 or not out_file.is_file():
        raise RuntimeError(res.stderr or res.stdout or "STM32_Programmer_CLI upload failed")
    return out_file.read_bytes()


def _swd_write_u32(cli_path: str, sn: str, addr: int, val: int) -> None:
    """Write a 32-bit word to target memory over SWD in HOTPLUG mode."""
    cmd = [
        cli_path,
        "-c", "port=SWD", f"sn={sn}", "mode=HOTPLUG",
        "-w32", f"0x{addr:08X}", f"0x{val:08X}",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
    if res.returncode != 0:
        raise RuntimeError(res.stderr or res.stdout or "STM32_Programmer_CLI write32 failed")


def _scan_rtt_cb_sram(cli_path: str, sn: str, tmp_dir: Path) -> int | None:
    """Scan 64 KB STM32C542 SRAM (0x20000000) for the SEGGER RTT control block magic."""
    sram_file = tmp_dir / "sram.bin"
    data = _swd_read_bytes(cli_path, sn, 0x20000000, 0x10000, sram_file)
    idx = data.find(b"SEGGER RTT\x00\x00\x00\x00\x00\x00")
    if idx < 0:
        return None
    return 0x20000000 + idx


def open_rtt_monitor(elf_path: str | None = None, probe_sn: str | None = None, timeout: float | None = None) -> None:
    """Stream SEGGER RTT output from target SRAM over ST-Link SWD (no UART/VCP needed)."""
    cli_path = find_stm32programmer_cli()
    assert cli_path is not None

    probes = get_stlink_probes()
    if not probes:
        sys.exit("\033[1;31mError: No ST-Link debug probes detected via USB.\033[0m")

    selected_sn = probe_sn
    if not selected_sn:
        if len(probes) == 1:
            selected_sn = probes[0]["sn"]
        else:
            print("\nMultiple ST-Link probes detected:")
            for idx, p in enumerate(probes):
                print(f"  [{idx}] SN: {p['sn']} ({p.get('board', 'Unknown Target')})")
            try:
                choice = int(input("Select probe index: ").strip())
                selected_sn = probes[choice]["sn"]
            except (ValueError, IndexError, EOFError, KeyboardInterrupt):
                sys.exit("\nOperation cancelled by user.")

    duration_info = f" (for {timeout}s)" if timeout else " (Ctrl+C to exit)"
    print(f"\033[1;32m=== Opening RTT-over-SWD Monitor via ST-Link ({selected_sn}){duration_info} ===\033[0m")

    with tempfile.TemporaryDirectory() as td:
        tmp_dir = Path(td)
        cb_addr = _find_rtt_cb_from_elf(elf_path)
        if cb_addr is None:
            print("Scanning target SRAM for _SEGGER_RTT...")
            cb_addr = _scan_rtt_cb_sram(cli_path, selected_sn, tmp_dir)

        if cb_addr is None:
            sys.exit(
                "\033[1;31mError: _SEGGER_RTT control block not found in ELF or target SRAM.\033[0m\n"
                "Ensure the firmware links platform_rtt.c and calls printf()."
            )

        print(f"Attached to _SEGGER_RTT @ 0x{cb_addr:08X}\n")
        desc_file = tmp_dir / "desc.bin"
        buf_file = tmp_dir / "buf.bin"

        start_time = time.monotonic()
        try:
            while True:
                if timeout is not None and (time.monotonic() - start_time) >= timeout:
                    break

                desc_bytes = _swd_read_bytes(cli_path, selected_sn, cb_addr + 24, 24, desc_file)
                if len(desc_bytes) < 24:
                    time.sleep(0.15)
                    continue

                _, buf_ptr, buf_size, wr_off, rd_off, _ = struct.unpack("<6I", desc_bytes[:24])
                if buf_size > 0 and buf_ptr != 0 and wr_off < buf_size and rd_off < buf_size and wr_off != rd_off:
                    ring = _swd_read_bytes(cli_path, selected_sn, buf_ptr, buf_size, buf_file)
                    if wr_off > rd_off:
                        chunk = ring[rd_off:wr_off]
                    else:
                        chunk = ring[rd_off:] + ring[:wr_off]

                    if chunk:
                        sys.stdout.write(chunk.decode("utf-8", errors="replace"))
                        sys.stdout.flush()

                    _swd_write_u32(cli_path, selected_sn, cb_addr + 40, wr_off)

                time.sleep(0.15)
        except KeyboardInterrupt:
            print("\n\033[1;33mRTT monitor session terminated by user.\033[0m")
