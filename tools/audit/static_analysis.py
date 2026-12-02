"""Static analysis using clang-tidy and clang-format."""

import subprocess
from pathlib import Path

import audit.config as config


def run_clang_tidy(files: list[str], checks: str | None = None) -> tuple[int, list[str]]:
    """Run clang-tidy on files and return (warning_count, warnings)."""
    if not files:
        return 0, []

    checks = checks or config.CHECKS
    cmd = [
        config.CLANG_TIDY,
        f"--checks={checks}",
        "--format-style=file",
        *files,
        "--",
        "-std=c11", *config.INCLUDE_FLAGS.split(),
    ]

    try:
        result = subprocess.run(
            cmd,
            cwd=config.REPO_DIR,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        print(f"clang-tidy not found at {config.CLANG_TIDY}")
        return 0, []

    output = result.stdout + result.stderr
    warnings = [line for line in output.splitlines()
                if "warning:" in line.lower()]

    return len(warnings), warnings


def run_clang_format(files: list[str]) -> list[str]:
    """Run clang-format in-place on files. Returns list of modified files."""
    modified = []
    for f in files:
        filepath = config.REPO_DIR / f
        try:
            subprocess.run(
                [config.CLANG_FORMAT, "-i", str(filepath)],
                capture_output=True,
                check=False,
            )
            modified.append(f)
        except Exception as e:
            print(f"  ✗ Failed to format {f}: {e}")

    return modified


if __name__ == "__main__":
    from audit.collector import collect_all
    files = collect_all()
    count, warnings = run_clang_tidy(files)
    print(f"Found {count} warnings in {len(files)} files")
    if warnings:
        print("\nSample warnings:")
        for w in warnings[:5]:
            print(f"  {w}")
