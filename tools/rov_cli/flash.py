"""Purdue ROV CLI - SWD Firmware Flasher via ST-Link."""

from __future__ import annotations

from .config import run_cmd
from .discovery import check_probe_board, find_stm32programmer_cli, get_stlink_probes, select_probe


def flash_binary(elf_path: str, probe_sn: str | None = None, *, board: str | None = None) -> str:
    """Flash an ELF binary to target microcontroller via ST-Link programmer."""
    cli_path = find_stm32programmer_cli()
    assert cli_path is not None
    probe = select_probe(get_stlink_probes(cli_path), probe_sn)
    selected_sn = probe["sn"]
    if board is not None:
        check_probe_board(probe, board)

    cmd = [
        cli_path,
        "-c", "port=SWD", f"sn={selected_sn}", "mode=UR", "reset=HWrst",
        "-d", elf_path,
        "-v",
        "-rst"
    ]
    print(f"\033[1;32m=== Flashing Binary to Target via ST-Link ({selected_sn}) ===\033[0m")
    run_cmd(cmd)
    return selected_sn
