"""Purdue ROV CLI - Automated Code Formatting with clang-format."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

CLANG_FORMAT_PATHS = [
    Path(r"C:\msys64\ucrt64\bin\clang-format.exe"),
    Path(r"C:\Program Files\LLVM\bin\clang-format.exe"),
    Path(r"C:\Program Files (x86)\LLVM\bin\clang-format.exe"),
    Path("/usr/bin/clang-format"),
    Path("/usr/local/bin/clang-format"),
    Path("/opt/homebrew/bin/clang-format"),
    Path("/opt/homebrew/opt/llvm/bin/clang-format"),
    Path("/usr/local/opt/llvm/bin/clang-format"),
]

PROJECT_SOURCE_DIRS = [
    "nodes",
    "shared",
    "drivers",
    "services",
    "boards",
    "sandbox",
    "tests",
    "tools/pi_gateway",
]

EXCLUDE_SEGMENTS = {
    "Drivers",
    "Middlewares",
    "build",
    "build-native",
    "build-test",
    "build-host",
    "build-native-coverage",
    ".git",
    ".agents",
    ".venv",
    "venv",
    "unity",
    "stm32c5xx_dfp",
    "stm32c5xx_drivers",
    "arch",
    "utilities",
    "generated",
    "user_modifiable",
    ".settings",
}

VALID_EXTENSIONS = {".c", ".h", ".cpp", ".hpp"}


def find_llvm_tool(name: str) -> Path | None:
    """Look for a clang utility on PATH and in common LLVM installations."""
    if path := shutil.which(name):
        return Path(path)
    for formatter in CLANG_FORMAT_PATHS:
        candidate = Path(str(formatter).replace("clang-format", name))
        if candidate.is_file():
            return candidate
    return None


def find_clang_format() -> Path | None:
    return find_llvm_tool("clang-format")


def is_excluded(path: Path) -> bool:
    """Compare only paths inside the checkout, even under a parent called build."""
    relative = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
    return any(part in EXCLUDE_SEGMENTS or part.startswith("build-") for part in relative.parts)


def _checkout_path(path: Path) -> Path:
    """Check resolved parents too, before any in-place formatter can start."""
    resolved = path.resolve()
    if not resolved.is_relative_to(REPO_ROOT):
        raise OSError(f"Format path is outside the checkout: {path}")
    return resolved


def collect_format_files(paths: list[str] | None = None) -> list[Path]:
    """Skip generated trees before walking them. Never follow file symlinks."""
    files: set[Path] = set()
    for name in paths or PROJECT_SOURCE_DIRS:
        requested = REPO_ROOT / name
        path = _checkout_path(requested)
        if requested.is_symlink() or is_excluded(path):
            continue
        if path.is_file():
            if path.suffix.lower() in VALID_EXTENSIONS:
                files.add(path)
            continue
        if not path.is_dir():
            if paths:
                raise FileNotFoundError(f"Path does not exist: {name}")
            continue
        for parent, dirs, names in os.walk(path):
            folder = Path(parent)
            dirs[:] = [d for d in dirs if not is_excluded(folder / d) and not (folder / d).is_symlink()]
            for filename in names:
                source = folder / filename
                if source.suffix.lower() in VALID_EXTENSIONS and not source.is_symlink() and source.is_file():
                    files.add(_checkout_path(source))
    return sorted(files)


@dataclass
class FormatResult:
    count: int = 0
    violations: dict[Path, int] = field(default_factory=dict)
    error: str = ""
    status: int = 0


def format_files(check_only: bool, paths: list[str] | None = None) -> FormatResult:
    """Run the formatter without printing, for both the format and lint commands."""
    clang_fmt = find_clang_format()
    if not clang_fmt:
        return FormatResult(error="clang-format executable not found on PATH or standard install paths.", status=1)
    config_file = REPO_ROOT / ".clang-format"
    if not config_file.is_file():
        return FormatResult(error=f".clang-format configuration file not found at {config_file}", status=1)
    try:
        target_files = collect_format_files(paths)
    except OSError as exc:
        return FormatResult(error=str(exc), status=1)
    if not target_files:
        return FormatResult(error="No C/C++ source files found matching target criteria.", status=1)

    result = FormatResult(count=len(target_files))
    flags = ["--dry-run", "--Werror", "--ferror-limit=1"] if check_only else ["-i"]
    # Keep within the Windows command line length limit.
    for i in range(0, len(target_files), 50):
        batch = target_files[i : i + 50]
        batch_args = [str(f.resolve()) for f in batch]
        try:
            res = subprocess.run(
                [str(clang_fmt), *flags, *batch_args], cwd=REPO_ROOT, capture_output=True, text=True, errors="replace"
            )
        except OSError as exc:
            result.error = str(exc)
            result.status = 1
            return result
        if not res.returncode:
            continue
        result.status = res.returncode
        if check_only:
            # Match complete paths, including spaces and Windows drive letters.
            bad = re.findall(r"^(.+):(\d+):\d+: error: .*\[-Wclang-format-violations\]", res.stderr, re.M)
            if bad and all(name in batch_args for name, _ in bad):
                for name, line in bad:
                    result.violations.setdefault(Path(name), int(line))
                continue
        result.error = (res.stderr or res.stdout or f"clang-format exited with {res.returncode}").strip()[:2000]
        break
    return result


def run_format(check_only: bool = False, paths: list[str] | None = None) -> int:
    """Human-readable output for the standalone format command."""
    result = format_files(check_only, paths)
    if result.error:
        print(f"\033[1;31mError running clang-format:\033[0m\n{result.error}")
        if "executable not found" in result.error:
            print("Install LLVM with winget install LLVM.LLVM, sudo apt install clang-format or brew install clang-format.")
    elif result.violations:
        count = len(result.violations)
        print(f"\033[1;31m[FAIL] {count} file(s) not formatted according to .clang-format:\033[0m")
        for path in list(result.violations)[:25]:
            print("  -", path.relative_to(REPO_ROOT).as_posix() if path.is_relative_to(REPO_ROOT) else path)
        if count > 25:
            print(f"  ... and {count - 25} more")
        print("Run python rov.py format to format these files automatically.")
    elif check_only:
        print(f"\033[1;32m[SUCCESS] All {result.count} file(s) adhere to .clang-format.\033[0m")
    else:
        print(f"\033[1;32m[SUCCESS] Successfully formatted {result.count} file(s) according to .clang-format.\033[0m")
    return result.status
