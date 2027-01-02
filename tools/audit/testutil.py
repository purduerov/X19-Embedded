"""Test-only fixtures for the audit tooling suite (not shipped logic).

Builds a scratch remote (bare repo) + clone + stub `gh` so cycle-level tests
can exercise real git operations against a fake remote without touching the
network or the real repository.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

STUB_GH = """#!/bin/sh
echo "$@" >> "$GH_LOG"
case "$1 $2" in
  "auth status") exit 0 ;;
  "pr list")
    if [ -f "$GH_LOG.pr_open" ]; then
      echo '[{"number":1,"url":"https://github.com/x/y/pull/1","headRefOid":"abc"}]'
    else
      echo '[]'
    fi ;;
  "pr create") echo "https://github.com/x/y/pull/1" ;;
  "pr edit") exit 0 ;;
  "run list")
    case "$*" in
      *"--branch"*)
        if [ -f "$GH_LOG.ci_base_recovered" ]; then
          echo '[{"workflowName":"CI","status":"completed","conclusion":"SUCCESS"},{"workflowName":"CI","status":"completed","conclusion":"FAILURE"}]'
        elif [ -f "$GH_LOG.ci_base_red" ]; then
          echo '[{"workflowName":"CI","status":"completed","conclusion":"FAILURE"}]'
        else echo '[]'; fi ;;
      *)
        if [ -f "$GH_LOG.ci_red" ]; then
          echo '[{"workflowName":"CI","status":"completed","conclusion":"FAILURE"}]'
        elif [ -f "$GH_LOG.ci_green" ]; then
          echo '[{"workflowName":"CI","status":"completed","conclusion":"SUCCESS"}]'
        else echo '[]'; fi ;;
    esac ;;
  *) exit 0 ;;
esac
"""


@dataclass
class ScratchEnv:
    tmp: Path
    bare: Path
    repo: Path
    stub_bin: Path
    gh_log: Path


def _run(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True,
                   check=True)


def git(repo: Path, *args: str, check: bool = True) -> str:
    """Run git in repo, return stdout. `check=False` for probes that exit
    nonzero on purpose (e.g. `symbolic-ref -q HEAD` on a detached HEAD)."""
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True,
                          text=True, check=check)
    return proc.stdout


def make_scratch(tmp: Path) -> ScratchEnv:
    """bare remote + clone with an initial master commit + stub gh + gh log."""
    bare = tmp / "bare.git"
    repo = tmp / "repo"
    _run(tmp, "-c", "init.defaultBranch=master", "init", "--bare", "-q", str(bare))
    _run(tmp, "clone", "-q", str(bare), str(repo))  # warns: empty repo, rc 0
    _run(repo, "config", "user.name", "seed")
    _run(repo, "config", "user.email", "seed@x19.local")
    # Replicate the real repo's #315 state: .worktrees/ is gitignored, so the
    # cycle's worktree root + audit.lock never surface in `git status
    # --porcelain`. The A1 "main tree untouched" guarantee depends on this, so
    # the scratch fixture must match production or the harness would see a
    # false positive (.worktrees/ appearing as untracked after a cycle).
    info_exclude = repo / ".git" / "info" / "exclude"
    info_exclude.parent.mkdir(parents=True, exist_ok=True)
    _prev = info_exclude.read_text() if info_exclude.exists() else ""
    info_exclude.write_text(_prev + ".worktrees/\n")
    seed_dir = repo / "drivers" / "src"
    seed_dir.mkdir(parents=True)
    # clang-format-clean under the LLVM default (the scratch has no
    # .clang-format, and clang-format -i collapses short functions to one
    # line): the cycle formats every collected file, so the fixture seed
    # must not itself count as a formatting change.
    (seed_dir / "seed.c").write_text("int seed(void) { return 0; }\n")
    # Realistic repo config: clang-tidy 21 refuses to run with no checks
    # enabled ("Error: no checks enabled."), so the scratch repo needs one
    # or every analysis silently finds nothing.
    (repo / ".clang-tidy").write_text(
        "Checks: >-\n  -*,\n  bugprone-*,\n  cert-*,\n"
        "  clang-analyzer-*,\n  -bugprone-easily-swappable-parameters\n")
    _run(repo, "add", "drivers/src/seed.c", ".clang-tidy")
    _run(repo, "commit", "-qm", "seed")
    _run(repo, "push", "-q", "origin", "master")

    stub_bin = tmp / "stub"
    stub_bin.mkdir()
    gh = stub_bin / "gh"
    gh.write_text(STUB_GH)
    gh.chmod(0o755)
    gh_log = tmp / "gh.log"
    gh_log.write_text("")
    return ScratchEnv(tmp=tmp, bare=bare, repo=repo, stub_bin=stub_bin,
                      gh_log=gh_log)


def stub_env(env: ScratchEnv) -> dict:
    """Environment for subprocesses that should see the stub gh and GH_LOG.

    NOTE: os.environ is splatted FIRST so the stub PATH and GH_LOG win.
    """
    return {
        **os.environ,
        "PATH": f"{env.stub_bin}:{os.environ['PATH']}",
        "GH_LOG": str(env.gh_log),
    }


def plant_unformatted(repo: Path) -> str:
    """Commit a badly formatted file as a human author; returns the relpath."""
    rel = "drivers/src/audit_target.c"
    (repo / rel).write_text("int  add(int a,int b){return a+b;}\n")
    _run(repo, "add", rel)
    subprocess.run(
        ["git", "-c", "user.name=human", "-c", "user.email=human@x19.local",
         "commit", "-qm", "plant", "--author=human <human@x19.local>"],
        cwd=repo, capture_output=True, text=True, check=True)
    _run(repo, "push", "-q", "origin", "master")
    return rel