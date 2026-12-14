#!/usr/bin/env python3
"""X19 Embedded automated code quality audit loop.

Entry point for running the audit system. Can run once or in a loop.
"""

import argparse
import logging
import os
import signal
import sys
import time
from pathlib import Path

# Ensure tools/ is in path
sys.path.insert(0, str(Path(__file__).parent))

from audit import config
from audit.cycle import run_cycle
from audit.github import gh_auth_ok
from audit.git_utils import git_fetch_master
from audit.state import load_state


def _doctor_report() -> int:
    """Pre-flight report: per-tool paths, gh auth, fetch, state file, lock dir.

    Returns the process exit code: 0 when every check that gates a cycle
    passes (all tools resolve, gh authed, origin/master fetches, lock dir
    writable), else 1. Read-only — creates no worktrees and takes no lock.
    The state file's presence is informational (absent is normal on a first
    run), so it is reported but not gated.
    """
    tools = config.resolve_tools()
    lines: list[str] = []
    ok = True
    for name in ("clang-tidy", "clang-format", "gh", "git"):
        path = tools.get(name)
        lines.append(f"  {name}: {path if path else 'MISSING'}")
        if not path:
            ok = False

    gh_ok = gh_auth_ok(cwd=config.REPO_DIR)
    lines.append(f"  gh auth: {'ok' if gh_ok else 'FAIL'}")
    ok = ok and gh_ok

    fetch_ok = git_fetch_master(config.REPO_DIR)
    lines.append(f"  git fetch origin master: {'ok' if fetch_ok else 'FAIL'}")
    ok = ok and fetch_ok

    state_present = config.STATE_PATH.exists()
    lines.append(
        f"  state file: {config.STATE_PATH} "
        f"({'present' if state_present else 'absent'})"
    )

    lock_dir = config.WORKTREE_ROOT
    if lock_dir.exists():
        lock_writable = os.access(lock_dir, os.W_OK)
    else:
        # Not created yet: the cycle mkdir -p's it, so asking whether the
        # parent is writable answers "can the lock land here?".
        lock_writable = os.access(lock_dir.parent, os.W_OK)
    lines.append(f"  lock dir writable: {'yes' if lock_writable else 'no'}")
    ok = ok and lock_writable

    print("doctor report:")
    for line in lines:
        print(line)
    return 0 if ok else 1


def _status_report() -> int:
    """Print the persisted state summary; returns the process exit code (0)."""
    if not config.STATE_PATH.exists():
        print("no state yet")
        return 0
    state, _corrupt = load_state(config.STATE_PATH)
    pr = state.last_pr or {}
    print(f"last_run: {state.last_run}")
    print(f"last_result: {state.last_result}")
    print(f"cycles_run: {state.cycles_run}")
    print(f"known_warnings: {len(state.known_warnings)}")
    print(
        f"last_pr: number={pr.get('number')} url={pr.get('url')} "
        f"head_sha={pr.get('head_sha')} ci_seen={pr.get('ci_seen')} "
        f"paused={pr.get('paused')}"
    )
    print(f"notify_keys: {len(state.notify_keys)}")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(
        description="X19 Embedded automated code quality audit"
    )
    parser.add_argument(
        "--once", action="store_true",
        help="Run one cycle and exit"
    )
    parser.add_argument(
        "--dry", action="store_true",
        help="Dry run (no commits or PRs)"
    )
    parser.add_argument(
        "--interval", type=int, default=3600,
        help="Seconds between cycles (default: 3600)"
    )
    parser.add_argument(
        "--verbose", action="store_true",
        help="Enable verbose logging"
    )
    parser.add_argument(
        "--doctor", action="store_true",
        help="Pre-flight report; exit 0 when all checks pass"
    )
    parser.add_argument(
        "--status", action="store_true",
        help="Print the persisted state summary and exit"
    )
    args = parser.parse_args()

    # Configure logging so cycle results are observable. Without this, every
    # INFO-level result (files scanned, warnings found, test baseline, cycle
    # outcome) is dropped by Python's default WARNING-only handler: the job
    # runs but reports nothing. --verbose raises the level to DEBUG.
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )

    # --doctor / --status are read-only reports: handle them before the
    # banner so they stay quiet and side-effect-free.
    if args.doctor:
        sys.exit(_doctor_report())
    if args.status:
        sys.exit(_status_report())

    dry = args.dry

    print("=" * 60)
    print("  X19 Embedded Automated Audit System")
    print("=" * 60)
    print(f"  Interval: {args.interval}s")
    print(f"  Dry mode: {dry}")
    print(f"  Tools: clang-tidy, clang-format, gh")
    print("=" * 60)
    print()

    if args.once:
        result = run_cycle(dry=dry)
        print(f"  Cycle result: {result.result}")
        sys.exit(result.exit_code)

    # Signal handler for graceful shutdown
    def signal_handler(signum, frame):
        print("\n  Shutting down...")
        sys.exit(0)

    signal.signal(signal.SIGINT, signal_handler)
    signal.signal(signal.SIGTERM, signal_handler)

    # Main loop
    cycle_count = 0
    while True:
        try:
            cycle_count += 1
            print(f"\n{'#' * 60}")
            print(f"  Cycle #{cycle_count}")
            print(f"{'#' * 60}")
            result = run_cycle(dry=dry)
            print(f"  Cycle #{cycle_count} result: {result.result}")
        except Exception as e:
            print(f"\n  ✗ Error: {e}")
            import traceback
            traceback.print_exc()

        print(f"\n  Sleeping {args.interval}s until next cycle...")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
