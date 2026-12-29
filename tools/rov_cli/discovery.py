"""Purdue ROV CLI - Hardware, Probes, & Toolchain Discovery."""

from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys

from tools import check_prereqs

from . import config

try:
    import serial
    import serial.tools.list_ports
except ImportError:
    serial = None


def find_stm32programmer_cli(required: bool = True) -> str | None:
    """Use the same installation as the prerequisites check and editor tasks."""
    found = check_prereqs.find_cube_programmer()
    if found:
        return str(found)
    if required:
        sys.exit(
            "Error: 'STM32_Programmer_CLI' could not be found.\n"
            "Please ensure STM32CubeProgrammer or STM32CubeCLT is installed and added to PATH."
        )
    return None


_CUBEMX_CANDIDATES = (
    r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeMX\STM32CubeMX.exe",
    r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeMX\STM32CubeMX.exe",
    "/Applications/STMicroelectronics/STM32CubeMX.app/Contents/MacOs/STM32CubeMX",
    "/Applications/STM32CubeMX.app/Contents/MacOs/STM32CubeMX",
    "/usr/local/STMicroelectronics/STM32CubeMX/STM32CubeMX",
    "/opt/STMicroelectronics/STM32CubeMX/STM32CubeMX",
)


def find_cubemx(required: bool = True) -> str | None:
    """Find STM32CubeMX executable across system PATH and standard ST installation directories."""
    found = shutil.which("STM32CubeMX") or shutil.which("STM32CubeMX.exe")
    if found:
        return found

    localappdata = os.environ.get("LOCALAPPDATA", "")
    if localappdata:
        c = os.path.join(localappdata, "Programs", "STM32CubeMX", "STM32CubeMX.exe")
        if os.path.isfile(c):
            return c

    for c in _CUBEMX_CANDIDATES:
        if os.path.isfile(c):
            return c

    if required:
        sys.exit(
            "Error: 'STM32CubeMX' could not be found.\n"
            "Please ensure STM32CubeMX is installed."
        )
    return None


def find_cubemx2_cli(required: bool = False) -> str | None:
    """Find STM32CubeMX2 'cube' CLI executable across PATH and ST install directories."""
    import glob

    found = shutil.which("cube") or shutil.which("cube.exe")
    if found:
        return found

    candidates: list[str] = []
    localappdata = os.environ.get("LOCALAPPDATA", "")
    if localappdata:
        candidates.extend(
            sorted(
                glob.glob(os.path.join(localappdata, "STMicroelectronics", "STM32CubeMX2_*", ".bin", "cube.exe")),
                reverse=True,
            )
        )

    for pattern in (
        "/Applications/STMicroelectronics/STM32CubeMX2*/.bin/cube",
        "/opt/STMicroelectronics/STM32CubeMX2*/.bin/cube",
    ):
        candidates.extend(sorted(glob.glob(pattern), reverse=True))

    for c in candidates:
        if os.path.isfile(c):
            return c

    if required:
        sys.exit(
            "Error: STM32CubeMX2 'cube' CLI could not be found.\n"
            "Please ensure STM32CubeMX2 is installed."
        )
    return None


def get_stlink_probes(cli_path: str | None = None) -> list[dict]:
    """Scan and enumerate all ST-Link probes connected via USB."""
    cli_path = cli_path or find_stm32programmer_cli(required=False)
    if not cli_path:
        return []
    try:
        res = subprocess.run(
            [cli_path, "-l"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return []

    # Keep incomplete records so a second probe cannot silently become the
    # only choice. A repeated field could belong to a missing record header.
    probes: list[dict[str, str]] = []
    current_probe = None
    for line in res.stdout.splitlines():
        key, sep, value = line.partition(":")
        key = " ".join(key.upper().split()).replace("ST-LINK", "STLINK")
        if re.match(r"^STLINK PROBE\b", key):
            current_probe = {}
            probes.append(current_probe)
            continue
        field = {"STLINK SN": "sn", "BOARD NAME": "board"}.get(key)
        if not field or not sep:
            continue
        if current_probe is None:
            if field != "sn":
                continue
            current_probe = {}
            probes.append(current_probe)
        if field in current_probe:
            sys.exit(f"Error: Ambiguous ST-Link listing. Repeated {key} in one probe record.")
        current_probe[field] = value.strip()
    return probes


def select_probe(probes: list[dict], probe_sn: str | None = None) -> dict:
    """Select one probe for both board detection and programming."""
    if not probes:
        sys.exit("Error: No ST-Link debug probes detected via USB.")
    serials = [p.get("sn", "").casefold() for p in probes]
    if any(not sn or any(c.isspace() for c in sn) for sn in serials) or len(set(serials)) != len(probes):
        sys.exit("Error: Missing or duplicate ST-Link serial number. Cannot select a unique probe.")
    if probe_sn is not None:
        for probe in probes:
            if probe["sn"].casefold() == probe_sn.casefold():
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


def _probe_models(name: str) -> list[str]:
    """Extract MCU labels such as G474, F411RE and STM32C542CCT6."""
    return re.findall(r"(?<![A-Z0-9])(?:STM32[-_ ]?)?([A-Z]\d[A-Z0-9]\d[A-Z0-9]*)", name.upper())


def _matches_mcu(models: list[str], mcu: str) -> bool:
    """Check every reported model, including any package or capacity suffix."""
    part = mcu.upper().removeprefix("STM32")
    for model in models:
        if len(model) == 8 and (model.endswith("X") or part.endswith("X")):
            # CubeMX uses x for the temperature grade in names like F411RETx.
            if part[:7] != model[:7]:
                return False
        elif len(model) not in (4, 6, 8) or not part.startswith(model):
            return False
    return True


def check_probe_board(probe: dict, board: str) -> None:
    """Reject conflicts even when an explicit board bypasses auto-detection."""
    mcu = config.load_config()["boards"].get(board, {}).get("mcu")
    if not mcu:
        sys.exit(f"Error: Board {board} has no configured MCU.")
    name = probe.get("board", "")
    # An external ST-Link may report only its own name, or no board at all.
    if not _matches_mcu(_probe_models(name), mcu):
        sys.exit(f"Error: ST-Link {probe['sn']} reports {name}, which does not match board {board} ({mcu}).")


def detect_connected_board(probes: list[dict] | None = None) -> tuple[str | None, str | None, str | None]:
    """Detect board key (e.g. g474, f411) from connected ST-Link hardware probes.

    Returns (board_key, probe_sn, board_name).
    """
    if probes is None:
        probes = get_stlink_probes()
    if len(probes) != 1:
        return None, None, None
    sn = probes[0].get("sn")
    raw_name = probes[0].get("board", "Unknown Target")
    models = _probe_models(raw_name)
    if models:
        boards = config.load_config()["boards"]
        for key in ("g474", "f411", "f446", "f401", "g431", "stm32c5_mx2"):
            if _matches_mcu(models, boards.get(key, {}).get("mcu", "")):
                return key, sn, raw_name
    return None, sn, raw_name


def match_serial_port(probe_sn: str | None = None) -> str | None:
    """Correlate an ST-Link probe serial number to its CDC-ACM Virtual COM Port."""
    if sys.platform == "darwin" and not probe_sn:
        cu_ports = sorted(glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*"))
        if cu_ports:
            return cu_ports[0]

    if serial is None:
        return None

    ports = list(serial.tools.list_ports.comports())

    # On macOS, /dev/tty.* blocks waiting for DCD; remap to /dev/cu.*
    for p in ports:
        if sys.platform == "darwin" and p.device.startswith("/dev/tty."):
            cu_candidate = p.device.replace("/dev/tty.", "/dev/cu.")
            if os.path.exists(cu_candidate):
                p.device = cu_candidate

    # A requested serial must never silently select somebody else's port.
    if probe_sn:
        matches = [p.device for p in ports if p.serial_number and p.serial_number.casefold() == probe_sn.casefold()]
        return matches[0] if len(matches) == 1 else None

    # 2. Match any STMicroelectronics CDC USB device (VID: 0x0483)
    for port in ports:
        if getattr(port, "vid", None) == 0x0483:
            return port.device

    # 3. Match descriptions or device paths containing STLink, STM32, or usbmodem (macOS)
    for port in ports:
        desc = (port.description or "").lower()
        dev = (port.device or "").lower()
        if "stlink" in desc or "stm32" in desc or "virtual com" in desc or "usbmodem" in desc or "usbmodem" in dev:
            return port.device

    # 4. Fallback for macOS / Linux CDC devices
    for port in ports:
        dev = (port.device or "").lower()
        if "/dev/cu.usb" in dev or "/dev/ttyacm" in dev:
            return port.device

    # 5. Linux /dev/ttyACM* glob fallback
    if sys.platform.startswith("linux"):
        acm_ports = sorted(glob.glob("/dev/ttyACM*"))
        if acm_ports:
            return acm_ports[0]

    return None
