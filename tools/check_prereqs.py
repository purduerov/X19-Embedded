#!/usr/bin/env python3
"""
Report which X19 build/flash prerequisites are reachable, and how to get the
missing ones. Read-only: it installs nothing and writes nothing.

Run it from the VS Code task palette ("Check: Prerequisites") or directly:

    python tools/check_prereqs.py

Python rather than a shell script, deliberately: the same check then runs
unmodified on Windows (PowerShell or cmd), macOS and Linux, and VS Code's task
runner does not need a particular shell to be configured first.

Exits 0 when every REQUIRED tool is present, 1 otherwise, so a new teammate can
gate their own onboarding on it.
"""

from __future__ import annotations

import argparse
import glob
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def platform_key() -> str:
    """Canonical platform name.

    ``sys.platform`` is "win32" on Windows, "darwin" on macOS and "linux" on
    Linux -- NOT the capitalised names used as the keys below. Keying the tables
    off sys.platform directly silently matches nothing on every platform, which
    would make the CubeProgrammer default-path probe never run and report a
    correctly installed programmer as missing.
    """
    if sys.platform.startswith("win"):
        return "Windows"
    if sys.platform == "darwin":
        return "Darwin"
    return "Linux"

# Standard search paths and patterns for tools that may be installed but not yet on active PATH.
ARM_GCC_SEARCH_PATTERNS = {
    "Windows": [
        r"C:\Program Files (x86)\Arm GNU Toolchain arm-none-eabi\*\bin\arm-none-eabi-gcc.exe",
        r"C:\Program Files\Arm GNU Toolchain arm-none-eabi\*\bin\arm-none-eabi-gcc.exe",
        r"C:\Program Files (x86)\GNU Arm Embedded Toolchain\*\bin\arm-none-eabi-gcc.exe",
        r"C:\Program Files\GNU Arm Embedded Toolchain\*\bin\arm-none-eabi-gcc.exe",
        r"C:\ST\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-gcc.exe",
        r"C:\ST\STM32CubeCLT*\GNU-tools-arm-embedded\bin\arm-none-eabi-gcc.exe",
        r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-gcc.exe",
        r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeCLT*\GNU-tools-for-STM32\bin\arm-none-eabi-gcc.exe",
    ],
    "Darwin": [
        "/opt/homebrew/bin/arm-none-eabi-gcc",
        "/usr/local/bin/arm-none-eabi-gcc",
        "/Applications/ArmGNUToolchain/*/arm-none-eabi/bin/arm-none-eabi-gcc",
        "/opt/ST/STM32CubeCLT*/GNU-tools-for-STM32/bin/arm-none-eabi-gcc",
        "/opt/ST/STM32CubeCLT*/GNU-tools-arm-embedded/bin/arm-none-eabi-gcc",
    ],
    "Linux": [
        "/opt/arm-none-eabi/bin/arm-none-eabi-gcc",
        "/opt/st/stm32cubeclt*/GNU-tools-for-STM32/bin/arm-none-eabi-gcc",
        "/opt/st/stm32cubeclt*/GNU-tools-arm-embedded/bin/arm-none-eabi-gcc",
        "/usr/bin/arm-none-eabi-gcc",
    ],
}

CUBE_PROGRAMMER_PATTERNS = {
    "Windows": [
        Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
        / "STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI.exe",
        Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        / "STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI.exe",
        r"C:\ST\STM32CubeCLT*\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
        r"C:\ST\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
        r"C:\Program Files\STMicroelectronics\STM32Cube\STM32CubeCLT*\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
        r"C:\Program Files (x86)\STMicroelectronics\STM32Cube\STM32CubeCLT*\STM32CubeProgrammer\bin\STM32_Programmer_CLI.exe",
    ],
    "Darwin": [
        Path("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI"),
        Path("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOs/bin/STM32_Programmer_CLI"),
        Path("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOS/bin/STM32_Programmer_CLI"),
        Path("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOs/STM32_Programmer_CLI"),
        Path("/Applications/STMicroelectronics/STM32Cube/STM32CubeProgrammer/STM32CubeProgrammer.app/Contents/MacOS/STM32_Programmer_CLI"),
        Path("/Applications/STM32CubeProgrammer.app/Contents/MacOs/bin/STM32_Programmer_CLI"),
        Path("/Applications/STM32CubeProgrammer.app/Contents/MacOS/bin/STM32_Programmer_CLI"),
        Path("/Applications/STM32CubeProgrammer.app/Contents/MacOs/STM32_Programmer_CLI"),
        Path("/Applications/STM32CubeProgrammer.app/Contents/MacOS/STM32_Programmer_CLI"),
        Path.home() / "Applications/STM32CubeProgrammer.app/Contents/MacOs/bin/STM32_Programmer_CLI",
        Path("/opt/homebrew/bin/STM32_Programmer_CLI"),
        Path("/usr/local/bin/STM32_Programmer_CLI"),
        "/opt/ST/STM32CubeCLT*/STM32CubeProgrammer/bin/STM32_Programmer_CLI",
    ],
    "Linux": [
        Path("/opt/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI"),
        Path("/opt/st/stm32cubeprogrammer/bin/STM32_Programmer_CLI"),
        Path("/usr/local/STMicroelectronics/STM32Cube/STM32CubeProgrammer/bin/STM32_Programmer_CLI"),
        Path("/usr/local/bin/STM32_Programmer_CLI"),
        "/opt/st/stm32cubeclt*/STM32CubeProgrammer/bin/STM32_Programmer_CLI",
        "/opt/ST/STM32CubeCLT*/STM32CubeProgrammer/bin/STM32_Programmer_CLI",
    ],
}

# Keep the target Newlib libraries explicit. The C++ gateway runs on the host.
LINUX_ARM_INSTALL = (
    "sudo", "apt-get", "install", "-y", "--no-install-recommends",
    "gcc-arm-none-eabi", "binutils-arm-none-eabi", "libnewlib-arm-none-eabi",
)

INSTALL_HINTS = {
    "clang": "Install Clang with its C++ driver for the host SIL presets.",
    "cmake": (
        "REQUIRED to configure. Install CMake 3.22 or newer:\n"
        "           brew install cmake | apt install cmake | choco install cmake"
    ),
    "ninja": (
        "REQUIRED as the CMake generator:\n"
        "           brew install ninja | apt install ninja-build | choco install ninja"
    ),
    "arm-none-eabi-gcc": (
        "Use the Arm GNU Toolchain with Newlib and its nano and nosys specs.\n"
        "           macOS:   brew install --cask gcc-arm-embedded\n"
        f"           Linux:   {' '.join(LINUX_ARM_INSTALL)}\n"
        "           Windows: choco install gcc-arm-embedded  (or winget install Arm.GnuArmEmbeddedToolchain)"
    ),
    "STM32_Programmer_CLI": (
        "REQUIRED to flash physical targets. Install STM32CubeProgrammer or STM32CubeCLT:\n"
        "           Download from st.com: https://www.st.com/en/development-tools/stm32cubeprog.html"
    ),
    "python": "REQUIRED for the host SIL suites and the declarative rov CLI",
    "pyserial": (
        "REQUIRED for rov CLI serial monitor and USB CDC device detection:\n"
        "           pip install -r requirements.txt  (or pip install pyserial)"
    ),
    "streamlit": (
        "optional, dashboard tests only:\n"
        "           python -m pip install \"streamlit>=1.40,<2\""
    ),
    "clang-format": (
        "optional, automated C/C++ code formatting ('rov format'):\n"
        "           Windows: winget install LLVM.LLVM | choco install llvm\n"
        "           Linux:   sudo apt install clang-format\n"
        "           macOS:   brew install clang-format"
    ),
    "ccache": (
        "optional, compiler cache for fast rebuilds across targets:\n"
        "           Windows: choco install ccache | winget install ccache\n"
        "           Linux:   sudo apt install ccache\n"
        "           macOS:   brew install ccache"
    ),
}



def _first_line(argv: list[str]) -> str:
    try:
        out = subprocess.run(
            argv, capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, UnicodeError, subprocess.SubprocessError):
        return ""
    if out.returncode:
        return ""
    lines = (out.stdout.strip() or out.stderr.strip()).splitlines()
    return lines[0] if lines else ""


def _missing_runtime(gcc: Path, targets: set[tuple[str, str]]) -> list[str]:
    """Ask GCC for the files selected by each distinct root Arm ABI."""
    missing = []
    for cpu, fpu in sorted(targets):
        flags = [str(gcc), f"-mcpu={cpu}", "-mthumb"]
        if fpu:
            flags.extend([f"-mfpu={fpu}", "-mfloat-abi=hard"])
        for name in ("nano.specs", "nosys.specs", "libc_nano.a", "libnosys.a"):
            result = _first_line([*flags, f"-print-file-name={name}"])
            if not result or result == name or not Path(result).is_file():
                missing.append(f"{cpu} {name}")
    return missing


def _find_installed(patterns: list[str | Path]) -> Path | None:
    """Keep location priority and compare version numbers within each location."""
    for entry in patterns:
        matches = [entry] if isinstance(entry, Path) else map(Path, glob.glob(entry))
        for path in sorted(matches, key=lambda p: tuple(map(int, re.findall(r"\d+", str(p)))), reverse=True):
            if path.is_file() and os.access(path, os.X_OK):
                return path
    return None


def find_arm_gcc() -> tuple[Path | None, bool]:
    on_path = shutil.which("arm-none-eabi-gcc")
    if on_path:
        return Path(on_path), True
    return _find_installed(ARM_GCC_SEARCH_PATTERNS.get(platform_key(), [])), False


def find_cube_programmer() -> Path | None:
    on_path = shutil.which("STM32_Programmer_CLI") or shutil.which("STM32_Programmer_CLI.exe")
    if on_path:
        return Path(on_path)
    return _find_installed(CUBE_PROGRAMMER_PATTERNS.get(platform_key(), []))


def find_llvm_tool(name: str) -> Path | None:
    """Use the same LLVM installation for diagnostics, formatting and lint."""
    if path := shutil.which(name):
        return Path(path)
    platform = platform_key()
    if platform == "Windows":
        directories = [r"C:\msys64\ucrt64\bin", r"C:\Program Files\LLVM\bin", r"C:\Program Files (x86)\LLVM\bin"]
        name += ".exe"
    else:
        directories = ["/usr/bin", "/usr/local/bin"]
        if platform == "Darwin":
            directories += ["/opt/homebrew/bin", "/opt/homebrew/opt/llvm/bin", "/usr/local/opt/llvm/bin"]
    return _find_installed([Path(directory) / name for directory in directories])


def toml_parser():
    """Check the same interpreter and TOML dependency used to load rov.toml."""
    if sys.version_info < (3, 10):
        raise RuntimeError("Requires Python 3.10 or newer")
    if sys.version_info >= (3, 11):
        import tomllib

        return tomllib
    try:
        import tomli
    except ImportError as exc:
        raise RuntimeError("Python 3.10 needs tomli. Run python -m pip install -r requirements.txt") from exc
    return tomli


def _has_module(name: str) -> bool:
    try:
        import importlib.util

        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _check_tools(scope: str) -> dict:
    tools = {}

    def record(name, detail="", *, path=None, error="", required=True):
        tools[name] = {
            "required": required, "ok": not error, "detail": detail, "error": error,
            "path": str(path) if path else None,
        }

    targets = set()
    try:
        project = json.loads((REPO_ROOT / "CMakePresets.json").read_text(encoding="utf-8"))
        minimum = project["cmakeMinimumRequired"]
        cmake_min = tuple(int(minimum[key]) for key in ("major", "minor", "patch"))
        if scope != "host":
            for preset in project["configurePresets"]:
                settings = preset.get("cacheVariables", {})
                if cpu := settings.get("X19_ARM_CPU"):
                    targets.add((cpu, settings.get("X19_ARM_FPU", "")))
            if not targets:
                raise ValueError("No Arm CPU configured")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        record("CMakePresets.json", error=f"Cannot read project requirements ({exc})")
        cmake_min = None

    def command(name, path, *, required=True):
        if not path:
            record(name, error="Executable not found", required=required)
            return
        version = _first_line([str(path), "--version"])
        error = ""
        if not version:
            error = "--version failed or printed no version"
        elif cmake_min and name in ("cmake", "ctest"):
            match = re.search(r"\b(\d+)\.(\d+)\.(\d+)\b", version)
            if not match or tuple(map(int, match.groups())) < cmake_min:
                error = f"Requires {'.'.join(map(str, cmake_min))} or newer, found {version}"
        record(name, version, path=path, error=error, required=required)

    for name in ("cmake", "ctest", "ninja", "clang", "clang++"):
        command(name, shutil.which(name))
    python_error = ""
    try:
        toml_parser()
    except RuntimeError as exc:
        python_error = str(exc)
    record("python", sys.version.split()[0], path=sys.executable, error=python_error)

    if scope != "host":
        gcc, on_path = find_arm_gcc()
        command("arm-none-eabi-gcc", gcc)
        if gcc and not on_path:
            tools["arm-none-eabi-gcc"]["detail"] += f" (add {gcc.parent} to PATH)"
        if cmake_min and gcc and tools["arm-none-eabi-gcc"]["ok"]:
            missing = _missing_runtime(gcc, targets)
            record("arm-runtime", "Arm specs and Newlib", error=", ".join(missing))
        # Offline ELF checks call the binutils by name, independently of CMake.
        for tool in ("g++", "nm", "objcopy", "objdump", "size"):
            name = f"arm-none-eabi-{tool}"
            command(name, shutil.which(name))

    if scope == "full":
        # Check installation only. Never enumerate devices or launch a programmer.
        programmer = find_cube_programmer()
        record("STM32_Programmer_CLI", str(programmer or ""), path=programmer,
               error="" if programmer else "Executable not found")
        try:
            import serial.tools.list_ports
        except ImportError:
            record("pyserial", error="Serial monitor module unavailable")
        else:
            record("pyserial", getattr(serial, "__version__", "installed"))

    for package, module in (("streamlit", "streamlit"), ("python-can", "can"), ("cantools", "cantools")):
        if _has_module(module):
            record(package, "Module found", required=False)
        else:
            record(package, error="Module not found", required=False)

    command("clang-format", find_llvm_tool("clang-format"), required=False)
    command("ccache", shutil.which("ccache"), required=False)
    failed = [name for name, info in tools.items() if not info["ok"] and info["required"]]
    optional = [name for name, info in tools.items() if not info["ok"] and not info["required"]]
    return {"scope": scope, "ok": not failed, "tools": tools, "failed_required": failed, "failed_optional": optional}


def main(*, build_only: bool = False, host_only: bool = False, compact: bool = False, json_output: bool = False) -> int:
    scope = "host" if host_only else "build" if build_only else "full"
    report = _check_tools(scope)
    result = 0 if report["ok"] else 1
    if json_output:
        print(json.dumps(report, separators=(",", ":")))
        return result

    failed, optional = report["failed_required"], report["failed_optional"]
    if compact or os.getenv("ROV_COMPACT") == "1":
        status = "passed" if report["ok"] else "failed"
        print(f"{scope.capitalize()} prerequisites {status} ({len(failed)} required and {len(optional)} optional unavailable).")
        for name in failed:
            print(f"  {name}  {report['tools'][name]['error']}")
        return result

    title = {"host": "host SIL", "build": "build", "full": "build and flash"}[scope]
    print(f"\nX19 Embedded - {title} prerequisites\n{'=' * 45}\n")
    hints = {}
    for name, row in report["tools"].items():
        if row["ok"]:
            print(f"  [ ok ]   {name:<23} {row['detail']}")
        else:
            tag = "MISS" if row["required"] else "opt"
            print(f"  [{tag:>4}]   {name:<23} {row['error']}")
            key = {"clang++": "clang", "ctest": "cmake"}.get(name, name)
            if name.startswith("arm-none-eabi-") or name == "arm-runtime":
                key = "arm-none-eabi-gcc"
            if key in INSTALL_HINTS:
                hints[key] = INSTALL_HINTS[key]
    for key, hint in hints.items():
        print(f"\n{key}  {hint}")
    if failed:
        print(f"\n{len(failed)} required tool(s) unavailable ({', '.join(failed)}).")
    else:
        print("\nAll required tools are present.")
        if optional:
            print(f"{len(optional)} optional item(s) unavailable ({', '.join(optional)}).")
        print("Run ./rov test --compact for the native SIL suite.")
    return result


def add_arguments(parser: argparse.ArgumentParser) -> None:
    scope = parser.add_mutually_exclusive_group()
    scope.add_argument("--host-only", action="store_true", help="Check only the native SIL environment")
    scope.add_argument("--build-only", action="store_true", help="Check native and ARM builds without hardware tools")
    parser.add_argument("--compact", action="store_true", help="Summarize and show only required failures")
    parser.add_argument("--json", action="store_true", help="Print one JSON report with tool paths and failures")


def from_args(args: argparse.Namespace) -> int:
    return main(build_only=args.build_only, host_only=args.host_only, compact=args.compact, json_output=args.json)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check X19 development prerequisites")
    add_arguments(parser)
    raise SystemExit(from_args(parser.parse_args()))
