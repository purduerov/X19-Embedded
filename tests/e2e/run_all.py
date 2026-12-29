#!/usr/bin/env python3
"""Run the E2E suite in a disposable copy of the current sources, including local edits."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_PATHS = (
    "CMakeLists.txt", "CMakePresets.json", "rov.py", "rov.toml", "docs/sil_simulation_guide.md",
    "boards", "bootloader", "cmake", "drivers", "nodes", "sandbox", "services", "shared", "tests", "tools",
)


def copy_sources(root: Path, destination: Path) -> None:
    """Avoid existing build trees, generated binaries and links back into the checkout."""
    ignore_outputs = shutil.ignore_patterns(
        "build", "build-*", "CMakeFiles", "CMakeCache.txt", "__pycache__", ".git", ".venv",
        "*.elf", "*.o", "*.obj", "*.map", "*.pyc",
    )

    def ignored(directory, names):
        excluded = ignore_outputs(directory, names)
        return excluded | {name for name in names if (Path(directory) / name).is_symlink()}

    for name in SOURCE_PATHS:
        source = root / name
        if source.resolve() != root.resolve() / name:
            raise ValueError(f"Expected a local source path: {source}")
        if source.is_dir():
            if destination.resolve().is_relative_to(source.resolve()):
                raise ValueError(f"Choose a temporary directory outside {source}")
            shutil.copytree(source, destination / name, ignore=ignored)
        else:
            (destination / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination / name)


def main() -> int:
    # A fresh interpreter resolves all imports, CMake trees and scratch fixtures
    # relative to the copy even if the launcher was invoked with python -m.
    with tempfile.TemporaryDirectory(prefix="x19-e2e-") as tmp:
        root = Path(tmp).resolve()
        copy_sources(REPO_ROOT, root)
        env = os.environ.copy()
        for name in ("PYTHONPATH", "ROV_TEST_FILTER", "ROV_COMPACT", "X19_SIL_SERVER"):
            env.pop(name, None)
        return subprocess.run(
            [sys.executable, "tests/e2e/_suite.py", *sys.argv[1:]], cwd=root, env=env,
        ).returncode


if __name__ == "__main__":
    sys.exit(main())
