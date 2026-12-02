#!/usr/bin/env python3
"""X19 Embedded automated code quality audit loop.

Entry point for running the audit system. Can run once or in a loop.
"""

import argparse
import signal
import sys
import time
from pathlib import Path

# Ensure tools/ is in path
sys.path.insert(0, str(Path(__file__).parent))

from audit.cycle import run_cycle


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
    args = parser.parse_args()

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
        run_cycle(dry=dry)
        return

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
            run_cycle(dry=dry)
        except Exception as e:
            print(f"\n  ✗ Error: {e}")
            import traceback
            traceback.print_exc()

        print(f"\n  Sleeping {args.interval}s until next cycle...")
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
