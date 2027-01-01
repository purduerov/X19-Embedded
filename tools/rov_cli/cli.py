"""Purdue ROV Unified Developer Interface (rov CLI) - Main Dispatcher."""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

from tools import check_prereqs

from . import ctest, python_tests, sil_tests
from .build import build_target, generate_cubemx
from .config import REPO_ROOT, TEST_NODES, TEST_SUITES, command_text, load_config, resolve_target, run_cmd, show_checkout
from .discovery import (
    detect_connected_board,
    get_stlink_probes,
    match_serial_port,
    select_probe,
    serial,
)
from .flash import flash_binary
from .monitor import open_monitor, open_rtt_monitor


def _host_test_directory(name: str) -> str:
    """Resolve the directory shared by this project's configure, build and test presets."""
    try:
        data = json.loads((REPO_ROOT / "CMakePresets.json").read_text(encoding="utf-8"))
        presets = {p["name"]: p for p in data["configurePresets"]}
        supported = set(presets)
        for key in ("buildPresets", "testPresets"):
            supported &= {p["name"] for p in data[key] if p.get("configurePreset") == p["name"]}
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        sys.exit(f"Cannot read host test presets from CMakePresets.json: {exc}")

    if name not in supported:
        sys.exit(f"Unknown host test preset {name!r}. Choose from: {', '.join(sorted(supported))}")
    directory = presets[name].get("binaryDir")
    if not isinstance(directory, str) or not directory:
        sys.exit(f"Missing binaryDir for host test preset {name!r}")
    return directory.removeprefix("${sourceDir}/")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Purdue ROV Unified Embedded Developer Interface (rov CLI)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  rov can timing                          Check the board CAN profiles offline
  rov build sandbox/multinode_can.c -b g474   Build the G474 CAN FD diagnostic
  rov run control_board -b g474           Build, flash & monitor Node 2 on G474
  rov run -b f411                         Build, flash & monitor default node on F411
  rov build my_code.c -b f411             Build custom C file on NUCLEO-F411
  rov build control_board -b g474         Build Node 2 for NUCLEO-G474
  rov flash control_board -b g474         Build and flash Node 2
  rov monitor                             Auto-detect COM port and open serial monitor
  rov test                                Run Host SIL CTest test suites
  rov context bsp_dshot_init              Find relevant source, tests and guides offline
  rov lint                                Check firmware invariants, layers, and formatting
  rov memory status                       Inspect institutional memory and budget health
  rov devices                             List connected ST-Link probes and COM ports
  rov generate                            Regenerate peripheral drivers from .ioc files
  rov format                              Format C/C++ source code with clang-format
""",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Diagnose the interpreter before loading rov.toml or optional commands.
    check_p = subparsers.add_parser("check", help="Verify build tools, ARM cross-compiler, flashing CLI, and Python dependencies")
    check_prereqs.add_arguments(check_p)
    if sys.argv[1:2] == ["check"]:
        sys.exit(check_prereqs.from_args(parser.parse_args()))

    config = load_config()
    default_node = config["workspace"].get("default_node", "pi_shield")
    default_board = config["workspace"].get("default_board", "f411")
    default_baud = config["workspace"].get("default_baud", 115200)

    # 1. Run (Build + Flash + Serial Monitor / Host Execution)
    run_p = subparsers.add_parser("run", help="Build, flash, and open live serial monitor (or run on host)")
    run_p.add_argument("target", nargs="?", default=None, help="Target C source file (e.g. my_code.c) or node name (e.g. control_board). Defaults to board default node if omitted.")
    run_p.add_argument("-n", "--node", default=None, help=f"Target node (auto-selected per board if omitted, default: {default_node})")
    run_p.add_argument("-b", "--board", default=None, help=f"Target board (auto-detected if omitted, default: {default_board})")
    run_p.add_argument("-f", "--file", help="Custom scratch C file containing app_main() to run")
    run_p.add_argument("-s", "--serial-number", help="Target ST-Link serial number")
    run_p.add_argument("--baud", type=int, default=default_baud, help=f"Serial baud rate (default: {default_baud})")
    run_p.add_argument("--port", help="Explicit serial COM port (auto-detected if omitted)")
    run_p.add_argument("-t", "--timeout", type=float, default=None, help="Monitor timeout in seconds (auto-exits after duration)")

    # 2. Build
    build_p = subparsers.add_parser("build", help="Build node or target firmware")
    build_p.add_argument("target", nargs="?", default=None, help="Target C source file (e.g. my_code.c) or node name (e.g. control_board). Defaults to board default node if omitted.")
    build_p.add_argument("-n", "--node", default=None, help=f"Target node (auto-selected per board if omitted, default: {default_node})")
    build_p.add_argument("-b", "--board", default=None, help=f"Target board (workspace default: {default_board}, no USB discovery)")
    build_p.add_argument("-f", "--file", help="Custom scratch C file containing app_main() to build")
    build_p.add_argument("-p", "--profile", default="debug", choices=["debug", "release"])

    # 3. Flash
    flash_p = subparsers.add_parser("flash", help="Build and flash firmware to target")
    flash_p.add_argument("target", nargs="?", default=None, help="Target C source file (e.g. my_code.c) or node name (e.g. control_board). Defaults to board default node if omitted.")
    flash_p.add_argument("-n", "--node", default=None, help=f"Target node (auto-selected per board if omitted, default: {default_node})")
    flash_p.add_argument("-b", "--board", default=None, help=f"Target board (auto-detected if omitted, default: {default_board})")
    flash_p.add_argument("-f", "--file", help="Custom scratch C file containing app_main() to flash")
    flash_p.add_argument("-s", "--serial-number", help="Target ST-Link serial number")
    flash_p.add_argument("-p", "--profile", default="debug", choices=["debug", "release"])

    # 4. Monitor
    mon_p = subparsers.add_parser("monitor", help="Open serial or RTT-over-SWD monitor")
    mon_p.add_argument("--port", help="Serial port device path (auto-detected if omitted)")
    mon_p.add_argument("--baud", type=int, default=default_baud, help=f"Serial baud rate (default: {default_baud})")
    mon_p.add_argument("-t", "--timeout", type=float, default=None, help="Monitor timeout in seconds (auto-exits after duration)")
    mon_p.add_argument("--rtt", action="store_true", help="Stream C542 RTT over SWD and advance the read offset in target RAM")
    mon_p.add_argument("--elf", default=None, help="Require the _SEGGER_RTT symbol in this ELF for --rtt")
    mon_p.add_argument("-s", "--serial-number", default=None, help="Target ST-Link serial number")

    # 5. Devices
    subparsers.add_parser("devices", help="List connected ST-Link probes and serial COM ports")

    # 6. Test
    test_p = subparsers.add_parser("test", help="Run host CTest, Python SIL or tooling checks")
    test_p.add_argument("-R", "--regex", help="Filter test suite by name regex")
    test_p.add_argument("--node", choices=[*TEST_NODES, "all"],
                        help="Only run tests labelled node:<node>")
    test_p.add_argument("--suite", choices=TEST_SUITES,
                        help="Only run tests labelled suite:<suite>")
    test_p.add_argument("-k", "--filter", help="Literal substring of a Unity case name or Python test ID")
    test_p.add_argument("--list", dest="list_tests", action="store_true",
                        help="List matching CTest entries, Unity cases or Python test IDs without building or running tests")
    test_p.add_argument("--tools", action="store_true", help="Run offline Python tooling tests without building firmware")
    test_p.add_argument("--python-sil", choices=[*sil_tests.PATTERNS, "loopback"], nargs="?", const="all",
                        help="Build the local simulator and run Python checks. Any skipped test fails the run.")
    test_p.add_argument("--soak", type=float, metavar="SECONDS",
                        help="Run timed watchdog cycles on a private SIL server and emit JSON")
    test_p.add_argument("--seed", type=int, help="Choose the command sequence for --soak")
    test_p.add_argument("--target", action="store_true",
                        help="Run the target_* readiness contracts instead of the host SIL suite")
    test_p.add_argument("--preset", default=None, help="Host test preset such as sil-debug, sil-release or sil-sanitize")
    test_p.add_argument("--dry-run", action="store_true", help="Print the resolved commands without running them")
    test_p.add_argument("--compact", action="store_true", help="Show a summary and bounded failure details (also ROV_COMPACT=1)")

    # 7. Generate (STM32CubeMX CLI)
    gen_p = subparsers.add_parser("generate", help="Regenerate peripheral drivers from .ioc files via STM32CubeMX CLI")
    gen_p.add_argument(
        "target",
        nargs="?",
        default=None,
        help="Target board, node, folder name, or .ioc path to regenerate (default: all)",
    )
    gen_p.add_argument(
        "-t", "--target-flag",
        dest="target_flag",
        default=None,
        help=argparse.SUPPRESS,
    )

    # 9. CAN (sniff / estop / pwm / send over SocketCAN or the SIL bridge)
    can_p = subparsers.add_parser("can", help="Sniff and stimulate the vehicle CAN bus (real can0 or --sil)")
    from tools.rov_can.cli import build_parser as _build_can_parser
    _build_can_parser(can_p)

    # 10. Format (clang-format)
    fmt_p = subparsers.add_parser("format", help="Format C/C++ source code with clang-format", description="Format C/C++ source code with clang-format.")
    fmt_p.add_argument("paths", nargs="*", default=None, help="Files or directories inside this checkout (default: project sources)")
    fmt_p.add_argument("-c", "--check", action="store_true", help="Check formatting without modifying files (exits 1 if unformatted)")

    # 11. Lint (firmware invariants + layer boundaries + optional clang-format)
    lint_p = subparsers.add_parser("lint", help="Enforce firmware safety invariants, layer boundaries, and repo hygiene")
    lint_p.add_argument("--files", nargs="*", default=None, help="Files or directories to check, relative to the checkout")
    lint_p.add_argument("--format-check", action="store_true", help="Also verify clang-format compliance")
    lint_p.add_argument("--tidy", action="store_true", help="Analyze --files C/C++ sources with a matching compile_commands.json")
    lint_p.add_argument("--build-dir", help="Use only this directory's compile_commands.json for --tidy")
    lint_p.add_argument("--json", action="store_true", help="Emit machine-readable JSON output")
    lint_p.add_argument("--compact", action="store_true", help="Cap output to 20 violation lines (also enabled by ROV_COMPACT=1)")
    lint_p.add_argument("--strict", action="store_true", help="Treat warnings (e.g., instruction bloat) as errors")

    # 12. Memory (institutional memory & knowledge growth)
    mem_p = subparsers.add_parser("memory", help="Manage structured repository memory (docs/lessons.md, session logs)")
    mem_sub = mem_p.add_subparsers(dest="memory_command", required=True)
    mem_sub.add_parser("status", help="Show memory budgets, lesson counts, and session log status")
    mem_search = mem_sub.add_parser("search", help="Search docs/lessons.md, docs/, and repo skills")
    mem_search.add_argument("query", help="Case-insensitive keyword or tag to search for")
    mem_add = mem_sub.add_parser("add", help="Append a structured lesson entry to docs/lessons.md")
    mem_add.add_argument("--tag", required=True, help="Subsystem tag (e.g., CAN, SIL, STM32C542, I2C, TOOLING)")
    mem_add.add_argument("--symptom", required=True, help="Observed symptom or context")
    mem_add.add_argument("--cause", required=True, help="Root cause or dead end to avoid")
    mem_add.add_argument("--fix", required=True, help="Verified rule or fix")
    mem_add.add_argument("--supersedes", default="-", help="Optional lesson ID superseded by this entry")
    mem_distill = mem_sub.add_parser("distill", help="Summarize recent session_log.jsonl entries for promotion")
    mem_distill.add_argument("--limit", type=int, default=10, help="Max entries to display")
    mem_distill.add_argument("--teamwork", action="store_true", help="Also summarize .agents/teamwork/ handoffs")
    mem_sub.add_parser("prune", help="Detect stale file references or superseded entries in docs/lessons.md")

    # 13. Map (compact public header symbol map)
    map_p = subparsers.add_parser("map", help="Generate or verify docs/REPO_MAP.md public header symbol index")
    map_p.add_argument("--check", action="store_true", help="Exit 1 if docs/REPO_MAP.md is out of date")
    map_p.add_argument("--stdout", action="store_true", help="Print map to stdout instead of writing")

    # 14. Size (ELF section sizes & -fstack-usage audit)
    size_p = subparsers.add_parser("size", help="Report ELF Flash/RAM section sizes and top -fstack-usage functions")
    size_p.add_argument("--build-dir", help="Scan only this build directory (default: root and standalone builds)")
    size_p.add_argument("--top", type=int, default=15, help="Number of stack frames to show, 0 skips .su files")
    size_p.add_argument("--json", action="store_true", help="Write section sizes and stack entries as JSON")

    stack_p = subparsers.add_parser("stack", help="Compare known direct calls in a Debug ARM ELF with its stack reservation")
    stack_p.add_argument("elf", help="Linked ARM Debug image with GCC .su files in its build tree")
    stack_p.add_argument("--entry", default="main", help="Start at this function (default: main)")
    stack_p.add_argument("--json", action="store_true", help="Report the path and analysis gaps as JSON")

    ctx = subparsers.add_parser("context", help="Show local changes, relevant source locations and focused checks")
    ctx.add_argument(
        "topic", nargs="?", default="",
        help="Symbol, filename, topic, reviewed issue number or PR number to look up offline",
    )

    args = parser.parse_args()

    # The run command flashes before it starts monitoring. Reject invalid
    # monitor options before selecting a probe, building or programming.
    if args.command in ("run", "monitor", "flash") and args.serial_number is not None:
        if not args.serial_number or any(c.isspace() for c in args.serial_number):
            parser.error("--serial-number needs a nonempty serial number without spaces.")
    if args.command in ("run", "monitor"):
        if args.timeout is not None and (not math.isfinite(args.timeout) or args.timeout < 0):
            parser.error("--timeout needs a finite, non-negative number of seconds.")
        if not isinstance(args.baud, int) or isinstance(args.baud, bool) or args.baud <= 0:
            parser.error("--baud needs a positive integer.")
        if args.port is not None and not args.port.strip():
            parser.error("--port needs a device name.")
    if args.command == "monitor":
        if args.rtt and args.port is not None:
            parser.error("--rtt uses SWD. Omit --port or select serial monitoring.")
        if args.elf is not None and not args.rtt:
            parser.error("--elf requires --rtt.")

    # Resolve target and board for build, flash, and run commands
    if args.command in ("build", "flash", "run"):
        for option in ("target", "board", "node", "file"):
            value = getattr(args, option)
            if value is not None and not value.strip():
                parser.error(f"Empty {option}. Omit the argument to use the default.")
        if args.file and args.target and args.target != "sandbox":
            parser.error("Use a positional target or --file, not both.")
        if args.file and args.node and args.node != "sandbox":
            parser.error("Use --node or --file, not both.")
        if args.target and args.node:
            parser.error("Choose either a positional target or --node.")
        if args.command == "flash" and args.board == "host":
            parser.error("Host binaries cannot be programmed via ST-Link.")
        if args.board is None and args.command in ("flash", "run"):
            probe = select_probe(get_stlink_probes(), args.serial_number)
            args.serial_number = probe["sn"]
            args.board, _, _ = detect_connected_board([probe])
            if args.board is None:
                parser.error("Could not identify the selected board. Specify --board.")
        target_input = args.file or args.target or args.node

        try:
            resolved_node, resolved_board, resolved_file = resolve_target(
                target_input, getattr(args, "board", None), config
            )
        except ValueError as e:
            sys.exit(f"Error: {e}")

        if args.file and not resolved_file:
            parser.error("--file requires a C source file.")
        args.node = resolved_node
        args.board = resolved_board
        args.file = resolved_file

    if args.command == "build":
        elf = build_target(args.node, args.board, args.profile, getattr(args, "file", None))
        print(f"\033[1;32m[SUCCESS] Built target binary:\033[0m {elf}")

    elif args.command == "flash":
        elf = build_target(args.node, args.board, args.profile, getattr(args, "file", None))
        flash_binary(elf, args.serial_number, board=args.board)
        print("\033[1;32m[SUCCESS] Target flashed and verified successfully.\033[0m")

    elif args.command == "run":
        elf = build_target(args.node, args.board, "debug", getattr(args, "file", None))
        if args.board == "host":
            print(f"\033[1;32m=== Executing Host SIL Sandbox ({elf}) ===\033[0m\n")
            run_cmd([elf], cwd=REPO_ROOT)
            return

        sn = flash_binary(elf, args.serial_number, board=args.board)
        port = args.port or match_serial_port(sn)
        if not port:
            print("\033[1;33mWarning: Could not automatically detect serial port. Listing available ports:\033[0m")
            if serial:
                for p in serial.tools.list_ports.comports():
                    print(f"  {p.device}: {p.description}")
            sys.exit(1)
        open_monitor(port, args.baud, getattr(args, "timeout", None))

    elif args.command == "monitor":
        if getattr(args, "rtt", False):
            open_rtt_monitor(args.elf, args.serial_number, getattr(args, "timeout", None))
            return

        port = args.port
        if not port:
            sn = args.serial_number
            if sn is None:
                probes = get_stlink_probes()
                sn = select_probe(probes)["sn"] if probes else None
            port = match_serial_port(sn)

        if not port:
            print("\033[1;31mError: No serial port could be determined automatically.\033[0m")
            if sys.platform == "darwin":
                import glob
                modems = glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*")
                if modems:
                    print(f"Found candidate USB modem ports: {modems}")
            if serial:
                ports = list(serial.tools.list_ports.comports())
                if ports:
                    print("Available serial ports:")
                    for p in ports:
                        print(f"  {p.device}: {p.description}")
            sys.exit("Please specify the port explicitly with: --port <port>")
        open_monitor(port, args.baud, getattr(args, "timeout", None))

    elif args.command == "test":
        ctest_filter = args.target or any(item is not None for item in (args.regex, args.node, args.suite))
        timed = args.soak is not None
        if args.list_tests and timed:
            test_p.error("--list selects tests. Use --dry-run to preview a timed soak.")
        if timed:
            if not math.isfinite(args.soak) or args.soak <= 0:
                test_p.error("--soak needs a positive, finite number of seconds.")
            if ctest_filter or args.python_sil or args.filter is not None:
                test_p.error("--soak cannot be combined with test selections or filters.")
        elif args.seed is not None:
            test_p.error("--seed requires --soak.")
        compact = args.compact or os.environ.get("ROV_COMPACT") == "1"
        if args.tools:
            if timed or args.python_sil or ctest_filter or args.preset is not None:
                test_p.error("--tools runs separately from CTest, --preset, --python-sil and --soak. Use -k to filter.")
            if not python_tests.run_tools(args.filter or "", compact, args.dry_run, list_tests=args.list_tests):
                sys.exit(1)
            return
        if args.python_sil and ctest_filter:
            test_p.error("--python-sil cannot be combined with --target, --node, --suite or -R. Use -k to filter.")
        if args.filter is None:
            args.filter = "" if args.python_sil else os.environ.get("ROV_TEST_FILTER", "")
        build_dir = _host_test_directory(args.preset) if args.preset is not None else "build-native"

        if args.python_sil and args.list_tests:
            if args.dry_run:
                pattern = sil_tests.PATTERNS.get(args.python_sil) or " ".join(sil_tests.LOOPBACK)
                print(f"List Python SIL {args.python_sil} ({pattern}), test ID contains {args.filter!r}")
            elif not sil_tests.run(REPO_ROOT, build_dir, args.python_sil, args.filter, compact, list_tests=True):
                sys.exit(1)
            return

        if args.preset:
            configure = ["cmake", "--preset", args.preset]
            build = ["cmake", "--build", "--preset", args.preset]
        else:
            # A configured tree retains its generator. Forcing Ninja on an
            # existing Makefiles tree fails before a single test can run.
            configure = ["cmake", "-B", build_dir]
            if not (REPO_ROOT / build_dir / "CMakeCache.txt").is_file():
                configure += ["-G", "Ninja"]
            build = ["cmake", "--build", build_dir]

        # A cached interpreter from a previous virtual environment may lack
        # the dependencies of the environment that launched this command.
        configure.append(f"-DPYTHON3_EXECUTABLE:FILEPATH={sys.executable}")
        if args.dry_run:
            show_checkout(REPO_ROOT)
            print(command_text(configure))
        else:
            run_cmd(configure, cwd=REPO_ROOT, compact=compact or timed or args.list_tests)

        targets = None
        if args.python_sil or timed:
            targets = ["sil_bridge_server"]
            if args.python_sil in ("all", "gateway", "loopback"):
                targets.append("pi_gateway")
        else:
            cmd = ctest.command(args, build_dir)
            if args.list_tests or args.filter or args.regex or args.target or args.suite or args.node not in (None, "all"):
                query = [*cmd, "--show-only=json-v1"]
                if args.dry_run:
                    print(command_text(query))
                    if args.list_tests:
                        return
                    targets = ["<selected test targets after configuration>"]
                elif args.list_tests:
                    if not ctest.show_tests(query, REPO_ROOT, args.filter):
                        sys.exit(1)
                    return
                else:
                    targets = ctest.build_targets(query, REPO_ROOT, args.filter)

        if targets:
            build += ["--target", *targets]
        if args.dry_run:
            print(command_text(build))
        elif targets != []:
            run_cmd(build, cwd=REPO_ROOT, compact=compact or timed)

        if timed:
            from tests.sil_stimulus import soak
            seed = soak.DEFAULT_SEED if args.seed is None else args.seed
            if args.dry_run:
                print(f"Private SIL soak in {build_dir} for {args.soak:g} seconds with seed {seed}")
            else:
                engine = sil_tests.selected_server(REPO_ROOT, build_dir)
                if engine is None or soak.print_report(args.soak, seed, executable=engine):
                    sys.exit(1)
            return

        if args.python_sil:
            if args.dry_run:
                print(f"Python SIL {args.python_sil} in {build_dir}, test ID contains {args.filter!r}")
            elif not sil_tests.run(REPO_ROOT, build_dir, args.python_sil, args.filter, compact):
                sys.exit(1)
            return

        if args.dry_run:
            print(command_text(cmd))
            if args.filter:
                print(f"(env ROV_TEST_FILTER={args.filter!r})")
            return

        run_cmd(cmd, cwd=REPO_ROOT, compact=compact, env_overrides={"ROV_TEST_FILTER": args.filter})

    elif args.command == "devices":
        print("\n\033[1;36m=== Connected ST-Link Probes ===\033[0m")
        try:
            probes = get_stlink_probes()
            if probes:
                for idx, p in enumerate(probes):
                    print(f"  [{idx}] SN: {p.get('sn') or 'Missing'} | Board: {p.get('board', 'Target')}")
            else:
                print("  No ST-Link probes detected.")
        except Exception as e:
            print(f"  Error enumerating probes: {e}")

        print("\n\033[1;36m=== Available Serial COM Ports ===\033[0m")
        if sys.platform == "darwin":
            import glob
            mac_ports = sorted(glob.glob("/dev/cu.usbmodem*") + glob.glob("/dev/cu.usbserial*"))
            for mp in mac_ports:
                print(f"  {mp} (macOS USB CDC)")
        if serial:
            ports = list(serial.tools.list_ports.comports())
            if ports:
                for p in ports:
                    vid_str = f"VID:{hex(p.vid)}" if getattr(p, "vid", None) else ""
                    print(f"  {p.device}: {p.description} {vid_str}")
            elif sys.platform != "darwin":
                print("  No COM ports detected.")
        print()

    elif args.command == "can":
        from tools.rov_can.cli import run as run_can
        sys.exit(run_can(args))

    elif args.command == "generate":
        target = getattr(args, "target", None) or getattr(args, "target_flag", None) or "all"
        generate_cubemx(target)

    elif args.command == "format":
        from .format import run_format
        sys.exit(run_format(check_only=args.check, paths=args.paths))

    elif args.command == "lint":
        from .lint import run_lint
        sys.exit(run_lint(args, REPO_ROOT))

    elif args.command == "context":
        from .context import show_context
        show_context(args.topic)

    elif args.command == "memory":
        from .memory import run_memory
        sys.exit(run_memory(args))

    elif args.command == "map":
        sys.path.insert(0, str(REPO_ROOT))
        from tools.gen_repo_map import main as run_map
        map_argv: list[str] = []
        if args.check:
            map_argv.append("--check")
        if args.stdout:
            map_argv.append("--stdout")
        sys.exit(run_map(map_argv))

    elif args.command == "size":
        from .size_audit import run_size_audit
        sys.exit(run_size_audit(build_dir=args.build_dir, top=args.top, as_json=args.json))

    elif args.command == "stack":
        from .stack_audit import run_stack_audit
        sys.exit(run_stack_audit(args.elf, args.entry, as_json=args.json))

