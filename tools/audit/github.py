"""GitHub PR operations for the audit system.

Hardened wrapper: gh() never raises and returns (rc, stdout, stderr); every
invocation takes cwd (so gh resolves the repo from the worktree) and env (so
tests can inject the stub PATH). PR body construction lives in cycle.py —
this module only talks to gh.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

CI_RED_CONCLUSIONS = {"FAILURE", "CANCELLED", "TIMED_OUT", "STALE",
                      "ACTION_REQUIRED"}
CI_PENDING_STATUSES = {"queued", "in_progress", "waiting", "requested"}

ACTIONABLE_WORDS = {
    "fix", "change", "please", "could you", "rename", "remove",
    "add", "update", "improve", "format", "style", "typo", "warning",
}


@dataclass
class PRComment:
    author: str
    body: str
    created_at: str


def gh(args: list[str], cwd: Path | None = None,
       env: dict | None = None) -> tuple[int, str, str]:
    """Run the gh CLI; return (returncode, stdout, stderr). Never raises.

    Missing binary -> (127, "", "gh not found: <name>").
    """
    name = "gh"
    try:
        result = subprocess.run(
            [name, *args],
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError:
        return 127, "", f"gh not found: {name}"
    except OSError as exc:
        return 1, "", f"gh failed: {exc}"
    return result.returncode, result.stdout, result.stderr


def _host_from_url(url: str) -> str | None:
    """Extract the host from a git remote URL; None when there is none.

    Handles the three forms a remote takes in practice:
      - URL style:  https://host/o/r.git, ssh://git@host/o/r.git, git://host
      - SCP style:  git@host:o/r.git  (no scheme, host before the colon)
      - local path: /tmp/mirror.git   -> None (no host to authenticate to)
    """
    url = url.strip()
    if not url:
        return None
    m = re.match(r"^[a-zA-Z][\w+.-]*://(?:[^/@]+@)?([^/?#]+)", url)
    if m:
        return m.group(1) or None
    if ":" in url:
        head = url.split(":", 1)[0]
        if "@" in head:
            head = head.rsplit("@", 1)[1]
        return head or None
    return None


def _origin_host(cwd: Path | None = None) -> str | None:
    """The host the repo's `origin` remote points at; None if absent/unparseable.

    Best-effort and side-effect free: a missing origin, a local-path mirror, or
    a git hiccup all yield None so the caller can fall back to a default host.
    """
    try:
        proc = subprocess.run(
            ["git", "remote", "get-url", "origin"],
            cwd=str(cwd) if cwd is not None else None,
            capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    return _host_from_url(proc.stdout)


def gh_auth_ok(env: dict | None = None, cwd: Path | None = None) -> bool:
    """True when gh is installed and authenticated to the repo's host.

    Option A ruling: check exactly ONE host -- the repo's own origin host --
    rather than every configured gh host, so a broken or unrelated host (e.g.
    a stale GitHub Enterprise token) cannot block the audit. The host is
    derived from the `origin` remote instead of hardcoded to github.com, so
    this also works on GitHub Enterprise; it falls back to github.com when
    origin is missing or carries no parseable host (local mirror, first run
    before a remote is configured).
    """
    host = _origin_host(cwd) or "github.com"
    rc, _, _ = gh(["auth", "status", "-h", host], env=env)
    return rc == 0


def pr_open_for(branch: str, cwd: Path | None = None,
                env: dict | None = None) -> dict | None:
    """First open PR for `branch` as a dict; None on rc!=0 or bad JSON."""
    rc, out, _ = gh(["pr", "list", "--head", branch, "--state", "open",
                     "--json", "number,url,headRefOid"], cwd=cwd, env=env)
    if rc != 0:
        return None
    try:
        prs = json.loads(out)
    except json.JSONDecodeError:
        return None
    if isinstance(prs, dict):
        return prs
    if isinstance(prs, list) and prs and isinstance(prs[0], dict):
        return prs[0]
    return None


def pr_create(branch: str, title: str, body: str, cwd: Path | None = None,
              env: dict | None = None) -> str | None:
    """Create a PR; return its URL when gh succeeds, else None.

    No --label (the label may not exist on the repo) and no --fill (it can
    open an editor and hang the job).
    """
    rc, out, _ = gh(["pr", "create", "--base", "master", "--head", branch,
                     "--title", title, "--body", body], cwd=cwd, env=env)
    if rc != 0:
        return None
    url = out.strip()
    return url if url.startswith("http") else None


def pr_edit_body(number: int, body: str, cwd: Path | None = None,
                 env: dict | None = None) -> bool:
    """Replace a PR's body; True on success."""
    rc, _, _ = gh(["pr", "edit", str(number), "--body", body],
                  cwd=cwd, env=env)
    return rc == 0


def pr_ci_status(head_sha: str, cwd: Path | None = None,
                 env: dict | None = None,
                 baseline_branch: str | None = None) -> str:
    """CI verdict for a commit: "red" / "pending" / "green" / "none".

    Red wins across all runs (a failed run behind a queued one is still
    red); empty list or rc!=0 -> "none" (no runs yet, not a verdict).

    When baseline_branch is given, a workflow that is ALSO failing on that
    branch (typically master) counts as pre-existing and does NOT make the
    verdict red -- only workflows newly failing relative to the baseline do.
    This keeps a chronically-red base branch (e.g. a cross-compile check that
    fails on master too) from permanently pausing the audit cycle, while still
    catching regressions the audit's own changes introduce.
    """
    rc, out, _ = gh(["run", "list", "--commit", head_sha,
                     "--json", "workflowName,status,conclusion", "--limit", "10"],
                    cwd=cwd, env=env)
    if rc != 0:
        return "none"
    try:
        runs = json.loads(out)
    except json.JSONDecodeError:
        return "none"
    if not isinstance(runs, list) or not runs:
        return "none"

    def latest_failed_workflows(items: list) -> set:
        latest: dict[str, str] = {}
        for r in items:
            wf = str(r.get("workflowName", ""))
            status = str(r.get("status", "")).lower()
            if status in CI_PENDING_STATUSES or wf in latest:
                continue
            latest[wf] = str(r.get("conclusion", "")).upper()
        return {wf for wf, concl in latest.items() if concl in CI_RED_CONCLUSIONS}

    pr_failed = latest_failed_workflows(runs)

    baseline_failed: set = set()
    if baseline_branch:
        rc2, out2, _ = gh(["run", "list", "--branch", baseline_branch,
                           "--json", "workflowName,status,conclusion", "--limit", "10"],
                          cwd=cwd, env=env)
        if rc2 == 0:
            try:
                base_runs = json.loads(out2)
                if isinstance(base_runs, list):
                    baseline_failed = latest_failed_workflows(base_runs)
            except json.JSONDecodeError:
                pass

    if pr_failed - baseline_failed:
        return "red"
    for run in runs:
        if str(run.get("status", "")).lower() in CI_PENDING_STATUSES:
            return "pending"
    return "green"


def get_pr_number(url: str) -> str | None:
    """Extract PR number from URL (https://github.com/org/repo/pull/123).

    None for anything else — including inputs too short to index (the old
    implementation raised IndexError on "garbage").
    """
    parts = url.rstrip("/").split("/")
    if len(parts) >= 2 and parts[-2] == "pull" and parts[-1].isdigit():
        return parts[-1]
    return None


def check_pr_comments(number: str, cwd: Path | None = None,
                      env: dict | None = None) -> list[PRComment]:
    """Check PR for review comments; return the actionable ones.

    Same actionable-word filter as before, reimplemented on the gh() tuple
    API.
    """
    rc, out, _ = gh(["pr", "view", number, "--comments", "--json", "comments"],
                    cwd=cwd, env=env)
    if rc != 0 or not out.strip():
        return []
    try:
        data = json.loads(out)
    except json.JSONDecodeError:
        return []
    if not isinstance(data, dict):
        return []

    comments = []
    for comment in data.get("comments", []):
        body = (comment.get("body") or "").lower()
        author = comment.get("author", {}).get("login", "unknown")
        created = comment.get("createdAt", "")
        if any(word in body for word in ACTIONABLE_WORDS):
            comments.append(PRComment(
                author=author,
                body=comment.get("body", ""),
                created_at=created,
            ))
    return comments


if __name__ == "__main__":
    print("github module loaded:",
          "gh, gh_auth_ok, pr_open_for, pr_create, pr_edit_body, "
          "pr_ci_status, get_pr_number, check_pr_comments")