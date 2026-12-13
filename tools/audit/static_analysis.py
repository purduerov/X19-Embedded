"""Static analysis using clang-tidy and clang-format.

The check set comes from the repo's .clang-tidy config — there is no working
--checks override here: config.CHECKS is the *CI check name* list (passing it
to clang-tidy stringifies a list and silently matches nothing), and
config.INCLUDE_FLAGS are clang-tidy *options*, so they cannot go after `--`
(they would be read as compiler arguments). Include *paths* are the opposite:
_include_flags() turns config.INCLUDE_DIRS into `-I` compiler arguments passed
after `--` so clang-tidy can resolve #include "...". See the 2026-12-05 design
doc for the full rationale.

Both operations take an explicit `root`: the cycle runs them inside the
throwaway worktree, never the main working tree (spec G1, anti-goal A2).
"""
from __future__ import annotations

import glob
import logging
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

import audit.config as config

log = logging.getLogger(__name__)

_TIDY_RE = re.compile(
    r"^(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+): warning: (?P<msg>.*) "
    r"\[(?P<check>[^\]]+)\]$")


@dataclass(frozen=True)
class Warning:
    """A single clang-tidy warning, repo-relative file path."""
    file: str
    check: str
    message: str


def parse_tidy_line(line: str) -> Warning | None:
    """Parse one clang-tidy output line; None for notes/errors/garbage.

    Only `warning:` lines parse — errors stay out of the fingerprint memory
    (spec G5), and line/col are deliberately not part of the Warning.
    """
    m = _TIDY_RE.match(line.strip())
    if not m:
        return None
    return Warning(file=m.group("file"), check=m.group("check"),
                   message=m.group("msg"))


def _relativize(path_str: str, root: Path) -> str:
    """clang-tidy echoes absolute (canonicalized) paths; keep them
    repo-relative so fingerprints and staging agree. Both sides are resolved
    because temp dirs on macOS live behind symlinks (/tmp -> /private/tmp)."""
    p = Path(path_str)
    try:
        return str(p.resolve().relative_to(root.resolve()))
    except (ValueError, OSError):
        return path_str


def _include_flags(root: Path) -> list[str]:
    """`-I` flags for the repo's header roots, resolved against `root`.

    clang-tidy runs without a compile database, so without these it hits a
    fatal 'file not found' on the first project/vendor #include and stops
    parsing the file. config.INCLUDE_DIRS globs are matched recursively;
    roots that do not exist are skipped.
    """
    flags: list[str] = []
    seen: set[str] = set()
    for pattern in config.INCLUDE_DIRS:
        for match in glob.glob(str(root / pattern), recursive=True):
            if os.path.isdir(match) and match not in seen:
                seen.add(match)
                flags.append(f"-I{match}")
    return flags


def run_clang_tidy(files: list[str], root: Path,
                   tools: dict[str, str | None]) -> list[Warning]:
    """Run clang-tidy on repo-relative `files` with `root` as cwd.

    Tool missing -> log + []. Returns parsed Warnings (repo-relative files).
    """
    if not files:
        return []
    ct = tools.get("clang-tidy")
    if not ct:
        log.warning("clang-tidy not available; skipping tidy analysis")
        return []
    cmd = [ct, "--format-style=file", *files, "--", "-std=c11",
           *_include_flags(root)]
    try:
        result = subprocess.run(cmd, cwd=root, capture_output=True, text=True,
                                check=False)
    except FileNotFoundError:
        log.warning("clang-tidy not found at %s", ct)
        return []
    if result.returncode != 0:
        # Analyzer failure (e.g. "Error: no checks enabled." when the repo
        # has no .clang-tidy) must not look like a clean tree — log it.
        first = (result.stderr or result.stdout).splitlines()
        log.warning("clang-tidy exited %d: %s", result.returncode,
                    first[0] if first else "(no output)")
    warnings: list[Warning] = []
    for line in (result.stdout + result.stderr).splitlines():
        w = parse_tidy_line(line)
        if w is not None:
            warnings.append(
                Warning(_relativize(w.file, root), w.check, w.message))
    return warnings


def run_clang_format(files: list[str], root: Path,
                     clang_format: str | None) -> list[str]:
    """Format `root/<f>` in place; return files whose bytes actually changed.

    Only the given root is touched — in the cycle that is the throwaway
    worktree, never the main tree (spec G1). Tool missing -> log + [].
    """
    if not clang_format:
        log.warning("clang-format not available; skipping format pass")
        return []
    changed: list[str] = []
    for f in files:
        target = root / f
        try:
            before = target.read_bytes()
            subprocess.run([clang_format, "-i", str(target)],
                           capture_output=True, check=False)
            after = target.read_bytes()
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning("clang-format failed for %s: %s", f, exc)
            continue
        if after != before:
            changed.append(f)
    return changed


if __name__ == "__main__":
    from audit.collector import collect_all
    files = collect_all()
    found = run_clang_tidy(files, config.REPO_DIR, config.resolve_tools())
    print(f"Found {len(found)} warnings in {len(files)} files")
    for w in found[:5]:
        print(f"  {w.file}: [{w.check}] {w.message}")