#!/usr/bin/env python3
"""Cross-platform flashing utility for X19 Embedded.

Locates STM32_Programmer_CLI (standalone or bundled in STM32CubeCLT) across
Windows, macOS, and Linux, and invokes it with proper connection arguments.
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# Allow direct execution from an editor task.
REPO_ROOT = Path(__file__).resolve().parents[1]
if __package__ in (None, ""):
    sys.path.insert(0, str(REPO_ROOT))

from tools.check_prereqs import find_cube_programmer
from tools.rov_cli.discovery import check_probe_board, get_stlink_probes, select_probe


def main() -> int:
    parser = argparse.ArgumentParser(description="Flash STM32 firmware using STM32_Programmer_CLI")
    parser.add_argument("--port", default="SWD", choices=["SWD", "USB1"], help="Target connection interface (default: SWD)")
    parser.add_argument("--serial-number", "-s", help="Choose a specific ST-Link serial number for SWD")
    parser.add_argument("--board", "-b", help="Check the SWD probe label against the MCU in this board configuration")
    parser.add_argument("--file", "-w", required=False, default="", help="Path to firmware image (.elf, .hex, .bin)")
    parser.add_argument("--read-only", action="store_true", help="Read back memory to verify connection without writing")
    args = parser.parse_args()

    if args.port != "SWD" and (args.serial_number is not None or args.board is not None):
        parser.error("--serial-number and --board apply only to SWD.")
    if args.read_only and args.file:
        parser.error("Choose either --read-only or --file.")
    if args.read_only:
        operation = ["-r32", "0x08000000", "16"]
    else:
        if not args.file:
            parser.error("Provide a firmware image with --file.")
        file_path = Path(args.file).resolve()
        if not file_path.is_file():
            parser.error(f"Firmware file not found: {file_path}")
        operation = ["-w", str(file_path), "-v", "-rst"]

    cli = find_cube_programmer()
    if cli is None:
        print("\nERROR: STM32_Programmer_CLI not found on system PATH or default install directories.")
        print("To flash hardware, install STM32CubeCLT (recommended) or STM32CubeProgrammer from ST:")
        print("  https://www.st.com/en/development-tools/stm32cubeclt.html")
        print("  https://www.st.com/en/development-tools/stm32cubeprog.html\n")
        return 1

    cmd = [str(cli), "-c", f"port={args.port}"]
    if args.port == "SWD":
        probe = select_probe(get_stlink_probes(str(cli)), args.serial_number)
        if args.board is not None:
            check_probe_board(probe, args.board)
        cmd.append(f"sn={probe['sn']}")
    cmd.extend(operation)

    print(f"Invoking programmer: {cli}")
    print(f"Executing: {' '.join(cmd)}")
    return subprocess.run(cmd).returncode


if __name__ == "__main__":
    raise SystemExit(main())
