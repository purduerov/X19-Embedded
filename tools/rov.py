#!/usr/bin/env python3
"""Purdue ROV Unified Developer Interface (rov CLI).

Automates multi-target embedded monorepo build, flash, test, and monitoring tasks.

This module provides the top-level CLI façade, delegating to the modular
tools.rov_cli package.
"""

from __future__ import annotations

import sys
from pathlib import Path

# The editable entry point exposes only tools. Like the direct launchers it
# needs this checkout's tests and bootloader modules, even from another cwd.
_checkout = str(Path(__file__).resolve().parents[1])
if sys.path[:1] != [_checkout]:
    sys.path.insert(0, _checkout)

from tools.rov_cli import (
    CONFIG_PATH,
    REPO_ROOT,
    build_target,
    detect_connected_board,
    find_cubemx,
    find_stm32programmer_cli,
    flash_binary,
    generate_cubemx,
    get_stlink_probes,
    load_config,
    main,
    match_serial_port,
    open_monitor,
    run_cmd,
)

__all__ = [
    "CONFIG_PATH",
    "REPO_ROOT",
    "build_target",
    "detect_connected_board",
    "find_cubemx",
    "find_stm32programmer_cli",
    "flash_binary",
    "generate_cubemx",
    "get_stlink_probes",
    "load_config",
    "main",
    "match_serial_port",
    "open_monitor",
    "run_cmd",
]

if __name__ == "__main__":
    main()
