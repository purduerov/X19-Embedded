"""Purdue ROV CLI - SWD Firmware Flasher via ST-Link."""

from __future__ import annotations

import sys

from .config import run_cmd
from .discovery import detect_connected_board, find_stm32programmer_cli, get_stlink_probes


def select_probe(probes: list[dict], probe_sn: str | None = None) -> dict:
    """Select one probe for both board detection and programming."""
    if not probes:
        sys.exit("Error: No ST-Link debug probes detected via USB.")
    serials = [p.get("sn", "").strip() for p in probes]
    if not all(serials) or len(set(serials)) != len(probes):
        sys.exit("Error: Missing or duplicate ST-Link serial number. Cannot select a unique probe.")
    if probe_sn:
        for probe in probes:
            if probe["sn"] == probe_sn:
                return probe
        sys.exit(f"Error: ST-Link probe {probe_sn} was not found.")
    if len(probes) == 1:
        return probes[0]

    print("\nMultiple ST-Link probes detected:")
    for idx, probe in enumerate(probes):
        print(f"  [{idx}] SN: {probe['sn']} ({probe.get('board', 'Unknown Target')})")
    while True:
        try:
            choice = int(input("Select probe index: ").strip())
            if 0 <= choice < len(probes):
                return probes[choice]
            print(f"Error: Invalid index. Must be between 0 and {len(probes) - 1}.")
        except ValueError:
            print("Error: Enter a numeric probe index.")
        except (EOFError, KeyboardInterrupt):
            sys.exit("\nOperation cancelled by user.")


def flash_binary(elf_path: str, probe_sn: str | None = None, *, board: str | None = None) -> str:
    """Flash an ELF binary to target microcontroller via ST-Link programmer."""
    cli_path = find_stm32programmer_cli()
    probe = select_probe(get_stlink_probes(), probe_sn)
    selected_sn = probe["sn"]
    detected, _, name = detect_connected_board([probe])
    # A probe can omit its board name. Reject a known conflict even with
    # --board and recheck the selected serial after the build completes.
    aliases = {"g474_nucleo": "g474", "f411_nucleo": "f411", "zz_can": "g474", "zz": "g474"}
    expected = aliases.get(board, board)
    if detected and expected in ("g474", "f411", "f446", "stm32c5_mx2") and detected != expected:
        sys.exit(f"Error: ST-Link {selected_sn} reports {name}, which does not match board {board}.")

    cmd = [
        cli_path,  # type: ignore
        "-c", "port=SWD", f"sn={selected_sn}", "mode=UR", "reset=HWrst",
        "-d", elf_path,
        "-v",
        "-rst"
    ]
    print(f"\033[1;32m=== Flashing Binary to Target via ST-Link ({selected_sn}) ===\033[0m")
    run_cmd(cmd)
    return selected_sn
