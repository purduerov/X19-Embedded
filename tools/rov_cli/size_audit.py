"""Report linked section totals and compiler estimates for individual stack frames."""

from __future__ import annotations

import heapq
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from .config import REPO_ROOT


def _find_arm_size() -> str | None:
    return shutil.which("arm-none-eabi-size")


def _display(path: Path) -> str:
    return (path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path).as_posix()


def _outputs(build_dir: str | None) -> tuple[list[Path], list[Path]]:
    if build_dir is not None:
        roots = [REPO_ROOT / build_dir]
    else:
        # CubeMX2 and the standalone bench projects build outside the root tree.
        roots = [REPO_ROOT / "build", *REPO_ROOT.glob("boards/*/build"), *REPO_ROOT.glob("nodes/*/build"),
                 REPO_ROOT / "nodes/testing_and_rnd/Projects/build"]
    roots = [root for root in roots if root.is_dir()]
    images = sorted(path for root in roots for path in root.rglob("*.elf") if path.is_file())
    if not images:
        where = repr(build_dir) if build_dir is not None else "the project build directories"
        raise ValueError(f"No linked .elf files found in {where}. "
                         "Build firmware first with `python rov.py build control_board -b stm32c5_mx2`.")
    return images, roots


def _sizes(images: list[Path]) -> list[dict]:
    tool = _find_arm_size()
    if not tool:
        raise ValueError("arm-none-eabi-size is required. Install the Arm GNU toolchain or check PATH.")
    result = subprocess.run(
        [tool, "-B", "-d", *map(str, images)], cwd=REPO_ROOT, capture_output=True,
        text=True, timeout=30, env=dict(os.environ, LC_ALL="C"),
    )
    if result.returncode:
        raise ValueError(result.stderr.strip() or f"{tool} exited with status {result.returncode}")
    lines = result.stdout.splitlines()[1:]  # Berkeley format with decimal section sizes
    if len(lines) != len(images):
        raise ValueError(f"Expected {len(images)} size rows, got {len(lines)}")
    rows = []
    for path, line in zip(images, lines):
        fields = line.split(maxsplit=5)
        if len(fields) != 6 or Path(fields[-1]) != path or not all(n.isdecimal() for n in fields[:3]):
            raise ValueError(f"Invalid size result for {_display(path)}")
        text, data, bss = map(int, fields[:3])
        rows.append(dict(path=_display(path), text=text, data=data, bss=bss, flash_bytes=text + data,
                         ram_bytes=data + bss))
    return rows


def _frames(files: list[tuple[Path, Path]]):
    builds = {}
    for root, path in files:
        if path.parent not in builds:
            build = path.parent
            while build != root and not (build / "CMakeCache.txt").is_file():
                build = build.parent
            builds[path.parent] = _display(build)
        filename = _display(path)
        with path.open(encoding="utf-8", errors="replace") as source:
            for number, line in enumerate(source, 1):
                if not line.strip():
                    continue
                fields = line.rstrip().rsplit("\t", 2)
                if len(fields) != 3 or not fields[1].isdecimal():
                    raise ValueError(f"Invalid stack usage record in {_display(path)} at line {number}")
                loc, count, kind = fields
                yield dict(bytes=int(count), location=loc.removeprefix(str(REPO_ROOT) + os.sep),
                           kind=kind, file=filename, build=builds[path.parent])


def run_size_audit(build_dir: str | None = None, top: int = 15, *, as_json: bool = False) -> int:
    """Measure all selected ELFs together. Fail if an image or its size is missing."""
    try:
        if top < 0:
            raise ValueError("--top must be at least zero")
        paths, roots = _outputs(build_dir)
        images = _sizes(paths)
        files = sorted((root, p) for root in roots for p in root.rglob("*.su") if p.is_file()) if top else []
        stack = heapq.nlargest(top, _frames(files), key=lambda row: row["bytes"])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        if as_json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"Size audit failed: {exc}", file=sys.stderr)
        return 1

    if as_json:
        print(json.dumps(dict(images=images, stack_files=len(files), stack=stack)))
        return 0
    print("    Text     Data      BSS    Flash      RAM  ELF (section totals in bytes)")
    for row in images:
        print("{text:8} {data:8} {bss:8} {flash_bytes:8} {ram_bytes:8}  {path}".format(**row))
    if stack:
        print(f"\nLargest {len(stack)} individual stack frames across {len(files)} .su files")
        for row in stack:
            label = f"  ({row['build']})" if build_dir is None else ""
            print("  {bytes:5} B  [{kind}]  {location}".format(**row) + label)
    elif top:
        print("\nNo stack estimates available. Compile with -fstack-usage to produce .su files.")
    return 0
