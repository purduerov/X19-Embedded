"""Unit test runner for the audit system."""

import subprocess
from pathlib import Path

import audit.config as config


def run_tests() -> tuple[bool, list[str]]:
    """Run all unit tests. Returns (all_passed, results)."""
    test_dir = config.TEST_DIR

    if not test_dir.is_dir():
        return False, ["Test directory not found"]

    # Find test binaries
    tests = sorted([
        t for t in test_dir.iterdir()
        if t.name.startswith("test_") and t.is_file()
        and subprocess.run(["file", str(t)], capture_output=True).stdout
        .startswith(b"ELF")  # Check it's an executable
    ])

    if not tests:
        # Fallback: check for any test_ files that are executable
        tests = sorted([
            t for t in test_dir.iterdir()
            if t.name.startswith("test_") and t.is_file()
            and t.stat().st_mode & 0o111
        ])

    if not tests:
        return False, ["No test binaries found"]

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
    print(f"\nTests: {'All passed' if passed else 'Some failed'}")
    for r in results:
        print(f"  {r}")
