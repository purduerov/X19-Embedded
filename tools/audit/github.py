"""GitHub PR operations for the audit system."""

import subprocess
import json
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class PRComment:
    author: str
    body: str
    created_at: str


def gh(*args: str) -> str:
    """Run a gh CLI command and return stdout."""
    result = subprocess.run(
        ["gh"] + list(args),
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def create_pr(
    branch: str,
    warnings_count: int,
    test_passed: bool,
    warnings_list: list[str],
    files_changed: list[str],
    label: str = "automated-audit",
) -> Optional[str]:
    """Create a GitHub PR. Returns PR URL or None."""
    pr_body = _build_pr_body(
        warnings_count, test_passed, warnings_list, files_changed
    )

    # First try to get existing PR
    existing = _get_existing_pr_url(branch)
    if existing:
        return existing

    # Create new PR
    try:
        result = gh(
            "pr", "create",
            "--base", "master",
            "--head", branch,
            "--title", "audit: automated clang-tidy fixes",
            "--body", pr_body,
            "--label", label,
            "--fill",  # Don't open editor
        )
    except Exception:
        return None

    if not result or "already exists" in result.lower():
        return _get_existing_pr_url(branch)

    # Get PR URL
    pr_url = gh("pr", "view", "--json", "url", "-q", ".url")
    return pr_url or None


def _build_pr_body(
    warnings_count: int,
    test_passed: bool,
    warnings_list: list[str],
    files_changed: list[str],
) -> str:
    """Build PR body markdown."""
    test_status = "✅ Passed" if test_passed else "❌ Failed"
    file_list = "\n".join(f"- {f}" for f in files_changed)

    body = f"""## Automated Code Quality Audit

**Date:** {datetime.now():%Y-%m-%d %H:%M:%S}
**Tool:** clang-tidy + clang-format
**Warnings found:** {warnings_count}
**Tests:** {test_status}

### Files Changed
```
{file_list}
```
"""

    if warnings_list:
        body += f"### Warnings (sample)\n```\n"
        body += "\n".join(warnings_list[:20])
        body += "\n```\n"

    return body


def _get_existing_pr_url(branch: str) -> Optional[str]:
    """Get URL of existing PR for a branch."""
    result = gh("pr", "list", "--head", branch, "--json", "url", "-q", ".")
    if result:
        try:
            prs = json.loads(result)
            if prs:
                return prs[0].get("url") if isinstance(prs[0], dict) else prs[0]
        except json.JSONDecodeError:
            pass
    return None


def get_pr_number(url: str) -> Optional[str]:
    """Extract PR number from URL."""
    # URL format: https://github.com/org/repo/pull/123
    parts = url.rstrip("/").split("/")
    if parts[-2] == "pull" and parts[-1].isdigit():
        return parts[-1]
    return None


def check_pr_comments(pr_number: str) -> list[PRComment]:
    """Check PR for review comments. Returns list of actionable comments."""
    result = gh("pr", "view", pr_number,
                "--comments", "--json", "comments")

    if not result:
        return []

    try:
        data = json.loads(result)
    except json.JSONDecodeError:
        return []

    actionable_words = {
        "fix", "change", "please", "could you", "rename", "remove",
        "add", "update", "improve", "format", "style", "typo", "warning",
    }

    comments = []
    for comment in data.get("comments", []):
        body = (comment.get("body") or "").lower()
        author = (
            comment.get("author", {})
            .get("login", "unknown")
        )
        created = comment.get("createdAt", "")

        # Check if comment is actionable
        if any(word in body for word in actionable_words):
            comments.append(PRComment(
                author=author,
                body=comment.get("body", ""),
                created_at=created,
            ))

    return comments


if __name__ == "__main__":
    # Test PR creation with dry run
    print("PR module loaded successfully")
    print(f"  Functions: create_pr, check_pr_comments, get_pr_number")
