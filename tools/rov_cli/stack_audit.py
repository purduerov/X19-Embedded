"""Estimate direct ARM calls using linked addresses and GCC stack reports.

Only count frames with one matching source and size. Keep unknown callees,
indirect calls and recursion visible. This is a regression check, not an
interrupt-aware upper bound.
"""
from __future__ import annotations

from collections import defaultdict
from functools import cache
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from .config import REPO_ROOT
from .size_audit import _display, _frames


def _source(name):
    return os.path.normcase(os.path.normpath(REPO_ROOT / name))


def _symbols(elf, root):
    frames = defaultdict(set)
    for row in _frames([(root, p) for p in root.rglob("*.su") if p.is_file()]):
        parts = row["location"].rsplit(":", 3)
        if len(parts) == 4:
            source, _, _, name = parts
            bounded = row["kind"] in ("static", "dynamic,bounded")
            frames[_source(source), name].add(row["bytes"] if bounded else None)

    listing = subprocess.check_output(
        ["arm-none-eabi-nm", "--defined-only", "-n", "-l", str(elf)], text=True, timeout=30
    )
    functions = {}
    reservations = set()
    for line in listing.splitlines():
        fields = line.split(None, 3)
        if len(fields) < 3:
            continue
        value, kind, name = fields[:3]
        if name in ("_Min_Stack_Size", "STACK_SIZE") and kind == "A":
            reservations.add(int(value, 16))
        if kind in ("T", "t", "W", "w"):
            # app_main and other names are shared by several separate images.
            source = fields[3].rsplit(":", 1)[0] if len(fields) == 4 else ""
            sizes = frames.get((_source(source), name), set())
            functions[int(value, 16)] = (name, next(iter(sizes)) if len(sizes) == 1 else None)
    if len(reservations) != 1 or 0 in reservations:
        raise ValueError("Expected one nonzero linker stack reservation (_Min_Stack_Size or STACK_SIZE)")
    return functions, reservations.pop()


def _calls(elf, entry):
    assembly = subprocess.check_output(
        ["arm-none-eabi-objdump", "-d", "--no-show-raw-insn", str(elf)], text=True, timeout=30
    )
    graph = defaultdict(set)
    indirect = set()
    roots = set()
    caller = None
    for line in assembly.splitlines():
        label = re.match(r"^([0-9a-fA-F]+) <(.+)>:", line)
        if label:
            caller = int(label[1], 16)
            if label[2] == entry:
                roots.add(caller)
            continue
        call = re.search(r":\s+blx?(?:\.w)?\s+(\S+)", line)
        if call and caller is not None:
            try:
                graph[caller].add(int(call[1], 16))
            except ValueError:  # BLX via a register, for example an injected I2C function
                indirect.add(caller)
    if len(roots) != 1:
        raise ValueError(f"Expected one linked entry named {entry!r}")
    return roots.pop(), graph, indirect


def _estimate(elf: Path, entry: str) -> dict:
    root = next((p for p in elf.parents if (p / "CMakeCache.txt").is_file()), elf.parent)
    functions, reserved = _symbols(elf, root)
    start, calls, indirect = _calls(elf, entry)
    if functions.get(start, (None, None))[1] is None:
        raise ValueError(f"Missing unique stack frame for {entry!r}. Rebuild Debug with -fstack-usage.")
    active = set()
    recursion = set()
    unknown = set()
    unresolved = set()

    @cache
    def visit(address):
        name, size = functions.get(address, (hex(address), None))
        if size is None:
            unknown.add(name)
        if address in indirect:
            unresolved.add(name)
        active.add(address)
        largest, path = 0, []
        for child in sorted(calls[address]):
            if child in active:
                recursion.add(functions.get(child, (hex(child),))[0])
                continue
            count, branch = visit(child)
            if count > largest:
                largest, path = count, branch
        active.remove(address)
        return (size or 0) + largest, [dict(name=name, bytes=size), *path]

    total, path = visit(start)
    return dict(image=_display(elf), entry=entry, direct_bytes=total, reserved_bytes=reserved, path=path,
                unknown_frames=sorted(unknown), indirect_callers=sorted(unresolved), recursion=sorted(recursion))


def run_stack_audit(elf: str, entry: str = "main", *, as_json: bool = False) -> int:
    try:
        path = (REPO_ROOT / elf).resolve(strict=True)
        if not path.is_file() or path.suffix.lower() != ".elf":
            raise ValueError("Expected a linked .elf file")
        report = _estimate(path, entry)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        if as_json:
            print(json.dumps({"error": str(exc)}))
        else:
            print(f"Stack audit failed: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(report))
    else:
        print("{image}  {direct_bytes} bytes on known direct calls, {reserved_bytes} reserved".format(**report))
        print(" -> ".join(f"{row['name']} ({row['bytes'] if row['bytes'] is not None else '?'})" for row in report["path"]))
        print("Excludes exception overhead, indirect targets, recursion and missing compiler data.")
        for key in ("unknown_frames", "indirect_callers", "recursion"):
            if report[key]:
                print(f"{key}  " + ", ".join(report[key]))
    return int(report["direct_bytes"] > report["reserved_bytes"])
