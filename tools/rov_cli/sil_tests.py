"""Run private Python SIL tests against one specific native build."""

from __future__ import annotations

import fnmatch
import os
import sys
from pathlib import Path

from .python_tests import run_checked

PATTERNS = {
    "all": "test_*.py",
    "bridge": "test_companion_link.py",
    "companion": "test_full_system_sil.py",  # Optional multi-repository workspace.
    "dashboard": "test_dashboard_*.py",
    "gateway": "test_gateway.py",
    "protocol": "test_protocol_roundtrip.py",
    "stimulus": "test_stimulus_*.py",
    "soak": "test_soak.py",
    "hil": "test_hil_safety.py",  # Mock bus and clock only.
}

# Standard library only. Run the same private socket tests locally and on Windows.
LOOPBACK = (
    "test_gateway",
    "test_companion_link",
    "test_protocol_roundtrip",
    "test_soak",
    "test_stimulus_flows.TestEngineOwnership",
    "test_dashboard_control",
)

# A complete suite can still exceed the count floor after losing both dashboard
# modules. Require actual cases from each component on unfiltered runs.
MIN_FULL_SUITE = 250
REQUIRED_MODULES = (
    "test_companion_link", "test_dashboard_app", "test_dashboard_control",
    "test_gateway", "test_hil_safety", "test_protocol_roundtrip", "test_soak",
    "test_stimulus_cli", "test_stimulus_flows",
)


def selected_server(root: Path, build_dir: str) -> Path | None:
    """Do not fall back to another preset or an old environment override."""
    executable = root / build_dir / "tests" / ("sil_bridge_server.exe" if os.name == "nt" else "sil_bridge_server")
    if not executable.is_file() or not os.access(executable, os.X_OK):
        print(f"Missing or non-executable SIL server at {executable}", file=sys.stderr)
        return None
    return executable


def run(root: Path, build_dir: str, group: str, contains: str, compact: bool, *, list_tests: bool = False) -> bool:
    from unittest.mock import patch

    engine = ""
    if not list_tests:
        executable = selected_server(root, build_dir)
        if executable is None:
            return False
        engine = str(executable)

    required = set()
    if group == "loopback":
        required = {name.partition(".")[0] for name in LOOPBACK}
    elif "*" in PATTERNS[group]:
        required = set(fnmatch.filter(REQUIRED_MODULES, PATTERNS[group].removesuffix(".py")))

    def load_suite(loader):
        if group == "loopback":
            return loader.loadTestsFromNames([f"tests.sil_stimulus.{name}" for name in LOOPBACK])
        if group == "companion":
            # This directory is intentionally outside single-repo discovery.
            start = top = root / "tests/sil_companion_bridge"
        else:
            start = root / "tests/sil_stimulus"
            top = root
        return loader.discover(str(start), pattern=PATTERNS[group], top_level_dir=str(top))

    with patch.dict(os.environ, X19_SIL_SERVER=engine):
        return run_checked(load_suite, group, contains, compact, required=required, list_tests=list_tests,
                           minimum=MIN_FULL_SUITE if group == "all" else 1)
