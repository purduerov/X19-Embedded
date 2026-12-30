"""One lint result across invariant checks, clang-format and clang-tidy."""

from __future__ import annotations

import json
import os
import re
import subprocess
from argparse import Namespace
from dataclasses import asdict
from pathlib import Path

from tools.check_invariants import Violation, _is_ignored, scan_invariants

from .config import project_build_roots
from .format import find_llvm_tool, format_files


def _expand(root: Path, names: list[str]) -> list[str]:
    """Expand explicit paths once, respecting the invariant checker's exclusions."""
    if not names:
        raise ValueError("--files needs at least one file or directory.")
    targets = set()
    for name in names:
        path = (root / name).resolve()
        if not path.is_relative_to(root) or _is_ignored(path, root):
            raise ValueError(f"Outside the checkout or excluded from lint: {name}")
        if path.is_file():
            targets.add(path)
            continue
        if not path.is_dir():
            raise ValueError(f"Path does not exist: {name}")
        found = False
        for folder, dirs, files in os.walk(path):
            parent = Path(folder)
            dirs[:] = [d for d in dirs if not _is_ignored(parent / d, root)]
            for filename in files:
                source = parent / filename
                if source.is_file() and not source.is_symlink() and not _is_ignored(source, root):
                    targets.add(source)
                    found = True
        if not found:
            raise ValueError(f"No files to check under {name}")
    return [p.relative_to(root).as_posix() for p in sorted(targets)]


def _relative(root: Path, name: str) -> str:
    path = Path(name)
    if path.is_absolute():
        path = path.resolve()
        if path.is_relative_to(root):
            return path.relative_to(root).as_posix()
    return name


def _build_dirs(root: Path, selected: str | None) -> list[Path]:
    if selected is not None:
        directory = (root / selected).resolve()
        if not selected.strip() or not (directory / "compile_commands.json").is_file():
            raise ValueError(f"--build-dir requires a directory containing compile_commands.json: {selected!r}")
        return [directory]

    build = root / "build"
    candidates = [root / "build-native", build / "sil-debug", build / "sil-sanitize"]
    for base in project_build_roots(root):
        candidates.append(base)
        candidates.extend(sorted(db.parent for db in base.glob("*/compile_commands.json")))
    return list(dict.fromkeys(candidates))


def _translation_units(db: Path) -> set[Path]:
    entries = json.loads(db.read_text(encoding="utf-8"))
    if not isinstance(entries, list):
        raise ValueError("Expected a list of compile commands")
    files = set()
    for index, item in enumerate(entries):
        if not isinstance(item, dict) or not all(
            isinstance(item.get(key), str) and item[key].strip() for key in ("directory", "file")
        ):
            raise ValueError(f"Missing directory or file in entry {index}")
        if "command" not in item and "arguments" not in item:
            raise ValueError(f"Missing compile command in entry {index}")
        if "command" in item:
            command = item["command"]
            if not isinstance(command, str) or not command.strip():
                raise ValueError(f"Invalid command in entry {index}")
        if "arguments" in item:
            argv = item["arguments"]
            if not isinstance(argv, list) or not argv or not all(isinstance(arg, str) for arg in argv) or not argv[0].strip():
                raise ValueError(f"Invalid argument array in entry {index}")
        files.add((db.parent / item["directory"] / item["file"]).resolve())
    return files


def _compile_groups(root: Path, sources: set[Path], build_dir: str | None) -> dict[Path, list[Path]]:
    """Use real translation units. clang-tidy silently assumes fallback flags otherwise."""
    groups = {}
    remaining = sources.copy()
    for directory in _build_dirs(root, build_dir):
        db = directory / "compile_commands.json"
        if not db.is_file():
            continue
        try:
            files = _translation_units(db)
        except (ValueError, OSError) as exc:
            raise ValueError(f"Cannot read {db}: {exc}") from exc
        if selected := remaining & files:
            groups[directory] = sorted(selected)
            remaining -= selected
        if not remaining:
            return groups
    missing = ", ".join(_relative(root, str(p)) for p in sorted(remaining))
    where = f" in {build_dir}" if build_dir else ""
    raise ValueError(f"No compile_commands.json entry{where} for {missing}. Configure the matching CMake build first.")


_DIAGNOSTIC = re.compile(r"^(.+):(\d+):\d+: (warning|error|fatal error): (.+)$", re.M)
_FALLBACK = re.compile(r"^(?:Error while trying to load a compilation database|Running without flags|"
                       r"Skipping .+\. Compile command not found)", re.M)


def _tidy(root: Path, targets: list[str] | None, build_dir: str | None) -> tuple[list[Violation], dict[str, list[str]]]:
    findings = []
    builds = {}
    sources = {root / name for name in targets or () if Path(name).suffix.lower() in {".c", ".cpp", ".cc", ".cxx"}}
    if not sources:
        return [Violation("--files", 1, "clang-tidy", "error", "Pass --files with at least one C or C++ source.")], builds
    tool = find_llvm_tool("clang-tidy")
    if not tool:
        return [Violation("clang-tidy", 1, "clang-tidy", "error", "clang-tidy executable not found.")], builds
    try:
        for directory, files in _compile_groups(root, sources, build_dir).items():
            builds[_relative(root, str(directory))] = [path.relative_to(root).as_posix() for path in files]
            for start in range(0, len(files), 50):
                batch = files[start : start + 50]
                result = subprocess.run(
                    [str(tool), "--quiet", "--use-color=false", "-p", str(directory), *map(str, batch)],
                    cwd=root, capture_output=True, text=True, errors="replace"
                )
                output = result.stdout + "\n" + result.stderr
                errors = False
                for path, line, kind, message in _DIAGNOSTIC.findall(output):
                    severity = "warning" if kind == "warning" else "error"
                    errors |= severity == "error"
                    findings.append(Violation(_relative(root, path), int(line), "clang-tidy", severity, message))
                if (result.returncode or _FALLBACK.search(output)) and not errors:
                    detail = result.stderr.strip() or result.stdout.strip() or f"Exit code {result.returncode}"
                    findings.append(Violation("clang-tidy", 1, "clang-tidy", "error", detail[:2000]))
    except (ValueError, OSError) as exc:
        findings.append(Violation("clang-tidy", 1, "clang-tidy", "error", str(exc)))
    return findings, builds


def run_lint(args: Namespace, root: Path) -> int:
    """Only the reporting step writes to stdout, even with multiple checkers."""
    format_count = 0
    tidy_builds = {}
    try:
        if args.build_dir is not None and not args.tidy:
            raise ValueError("--build-dir requires --tidy.")
        targets = _expand(root, args.files) if args.files is not None else None
        # The invariant checker only runs its root-level .ioc guard on full scans.
        if targets and any("/" not in f and f.endswith(".ioc") for f in targets):
            selection = set(targets)
            findings = [v for v in scan_invariants(root) if v.file in selection]
        else:
            findings = scan_invariants(root, target_files=targets)
    except (ValueError, OSError) as exc:
        findings = [Violation("--files", 1, "input", "error", str(exc))]
    else:
        if args.format_check:
            result = format_files(True, targets)
            format_count = result.count
            for path, line in result.violations.items():
                findings.append(Violation(_relative(root, str(path)), line, "clang-format", "error", "Run rov format on this file."))
            if result.error:
                findings.append(Violation("clang-format", 1, "clang-format", "error", result.error))
        if args.tidy:
            tidy_findings, tidy_builds = _tidy(root, targets, args.build_dir)
            findings.extend(tidy_findings)

    errors = sum(v.severity == "error" for v in findings)
    warnings = sum(v.severity == "warning" for v in findings)
    passed = errors == 0 and (not args.strict or warnings == 0)
    if args.json:
        print(json.dumps({
            "passed": passed, "errorCount": errors, "warningCount": warnings,
            "violations": [asdict(v) for v in findings],
            **({"tidyBuilds": tidy_builds} if args.tidy else {}),
        }, indent=2))
    else:
        for build, sources in tidy_builds.items():
            print(f"clang-tidy used {build} for {len(sources)} source(s).")
        limit = 20 if args.compact or os.environ.get("ROV_COMPACT") == "1" else len(findings)
        for v in findings[:limit]:
            print(f"{v.file}:{v.line}: {v.severity}: [{v.rule}] {v.message}")
        if len(findings) > limit:
            print(f"... ({len(findings) - limit} more omitted)")
        details = f", {format_count} files checked for formatting" if format_count else ""
        print(f"Lint {'passed' if passed else 'failed'}: {errors} error(s), {warnings} warning(s){details}.")
    return int(not passed)
