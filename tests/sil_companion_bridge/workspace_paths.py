"""Locate sibling X19 software repositories for the SIL companion bridge.

The embedded repository is commonly checked out as a worktree outside the
multi-repository workspace.  Do not rely on a fixed relative path; callers can
provide X19_WORKSPACE_ROOT, or the resolver searches common workspace layouts.
"""

from __future__ import annotations

import importlib.util
import os
from pathlib import Path


def _candidate_roots() -> list[Path]:
    roots: list[Path] = []
    configured_root = os.environ.get("X19_WORKSPACE_ROOT")
    if configured_root:
        return [Path(configured_root).expanduser().resolve()]

    current = Path.cwd().resolve()
    roots.extend([current, *current.parents])
    script_root = Path(__file__).resolve().parent
    roots.extend([script_root, *script_root.parents])

    # If running inside a git worktree, resolve the main repository and workspace root
    git_file = script_root.parent.parent / ".git"
    if git_file.is_file():
        try:
            content = git_file.read_text(encoding="utf-8").strip()
            if content.startswith("gitdir:"):
                worktree_gitdir = (git_file.parent / content.split(":", 1)[1].strip()).resolve()
                roots.extend([worktree_gitdir, *worktree_gitdir.parents])
        except OSError:
            pass

    # Fallback to standard development paths if not discovered via parents
    roots.append(Path.home() / "Documents" / "Engineering" / "ROV")

    unique_roots: list[Path] = []
    seen: set[Path] = set()
    for root in roots:
        normalized = root.expanduser()
        if normalized not in seen:
            seen.add(normalized)
            unique_roots.append(normalized)
    return unique_roots


def find_x19_repo_dir(repo_name: str, *, require_messaging: bool = True) -> Path:
    """Return a validated path to an X19-Core or X19-Surface checkout."""
    if repo_name == "X19-Core":
        env_name, package, schema = "X19_CORE_DIR", "src/python/messaging", "src/protocols/python/telemetry_pb2.py"
    elif repo_name == "X19-Surface":
        env_name = "X19_SURFACE_DIR"
        package, schema = "src/zmq/python/messaging", "src/zmq/protocols/python/telemetry_pb2.py"
    else:
        raise ValueError(f"Unknown companion repository: {repo_name}")
    configured = os.environ.get(env_name)
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured).expanduser())
    else:
        for root in _candidate_roots():
            candidates.extend([root / "System_Software" / repo_name, root / repo_name])

    for candidate in candidates:
        if (candidate / schema).is_file() and (not require_messaging or (candidate / package).is_dir()):
            return candidate.resolve()

    searched = "\n".join(f"  - {candidate}" for candidate in candidates)
    required = f"{package} and {schema}" if require_messaging else schema
    raise FileNotFoundError(
        f"Could not locate {repo_name} with {required}. Set {env_name} to its checkout path, "
        f"or set X19_WORKSPACE_ROOT to the multi-repository workspace root.\n"
        f"Searched:\n{searched}"
    )


def load_core_schema():
    """Load the optional dashboard schema by path without changing Python's import search order."""
    core = find_x19_repo_dir("X19-Core", require_messaging=False)
    schema = core / "src/protocols/python/telemetry_pb2.py"
    spec = importlib.util.spec_from_file_location("x19_dashboard_telemetry_pb2", schema)
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load X19-Core telemetry definitions from {schema}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
