#!/usr/bin/env python3
"""Purdue ROV Unified Developer Interface (rov CLI).

Automates multi-target embedded monorepo build, flash, test, and monitoring tasks.

This module provides the top-level CLI façade, delegating to the modular
tools.rov_cli package.
"""

from __future__ import annotations

import sys
from pathlib import Path

# The shell, PowerShell and VS Code launchers execute this file by path.
# Make its package importable even when the caller is outside the checkout.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tools.rov_cli import (
    CONFIG_PATH,
    REPO_ROOT,
    build_target,
    clean_stray_parent_cache,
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
    "clean_stray_parent_cache",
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
