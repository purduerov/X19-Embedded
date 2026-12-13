"""Unit test runner for the audit system."""

import os
import subprocess
from pathlib import Path

import audit.config as config


def run_tests() -> tuple[bool | None, list[str]]:
    """Run all unit test binaries in config.TEST_DIR.

    Returns (all_passed, results). `all_passed` is None when the baseline
    itself is unavailable (test dir not built / no binaries) — an honest
    "unknown" the cycle must not read as failure (spec G5). Executable
    discovery uses os.access: macOS test binaries are Mach-O, and the old
    `file`-output ELF check never matched here.
    """
    test_dir = config.TEST_DIR

    if not test_dir.is_dir():
        return None, ["not built"]

    tests = sorted([
        t for t in test_dir.iterdir()
        if t.name.startswith("test_") and t.is_file()
        and os.access(t, os.X_OK)
    ])

    if not tests:
        return None, ["no binaries"]

    results = []
    all_passed = True

    for test_path in tests:
        try:
            result = subprocess.run(
                [str(test_path)],
                cwd=config.REPO_DIR,
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            passed = result.returncode == 0
        except subprocess.TimeoutExpired:
            passed = False
            result = None

        name = test_path.name
        status = "✓" if passed else "✗"
        results.append(f"{status} {name}")

        if not passed:
            all_passed = False
            if result and result.stdout:
                results.append(f"    {result.stdout.strip()[:100]}")

    return all_passed, results


if __name__ == "__main__":
    passed, results = run_tests()
    label = ("All passed" if passed
             else "baseline unavailable" if passed is None
             else "Some failed")
    print(f"\nTests: {label}")
    for r in results:
        print(f"  {r}")