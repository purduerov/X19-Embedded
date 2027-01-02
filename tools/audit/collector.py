"""Source file collector for the audit system."""

import fnmatch
from pathlib import Path
from typing import Iterable

import audit.config as config


def is_excluded(filepath: str) -> bool:
    """Check if a file path matches any exclusion pattern."""
    for pattern in config.EXCLUDE_PATTERNS:
        if "*" in pattern:
            if fnmatch.fnmatch(filepath, pattern):
                return True
        elif pattern in filepath:
            return True
    return False


def collect_files(directory: str, repo: Path,
                  extensions: Iterable[str] = ("*.c", "*.cpp", "*.h")
                  ) -> list[str]:
    """Collect files under repo/directory matching extensions.

    The path source is a parameter (was config.REPO_DIR) so the cycle can
    collect inside the throwaway worktree; filtering is unchanged.
    """
    repo_dir = Path(repo)
    dir_path = repo_dir / directory

    if not dir_path.is_dir():
        return []

    files = []
    for ext in extensions:
        for f in dir_path.rglob(ext):
            rel = str(f.relative_to(repo_dir))
            if not is_excluded(rel):
                files.append(rel)
    return files


def collect_all(repo: Path = config.REPO_DIR) -> list[str]:
    """Collect all source files to audit under `repo` (default: real repo)."""
    all_files = []
    for dir_path in config.AUDIT_DIRS:
        all_files.extend(collect_files(dir_path, repo))
    return sorted(set(all_files))  # Deduplicate


if __name__ == "__main__":
    files = collect_all()
    print(f"Found {len(files)} files:")
    for f in files:
        print(f"  {f}")