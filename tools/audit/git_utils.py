"""Git utilities for the audit system."""

import subprocess
from pathlib import Path


def run_git(cmd: list[str], cwd: Path | None = None,
            capture: bool = True, check: bool = False) -> subprocess.CompletedProcess:
    """Run a git command."""
    return subprocess.run(
        ["git"] + cmd,
        cwd=cwd or Path(__file__).resolve().parent.parent,
        capture_output=capture,
        text=True,
        check=check,
    )


def git_stdout(*args: str, cwd: Path | None = None) -> str:
    """Run git command and return stdout."""
    return run_git(list(args), cwd=cwd).stdout.strip()


def git_fetch(cwd: Path | None = None) -> None:
    """Fetch origin/master."""
    run_git(["fetch", "origin", "master"], cwd=cwd)


def git_checkout(branch: str, create: bool = False,
                 from_branch: str | None = None, cwd: Path | None = None) -> None:
    """Checkout or create a branch."""
    if create:
        cmd = ["checkout", "-b", branch]
        if from_branch:
            cmd.append(from_branch)
        run_git(cmd, cwd=cwd)
    else:
        run_git(["checkout", branch], cwd=cwd)


def git_commit(message: str, cwd: Path | None = None) -> None:
    """Stage and commit changes."""
    run_git(["add", "-A"], cwd=cwd)
    run_git(["commit", "-m", message], cwd=cwd)


def git_push(branch: str, force: bool = False, cwd: Path | None = None) -> None:
    """Push a branch."""
    cmd = ["push"]
    if force:
        cmd += ["--force-with-lease"]
    cmd += ["origin", branch]
    run_git(cmd, cwd=cwd, check=False)


def git_diff_stat(base: str = "HEAD~1", cwd: Path | None = None) -> str:
    """Get diff stat."""
    return git_stdout("diff", "--stat", base, cwd=cwd)


def git_diff_names(base: str = "HEAD~1", cwd: Path | None = None) -> list[str]:
    """Get changed filenames."""
    output = git_stdout("diff", "--name-only", base, cwd=cwd)
    return [f for f in output.splitlines() if f.strip()]


def git_branch_list() -> list[str]:
    """List all branches."""
    return git_stdout("branch").splitlines()


def git_reset_hard(cwd: Path | None = None) -> None:
    """Hard reset to HEAD."""
    run_git(["reset", "--hard"], cwd=cwd)


def git_stash_save(include_untracked: bool = True, cwd: Path | None = None) -> None:
    """Stash changes."""
    cmd = ["stash", "save"]
    if include_untracked:
        cmd.append("--include-untracked")
    run_git(cmd, cwd=cwd, check=False)


def git_stash_pop(cwd: Path | None = None) -> None:
    """Pop stash."""
    run_git(["stash", "pop"], cwd=cwd, check=False)


def git_delete_branch(branch: str, cwd: Path | None = None) -> None:
    """Delete a branch."""
    run_git(["branch", "-D", branch], cwd=cwd, check=False)


def git_status_porcelain(cwd: Path | None = None) -> str:
    """Get git status in porcelain format."""
    return git_stdout("status", "--porcelain", cwd=cwd)


def git_show_file(path: str, cwd: Path | None = None) -> str:
    """Get staged file content."""
    return git_stdout("show", f":{path}", cwd=cwd)
