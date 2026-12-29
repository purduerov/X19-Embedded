"""Small, read-only task summary from the current checkout, including local edits."""

from __future__ import annotations

import os
import re
import subprocess

from .config import REPO_ROOT, TEST_NODES, TEST_SUITES
from .memory import _parse_lessons


def _git(*args: str) -> str:
    return subprocess.check_output(
        ["git", "--no-optional-locks", *args], cwd=REPO_ROOT, timeout=5,
        text=True, errors="replace", stderr=subprocess.DEVNULL,
    ).rstrip()


def _status() -> None:
    if (REPO_ROOT / ".git").exists():
        try:
            branch, *changes = _git("status", "--porcelain=v1", "--branch").splitlines()
            revision = _git("rev-parse", "--short", "HEAD")
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
        else:
            print(f"{branch[3:][:100]} @ {revision}  ({len(changes)} local changes)")
            for line in changes[:6]:
                print(line[:90])
            if len(changes) > 6:
                print(f"... {len(changes) - 6} more (git status --short)")
            return
    print("Git state unavailable")


def _matches(query: str, patterns: tuple[str, ...], limit: int) -> list[str]:
    # Restrict searches to handwritten code, tests and the top-level guides.
    # A live lookup includes edits since the last generated API map.
    # A filename token such as can_protocol is more useful for "CAN" than
    # an incidental mention in a comment or a substring such as "scan".
    token = re.compile(r"(?<![a-z0-9])" + re.escape(query) + r"(?![a-z0-9])")
    matches = []
    for pattern in patterns:
        for path in sorted(REPO_ROOT.glob(pattern)):
            if not path.is_file() or path.is_symlink():
                continue
            name = path.relative_to(REPO_ROOT).as_posix()
            rank = 0 if token.search(path.stem.casefold()) else 1 if token.search(name.casefold()) else 2
            location = name if query in name.casefold() else None
            with path.open(encoding="utf-8", errors="replace") as source:
                for number, line in enumerate(source, 1):
                    if query in line.casefold():
                        if token.search(line.casefold()):
                            location = f"{name}:{number}"
                            break
                        if location is None:
                            location = f"{name}:{number}"
                            rank = 3
            if location:
                # Put firmware and its tests ahead of sample symbol names in CLI help.
                matches.append((rank, path.suffix == ".py", name.count("/"), location))
    return [match[-1] for match in sorted(matches)[:limit]]


def _lookup(query: str) -> str:
    groups = [
        (2, ("*/include/*.h",)),
        (3, ("*/src/*.c", "boards/*/platform/*.c", "nodes/*/Core/Src/app.c", "nodes/*/Core/Src/bsp.c",
             "tools/rov_cli/*.py")),
        (2, ("tests/**/test_*.c", "tests/**/test_*.py")),
        (2, ("docs/*.md", ".agents/skills/*/SKILL.md")),
    ]
    hits = [name for limit, patterns in groups for name in _matches(query, patterns, limit)]
    for name in hits:
        print(f"  {name[:110]}")
    lessons = [row for row in _parse_lessons(REPO_ROOT / "docs/lessons.md")
               if query in " ".join(row.values()).casefold()]
    if lessons:
        latest = lessons[-1]
        print(f"  {latest['id']}  {latest['fix'][:128]}")
    elif not hits:
        print("No matches in the source and guide index.")

    if query in TEST_NODES:
        return f" --node {query}"
    if query in TEST_SUITES:
        return f" --suite {query}"
    if any(name.startswith("boards/") and query in name.split("/")[1] for name in hits):
        return " --suite bsp"
    for name in hits:
        for prefix, suite in (("drivers/", "driver"), ("shared/include/bsp", "bsp"), ("services/", "services"),
                              ("shared/", "shared"), ("boards/", "bsp"), ("nodes/", "app")):
            if name.startswith(prefix):
                return f" --suite {suite}"
    return ""


def show_context(topic: str) -> None:
    _status()
    print("G474 is development-only. Treat all four 12 V outputs as potentially live at power-up.")
    print("Read docs/target-integration-blockers.md before hardware work.")
    query = topic.strip().casefold()
    if query:
        selection = _lookup(query)
    else:
        selection = ""
        print("Use context <symbol or topic> for source locations. See docs/INDEX.md for guides.")
    launcher = r".\rov.bat" if os.name == "nt" else "./rov"
    print(f"{launcher} test{selection} --compact")
    print(f"{launcher} lint --format-check --compact")
