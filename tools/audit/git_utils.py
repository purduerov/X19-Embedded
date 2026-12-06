"""Git primitives for the isolated audit cycle (spec G1/G3/G7).

The main working tree is NEVER mutated by the job: no checkout, no stash, no
reset --hard, no force-push, no `git add -A`. Every mutating operation runs
inside a throwaway worktree or against an explicit refspec, and the job only
ever pushes its own branch (config.JOB_BRANCH) via fast-forward.

The functions that used to enable the 2026-12-05 sabotage of PR #314
(git_checkout, git_commit, git_push, git_reset_hard, git_stash_save,
git_stash_pop, git_delete_branch, git_branch_list, git_diff_stat,
git_show_file) are deleted on purpose — anti-goals A1/A2.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path


def run_git(cmd: list[str], cwd: Path,
            check: bool = False) -> subprocess.CompletedProcess:
    """Run a git command in `cwd` (required — the implicit tools/ default is
    gone so no operation can accidentally touch the wrong tree)."""
    return subprocess.run(
        ["git", *cmd],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=check,
    )


def git_stdout(cmd: list[str], cwd: Path) -> str:
    """Run git command in `cwd` and return stripped stdout."""
    return run_git(cmd, cwd).stdout.strip()


def git_fetch_master(cwd: Path) -> bool:
    """`git fetch origin master`; True on rc 0."""
    return run_git(["fetch", "origin", "master"], cwd).returncode == 0


def fetch_branch(branch: str, cwd: Path) -> bool:
    """`git fetch origin <branch>`; False if the ref doesn't exist or the
    fetch fails (never raises). On modern git this also refreshes the
    origin/<branch> remote-tracking ref."""
    return run_git(["fetch", "origin", branch], cwd).returncode == 0


def worktree_add(base_ref: str, path: Path, cwd: Path) -> None:
    """Create a detached throwaway worktree at `path` from `base_ref`."""
    run_git(["worktree", "add", "--detach", str(path), base_ref], cwd,
            check=True)


def worktree_remove(path: Path, cwd: Path) -> None:
    """Remove a worktree (force — throwaway trees may hold build artifacts)."""
    run_git(["worktree", "remove", "--force", str(path)], cwd, check=True)


def worktree_prune(cwd: Path) -> None:
    """Prune stale worktree metadata (e.g. after a killed cycle)."""
    run_git(["worktree", "prune"], cwd, check=True)


def remove_stale_worktrees(root: Path, cwd: Path) -> list[Path]:
    """Delete `root/audit-*` directories, then prune worktree metadata.

    Only the job's own `audit-*` namespace is touched (spec G7 recovery);
    returns the removed directories.
    """
    removed: list[Path] = []
    for p in sorted(root.glob("audit-*")):
        if p.is_dir():
            shutil.rmtree(p)
            removed.append(p)
    worktree_prune(cwd)
    return removed


def branch_ownership(branch: str, cwd: Path, identity_email: str,
                     known_shas: list[str]) -> tuple[str, list[tuple[str, str]]]:
    """Classify origin/<branch> commits ahead of origin/master.

    Returns ("absent", []) when the remote branch doesn't exist; else
    ("all-job", pairs) when every commit is authored by identity_email or is
    a known job sha, otherwise ("mixed", pairs). Pairs are (sha, author
    email), oldest-first per git log order.
    """
    if run_git(["rev-parse", "--verify", f"origin/{branch}"], cwd).returncode != 0:
        return "absent", []
    out = git_stdout(
        ["log", "--format=%H%x00%ae", f"origin/{branch}", "^origin/master"], cwd)
    pairs: list[tuple[str, str]] = []
    for line in out.splitlines():
        if not line.strip():
            continue
        sha, _, email = line.partition("\0")
        pairs.append((sha, email))
    known = set(known_shas)
    if all(email == identity_email or sha in known for sha, email in pairs):
        return "all-job", pairs
    return "mixed", pairs


def stage_paths(paths: list[str], cwd: Path) -> None:
    """Stage exactly the given paths — never `git add -A` (anti-goal A2)."""
    run_git(["add", "--", *paths], cwd, check=True)


def staged_names(cwd: Path) -> list[str]:
    """Names currently staged (git diff --cached --name-only)."""
    out = git_stdout(["diff", "--cached", "--name-only"], cwd)
    return [line for line in out.splitlines() if line.strip()]


def commit_as_job(message: str, cwd: Path, name: str, email: str) -> str:
    """Commit staged changes as the job identity; returns the HEAD sha."""
    run_git(["-c", f"user.name={name}", "-c", f"user.email={email}",
             "commit", "-m", message], cwd, check=True)
    return git_stdout(["rev-parse", "HEAD"], cwd)


def push_head(branch: str, cwd: Path) -> tuple[bool, str]:
    """Fast-forward push HEAD to origin/<branch>. Never force (anti-goal
    A1); a rejected push leaves the remote untouched."""
    proc = run_git(["push", "origin", f"HEAD:refs/heads/{branch}"], cwd)
    return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")


def delete_remote_branch(branch: str, cwd: Path) -> tuple[bool, str]:
    """Delete origin/<branch> (the job's own branch, when it must go)."""
    proc = run_git(["push", "origin", f":{branch}"], cwd)
    return proc.returncode == 0, (proc.stdout or "") + (proc.stderr or "")


def status_porcelain(cwd: Path) -> str:
    """git status --porcelain (used to prove the main tree stays untouched)."""
    return git_stdout(["status", "--porcelain"], cwd)


def head_sha(cwd: Path) -> str:
    """HEAD commit sha of the tree at `cwd`."""
    return git_stdout(["rev-parse", "HEAD"], cwd)