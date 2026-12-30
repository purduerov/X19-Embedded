"""Small, read-only task summary from the current checkout, including local edits."""

from __future__ import annotations

import os
import re
import subprocess

from tools.check_layers import BOARD_HEADERS, classify

from .config import REPO_ROOT, TEST_NODES, TEST_SUITES, show_checkout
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
    symbol = re.escape(query)
    token = re.compile(r"(?<![a-z0-9])" + symbol + r"(?![a-z0-9])")
    python_def = re.compile(r"\s*(?:class|(?:async +)?def) +" + symbol + r"\s*[(\[:]")
    # Handwritten C places definitions at column zero. Skip forward declarations
    # ending in a semicolon and keep multiline parameter lists.
    function = r"(?:[a-z_]\w*[ \t]+)+\**" + symbol + r"[ \t]*\("
    macro = r"#\s*define[ \t]+" + symbol + r"\b"
    c_def = re.compile(macro + "|" + function + r"[^;{]*(?:\{|$)")
    header_def = re.compile(macro + "|" + function + r"|}[ \t]*" + symbol + r"[ \t]*;")
    definitions = {".py": python_def, ".c": c_def, ".h": header_def}
    matches = []
    for pattern in patterns:
        for path in REPO_ROOT.glob(pattern):
            if not path.is_file() or path.is_symlink():
                continue
            name = path.relative_to(REPO_ROOT).as_posix()
            if name.startswith("nodes/") and path.name != "bsp.c":
                # Include new app modules automatically, skipping CubeMX
                # startup files and generated peripheral pairs such as gpio.c/h.
                if classify(path, REPO_ROOT) != "app" or path.with_suffix(".h").name in BOARD_HEADERS:
                    continue
            # A topic mentioned in the search tests is not coverage of that topic.
            if name == "tests/test_rov_context.py" and "context" not in query:
                continue
            source = path.read_text(encoding="utf-8", errors="replace").casefold()
            location = name if query in name.casefold() else None
            if not location and query not in source:
                continue
            definition = definitions.get(path.suffix) if query.isidentifier() else None
            path_rank = 0 if token.search(path.stem.casefold()) else 1 if token.search(name.casefold()) else 2
            rank = path_rank if location else 3
            found_token = False
            for number, line in enumerate(source.splitlines(), 1):
                if query not in line:
                    continue
                if definition and definition.match(line):
                    location = f"{name}:{number}"
                    rank = 0 if path.name.startswith("test_") else -1
                    break
                if not found_token and token.search(line):
                    location = f"{name}:{number}"
                    rank = path_rank
                    found_token = True
                    if definition is None:
                        break
                elif location is None:
                    location = f"{name}:{number}"
            if location:
                # Prefer vehicle code over incidental mentions in bench examples and CLI help.
                matches.append((rank, name.startswith("sandbox/"), path.suffix == ".py", name.count("/"), location))
    return [match[-1] for match in sorted(matches)[:limit]]


def _lookup(query: str) -> list[str]:
    # CubeMX2 uses the project name in source paths and the MCU in the tests.
    source_query = {"c542": "stm32c5_mx2", "loopback": "sil_tests"}.get(query, query)
    test_query = "safety" if query == "rov_safety" else query
    groups = [
        (query, 2, ("*/include/*.h", "*/src/*.h", "boards/*/platform/*.h", "nodes/*/Core/Inc/*.h",
                    "nodes/testing_and_rnd/Inc/*.h", "boards/platform_systick.h", "sandbox/*.h")),
        (source_query, 3, ("*/src/*.c", "boards/*/platform/*.c", "nodes/*/Core/Src/*.c",
                           "nodes/testing_and_rnd/Src/app.c", "sandbox/*.c", "tools/rov_cli/*.py", "tools/rov_can/*.py",
                           "tools/can_stimulus_pkg/*.py", "tools/*.py", "bootloader/tools/*.py",
                           "tools/pi_gateway/*.cpp", "tools/pi_gateway/*.hpp", "tests/sil_dashboard/*.py",
                           "tests/hardware/check_*.py", "tests/sil_bridge_server.c", "tests/sil_stimulus/soak.py",
                           "tests/sil_stimulus/sil_test_support.py", "tests/sil_companion_bridge/pi_core_sil_bridge.py")),
        (test_query, 2, ("tests/**/test_*.c", "tests/**/test_*.py")),
        (query, 2, ("docs/*.md", "bootloader/README.md", ".agents/skills/*/SKILL.md")),
    ]
    hits = [name for term, limit, patterns in groups for name in _matches(term, patterns, limit)]
    for name in hits:
        print(f"  {name[:110]}")
    lessons = [row for row in _parse_lessons(REPO_ROOT / "docs/lessons.md")
               if query in " ".join(row.values()).casefold()]
    if lessons:
        latest = lessons[-1]
        print(f"  {latest['id']}  {latest['fix'][:128]}")
    elif not hits:
        print("No matches in the source and guide index.")
    return hits


def _selection(query: str, hits: list[str]) -> str:
    if query == "c542":
        return ' -R "c542_outputs|target_startup_node2"'
    if query in TEST_NODES:
        return f" --node {query}"
    if query in TEST_SUITES:
        return f" --suite {query}"
    # The watchdog tests use the safety label, even though the implementation
    # lives in shared/ and the BSP headers also mention the heartbeat.
    if query in ("heartbeat", "watchdog", "rov_heartbeat_timeout_ms", "rov_safety") or query.startswith("rov_safety_"):
        return " --suite safety"
    # Public node entry points also appear in shared/include/app.h.
    for path in hits:
        owner = re.match(r"nodes/(node\d+)_([a-z0-9_]+)/Core/", path)
        if owner and owner[2] in TEST_NODES and (path == hits[0] or query.split("_", 1)[0] == owner[1]):
            return f" --node {owner[2]}"
    if hits and hits[0].startswith("tools/pi_gateway/"):
        return " --python-sil gateway"
    groups = {
        "sil": "all", "sil_bridge_server": "all", "sil_test_support": "all",
        "dashboard": "dashboard", "sil_dashboard": "dashboard", "soak": "soak",
        "can_stimulus": "stimulus", "stimulus": "stimulus", "hil": "hil", "hil_tester": "hil",
    }
    if query in groups:
        return f" --python-sil {groups[query]}"
    # For a symbol such as ThrusterCommand, use the owning module. Incidental
    # references in dashboard tests should never override firmware headings.
    if hits:
        for prefix, group in (("tests/sil_dashboard/", "dashboard"), ("tools/rov_can/protocol.py", "protocol"),
                              ("tools/can_stimulus_pkg/", "stimulus"), ("tests/sil_stimulus/soak.py", "soak")):
            if hits[0].startswith(prefix):
                return f" --python-sil {group}"
    if hits and hits[0].startswith("sandbox/spin_"):
        return " --suite safety"
    if hits and (driver := re.fullmatch(r"drivers/(?:include|src)/([a-z0-9_]+)\.[ch](?::\d+)?", hits[0])):
        stem = driver[1]
        target = f"test_driver_{stem}"
        if (query == stem or query.startswith(stem + "_")) and any(
            name.partition(":")[0] == f"tests/{target}.c" for name in hits
        ):
            return f' -R "^{target}$"'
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
    if query in ("stm32c542", "stm32c542cct6", "stm32c5_mx2"):
        query = "c542"
    if query in ("check", "prerequisites", "prereqs", "toolchain"):
        query = "check_prereqs"
    if query in ("can_timing", "can timing"):
        query = "timing"
    if query in ("python-sil", "python_sil"):
        query = "sil_tests"
    if query in ("tools", "tooling"):
        query = "python_tests"
    if query:
        hits = _lookup(query)
    else:
        hits = []
        print("Use context <symbol or topic> for source locations. See docs/INDEX.md for guides.")
    show_checkout(REPO_ROOT)
    launcher = r".\rov.bat" if os.name == "nt" else "./rov"
    python = "python" if os.name == "nt" else "python3"
    if query == "check_prereqs":
        print(f"{launcher} check --host-only --compact")
        print(f"{launcher} check --build-only --compact")
    elif query == "timing":
        print(f"{launcher} can timing")
        print(f"{python} -m unittest tests.test_can_timing")
    elif query == "python_tests":
        print(f"{launcher} test --tools --compact")
    elif query in ("readiness", "check_readiness"):
        print(f"{launcher} test --target --compact")
        print(f"{python} -m unittest tests.test_readiness_report")
    elif query in ("loopback", "sil_tests"):
        group = "loopback" if query == "loopback" else "all"
        print(f"{launcher} test --python-sil {group} --compact")
        print(f"{python} -m unittest tests.test_rov_sil")
    elif query in ("bootloader", "can_flash", "firmware_image", "prepare_image"):
        print(f"{python} -m unittest tests.test_can_flash tests.test_firmware_image")
    elif query in ("size", "stack"):
        print(f"{python} -m unittest tests.test_rov_size")
    elif query in ("context", "build", "lint"):
        print(f"{python} -m unittest tests.test_rov_{query}")
    elif query in ("pi_gateway", "gateway"):
        print(f"{launcher} test --suite gateway --compact")
        print(f"{launcher} test --python-sil gateway --compact")
    elif query in ("bridge", "companion", "picoresilbridge", "pi_core_sil_bridge", "test_full_system_sil"):
        print(f"{launcher} test --python-sil bridge --compact")
        print("The companion suite also needs X19-Core and X19-Surface.")
        print(f"{launcher} test --python-sil companion --compact")
    elif query in ("siltcptransport", "socketcantransport"):
        # The C++ gateway and Python CLI use the same names for separate implementations.
        print(f"{python} -m unittest tests.test_can_timing.TestTransportSelection")
        print(f"{launcher} test --python-sil gateway --compact")
    else:
        print(f"{launcher} test{_selection(query, hits)} --compact")
    print(f"{launcher} lint --format-check --compact")
