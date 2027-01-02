"""Main audit cycle orchestrator.

One self-sustaining cycle: doctor -> lock -> CI gate -> prune -> analyze
(read-only) -> branch-ownership guard -> format in an isolated worktree ->
commit/push as the job identity -> open/update the PR -> record state. Every
exit path persists ``last_result`` and releases the lock; the cycle maps
failures to a named :class:`CycleResult` instead of raising.
"""
from __future__ import annotations

import fcntl
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import audit.config as config
from audit import git_utils
from audit.collector import collect_all
from audit.github import (check_pr_comments, gh_auth_ok, get_pr_number,
                          pr_ci_status, pr_create, pr_edit_body, pr_open_for)
from audit.notify import notify
from audit.state import (load_state, record_job_commit, record_warning,
                         save_state, warning_fingerprint)
from audit.static_analysis import run_clang_format, run_clang_tidy
from audit.tests import run_tests

log = logging.getLogger("audit.cycle")


@dataclass(frozen=True)
class CycleResult:
    """Outcome of one cycle: a process exit code and a named result."""
    exit_code: int
    result: str


def doctor(tools: dict, repo: Path,
           env: dict | None = None) -> tuple[bool, list[str]]:
    """Pre-flight: the four tools resolve, gh is authed, origin/master fetches."""
    problems: list[str] = []
    for name in ("clang-tidy", "clang-format", "gh", "git"):
        if not tools.get(name):
            problems.append(f"{name} not found")
    if not gh_auth_ok(env=env, cwd=repo):
        problems.append("gh auth failed")
    if not git_utils.git_fetch_master(repo):
        problems.append("git fetch origin master failed")
    return (not problems), problems


def build_pr_body(cycle_ts: str, files_changed: list[str], new_warnings: list,
                  known_count: int, baseline: str, cycle_id: str) -> str:
    """Markdown PR body: cycle header, summary, changed files, top-10 warnings.

    Kept here (not in github.py) so the gh module stays a thin transport.
    """
    lines = [
        f"## Audit cycle `{cycle_id}`",
        "",
        f"**Run:** {cycle_ts}  ",
        f"**Files changed:** {len(files_changed)}  ",
        f"**New warnings:** {len(new_warnings)}  ",
        f"**Known warnings:** {known_count}  ",
        f"**Baseline tests:** {baseline}",
        "",
        "### Changed files",
        "",
    ]
    lines += [f"- `{f}`" for f in files_changed] or ["- none"]
    lines += ["", "### New warnings (top 10)", ""]
    if new_warnings:
        lines += [f"- `{w.file}:{w.check}:{w.message}`"
                  for w in new_warnings[:10]]
    else:
        lines.append("- none")
    lines += ["",
              "_CI is watched automatically each cycle; this PR updates in "
              "place._"]
    return "\n".join(lines) + "\n"


def _porcelain_path(line: str) -> str:
    """Path from a ``git status --porcelain`` line (rename-aware).

    git_stdout() strips the whole output, so the first line can lose its
    leading space (" M p" -> "M p", path shifts to column 2). Slicing from
    column 2 and lstripping the separator space yields the path for both
    shapes and for every status column pair.
    """
    body = line[2:].lstrip(" ")
    if " -> " in body:
        body = body.split(" -> ")[-1]
    return body.strip('"')


def _remove_worktree(wt: Path, repo: Path, clog) -> None:
    """Best-effort worktree removal; logs, never raises."""
    try:
        git_utils.worktree_remove(wt, repo)
    except Exception as exc:  # noqa: BLE001 - cleanup must never raise
        clog(logging.WARNING, "worktree_remove(%s) failed: %s", wt, exc)


def _pr_feedback(pr_number, repo: Path, env: dict | None, clog) -> None:
    """Report-only: log actionable PR comments; never fails the cycle."""
    try:
        comments = check_pr_comments(str(pr_number), cwd=repo, env=env)
    except Exception as exc:  # noqa: BLE001 - feedback is advisory
        clog(logging.WARNING, "pr comment check failed: %s", exc)
        return
    for c in comments:
        clog(logging.INFO, "actionable comment from %s: %s",
             c.author, c.body.strip()[:200])


def run_cycle(dry: bool = False, *, repo: Path | None = None,
              state_path: Path | None = None,
              env: dict | None = None) -> CycleResult:
    """Run one audit cycle. Returns a :class:`CycleResult`; cycle outcomes
    (doctor/lock/ownership/push/PR) map to a named result instead of raising.
    """
    repo = Path(repo) if repo is not None else config.REPO_DIR
    state_path = (Path(state_path) if state_path is not None
                  else config.STATE_PATH)
    cycle_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")

    def clog(level: int, msg: str, *args) -> None:
        log.log(level, "[audit %s] " + msg, cycle_id, *args)

    tools = config.resolve_tools()

    # -- dry run: read-only analysis; no state, no lock, no writes -----------
    if dry:
        ok, problems = doctor(tools, repo, env)
        for p in problems:
            clog(logging.WARNING, "doctor: %s", p)
        files = collect_all(repo)
        warnings = run_clang_tidy(files, repo, tools)
        _, baseline_results = run_tests()
        clog(logging.INFO, "dry: %d file(s), %d warning(s), tests: %s",
             len(files), len(warnings), baseline_results[:1] or ["n/a"])
        return CycleResult(0, "dry-ok")

    # -- load state early: the blocked path below must persist last_result --
    state, corrupt = load_state(state_path)

    # -- step 3: doctor -----------------------------------------------------
    ok, problems = doctor(tools, repo, env)
    if not ok:
        now = datetime.now(timezone.utc)
        clog(logging.WARNING, "doctor problems: %s", problems)
        notify("blocked:tools", "Audit blocked", "; ".join(problems),
               state, now)
        state.last_result = "blocked"
        save_state(state, state_path)
        return CycleResult(1, "blocked")

    # -- step 4: single-instance lock --------------------------------------
    lock_fd = None
    try:
        (repo / ".worktrees").mkdir(parents=True, exist_ok=True)
        lock_fd = os.open(str(repo / ".worktrees" / "audit.lock"),
                          os.O_CREAT | os.O_RDWR)
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if lock_fd is not None:
            os.close(lock_fd)
        clog(logging.WARNING, "another cycle holds the lock: %s", exc)
        return CycleResult(0, "locked")

    try:
        # -- step 5: corrupt-state notice + cycle bookkeeping --------------
        if corrupt:
            notify("state-corrupt", "Audit state corrupt",
                   "State file was corrupt; starting from a fresh state.",
                   state, datetime.now(timezone.utc))
        state.cycles_run += 1
        now = datetime.now(timezone.utc)

        # -- step 6: CI gate on the tracked PR -----------------------------
        if state.last_pr:
            ci = pr_ci_status(state.last_pr.get("head_sha", ""),
                              cwd=repo, env=env, baseline_branch="master")
            state.last_pr["ci_seen"] = ci
            paused = state.last_pr.get("paused", False)
            if ci == "red":
                paused = True
            elif pr_open_for(config.JOB_BRANCH, cwd=repo, env=env) is None:
                paused = False
            elif ci == "green":
                paused = False
            # ci == "pending" with the PR still open: keep the pause state.
            state.last_pr["paused"] = paused
            if paused:
                clog(logging.INFO, "CI red or PR paused; skipping this cycle")
                state.last_result = "paused"
                save_state(state, state_path)
                return CycleResult(0, "paused")

        # -- step 7: prune stale worktrees ---------------------------------
        removed = git_utils.remove_stale_worktrees(repo / ".worktrees", repo)
        if removed:
            clog(logging.INFO, "pruned %d stale worktree(s)", len(removed))

        # -- step 8: analyze (read-only; fingerprint memory) ---------------
        files = collect_all(repo)
        warnings = run_clang_tidy(files, repo, tools)
        new_warnings = []
        for w in warnings:
            fp = warning_fingerprint(w.file, w.check, w.message)
            count = record_warning(state, fp, w.file, w.check, now)
            if count == 1:
                new_warnings.append(w)
        baseline_passed, _ = run_tests()
        baseline = ("not built" if baseline_passed is None
                    else "passed" if baseline_passed else "failed")

        # -- step 9: branch-ownership guard --------------------------------
        # Fetch the job branch first so origin/<job> is fresh: a human push
        # since the last fetch must still read as "mixed" -> hands-off.
        git_utils.fetch_branch(config.JOB_BRANCH, repo)
        kind, _commits = git_utils.branch_ownership(
            config.JOB_BRANCH, repo, config.JOB_EMAIL, state.job_commits)
        pr = pr_open_for(config.JOB_BRANCH, cwd=repo, env=env)
        if kind == "mixed":
            clog(logging.WARNING, "human commits on %s; handing off",
                 config.JOB_BRANCH)
            notify("ownership-conflict", "Audit hands-off",
                   f"Human commits on {config.JOB_BRANCH}; leaving the "
                   "branch alone.", state, now)
            state.last_result = "hands-off"
            save_state(state, state_path)
            return CycleResult(0, "hands-off")
        if kind == "all-job" and pr is None:
            ok_del, del_out = git_utils.delete_remote_branch(
                config.JOB_BRANCH, repo)
            if not ok_del:
                clog(logging.WARNING, "delete_remote_branch failed: %s",
                     del_out.strip())
            base = "origin/master"
        elif kind == "all-job":
            base = f"origin/{config.JOB_BRANCH}"
        else:  # absent
            base = "origin/master"

        # -- step 10: isolated worktree ------------------------------------
        wt = repo / ".worktrees" / f"audit-{cycle_id}"
        try:
            git_utils.worktree_add(base, wt, repo)
        except Exception as exc:  # noqa: BLE001 - map to blocked, not crash
            clog(logging.ERROR, "worktree_add(%s) failed: %s", base, exc)
            _remove_worktree(wt, repo, clog)
            state.last_result = "blocked"
            save_state(state, state_path)
            return CycleResult(1, "blocked")

        try:
            # -- step 11: format in the worktree ---------------------------
            changed = run_clang_format(files, wt, tools["clang-format"])
            modified = [_porcelain_path(ln)
                        for ln in git_utils.status_porcelain(wt).splitlines()
                        if ln.strip()]
            fileset = set(files)
            extras = [p for p in modified if p not in fileset]
            if extras:
                clog(logging.WARNING,
                     "worktree shows out-of-scope changes (not staged): %s",
                     extras)

            # -- step 12: nothing to do ------------------------------------
            if not changed:
                clog(logging.INFO, "no formatting changes; nothing to do")
                state.last_run = now.isoformat()
                state.last_result = "no-changes"
                save_state(state, state_path)
                return CycleResult(0, "no-changes")

            # -- step 13: commit + push (with one retry) -------------------
            git_utils.stage_paths(changed, wt)
            staged = git_utils.staged_names(wt)
            if not set(staged) <= fileset:
                clog(logging.ERROR,
                     "staged files outside audit scope: %s; aborting", staged)
                state.last_result = "blocked"
                save_state(state, state_path)
                return CycleResult(1, "blocked")
            message = (
                f"audit: clang-format fixes ({len(staged)} files)\n\n"
                f"cycle: {cycle_id}\n"
                f"warnings: {len(new_warnings)} new / "
                f"{len(state.known_warnings)} known\n"
                f"baseline tests: {baseline}\n")
            sha = git_utils.commit_as_job(message, wt, config.JOB_NAME,
                                          config.JOB_EMAIL)
            record_job_commit(state, sha)
            ok_push, push_out = git_utils.push_head(config.JOB_BRANCH, wt)
            if not ok_push:
                clog(logging.WARNING,
                     "push failed (%s); fetching + re-checking ownership",
                     push_out.strip())
                git_utils.fetch_branch(config.JOB_BRANCH, repo)
                kind2, _ = git_utils.branch_ownership(
                    config.JOB_BRANCH, repo, config.JOB_EMAIL,
                    state.job_commits)
                if kind2 == "mixed":
                    notify("push-conflict", "Audit push conflict",
                           "Branch moved with human commits; not "
                           "force-pushing.", state, now)
                    state.last_result = "push-conflict"
                    save_state(state, state_path)
                    return CycleResult(1, "push-conflict")
                ok_push, push_out = git_utils.push_head(config.JOB_BRANCH, wt)
                if not ok_push:
                    notify("push-conflict", "Audit push conflict",
                           "Push rejected twice; leaving remote untouched.",
                           state, now)
                    state.last_result = "push-conflict"
                    save_state(state, state_path)
                    return CycleResult(1, "push-conflict")

            # -- step 14: open or update the PR ----------------------------
            head = git_utils.head_sha(wt)
            body = build_pr_body(
                now.strftime("%Y-%m-%d %H:%M:%S UTC"), changed,
                new_warnings, len(state.known_warnings), baseline, cycle_id)
            if pr is not None:
                pr_number = pr.get("number")
                pr_edit_body(int(pr_number), body, cwd=repo, env=env)
                notify(f"pr-updated:{pr_number}:{head}", "Audit PR updated",
                       f"PR #{pr_number} updated ({len(staged)} files).",
                       state, now)
                _pr_feedback(pr_number, repo, env, clog)
            else:
                title = (f"audit: automated clang-format fixes "
                         f"({len(staged)} files)")
                url = pr_create(config.JOB_BRANCH, title, body,
                                cwd=repo, env=env)
                notify("pr-ready", "Audit PR ready",
                       url or "PR created (no URL returned).", state, now)
                number = get_pr_number(url or "")
                state.last_pr = {
                    "number": int(number) if number else 0,
                    "url": url or "",
                    "head_sha": head,
                    "ci_seen": "none",
                    "paused": False,
                }
                if number:
                    _pr_feedback(number, repo, env, clog)

            # -- step 15: success ------------------------------------------
            state.last_run = now.isoformat()
            state.last_result = "ok"
            save_state(state, state_path)
            clog(logging.INFO, "cycle ok: %d file(s), %d new warning(s)",
                 len(staged), len(new_warnings))
            return CycleResult(0, "ok")
        finally:
            _remove_worktree(wt, repo, clog)
    finally:
        if lock_fd is not None:
            os.close(lock_fd)