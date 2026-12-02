"""Main audit cycle orchestrator."""

import subprocess
from pathlib import Path

import audit.config as config
from audit.collector import collect_all
from audit.static_analysis import run_clang_tidy, run_clang_format
from audit.tests import run_tests
from audit.git_utils import (
    git_fetch, git_checkout, git_commit, git_push,
    git_diff_names, git_status_porcelain,
    git_branch_list, git_reset_hard, git_stash_save,
    git_stash_pop, git_delete_branch,
)
from audit.github import create_pr, get_pr_number, check_pr_comments


def log(msg: str, prefix: str = "[audit]") -> None:
    """Print a log message."""
    print(f"{prefix} {msg}")


def run_cycle(dry: bool = False) -> bool:
    """Run a single audit cycle. Returns True on success."""
    log("=" * 60, "  ")
    log("Audit Cycle")
    log(f"  {subprocess.check_output(['date']).decode().strip()}")
    log("=" * 60, "  ")

    # 1. Collect files
    files = collect_all()
    log(f"  Files to analyze: {len(files)}")

    if not files:
        log("  No files to analyze")
        return True

    # 2. Static analysis
    warnings_count, warnings_list = run_clang_tidy(files)
    log(f"  Static analysis: {warnings_count} warnings found")

    # 3. Auto-format (only if not dry)
    if not dry:
        run_clang_format(files)

    # 4. Run tests
    test_passed, test_results = run_tests()
    if not test_passed:
        log("  Tests failed (pre-existing)")

    # 5. Dry mode exit
    if dry:
        log("  (DRY) No changes committed or PR created")
        return True

    # 6. Prepare branch for changes
    git_fetch()
    git_checkout("master")
    git_stash_save()

    # Create or reset audit branch
    branch_name = "audit/fix"
    if branch_name in git_branch_list():
        git_checkout(branch_name)
        git_reset_hard("origin/master")
    else:
        git_checkout(branch_name, create=True, from_branch="origin/master")

    # 7. Apply formatting and check for changes
    run_clang_format(files)

    # Check for changes using git status
    status = git_status_porcelain()
    if not status or status.strip() == "":
        log("  No actual changes detected (formatting already applied)")
        git_checkout("master")
        git_delete_branch(branch_name)
        git_stash_pop()
        return True

    modified_files = [s.split()[1] for s in status.splitlines() if len(s.split()) >= 2]
    log(f"  Changes detected: {len(modified_files)} file(s) modified")

    # 8. Commit and push
    git_commit("audit: automated clang-tidy fixes")
    git_push(branch_name, force=True)

    # 9. Create PR
    files_changed = git_diff_names("HEAD~1")
    pr_url = create_pr(
        branch=branch_name,
        warnings_count=warnings_count,
        test_passed=test_passed,
        warnings_list=warnings_list[:10],
        files_changed=files_changed,
    )

    if pr_url:
        log(f"  PR created: {pr_url}")

        # 10. Check PR comments
        pr_number = get_pr_number(pr_url)
        if pr_number:
            _check_pr_feedback(pr_number, branch_name)
    else:
        log("  PR creation failed")
        return False

    # 11. Cleanup
    git_checkout("master")
    git_delete_branch(branch_name)
    git_stash_pop()

    return True


def _check_pr_feedback(pr_number: str, branch: str) -> None:
    """Check and log PR review feedback."""
    comments = check_pr_comments(pr_number)

    if not comments:
        log(f"  ℹ No actionable comments on PR #{pr_number}")
        return

    log(f"  ⚠ {len(comments)} actionable comment(s) on PR #{pr_number}:")
    for comment in comments:
        log(f"    - {comment.author}: {comment.body[:100]}...")
    log("  ℹ Manual review recommended")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry", action="store_true")
    args = parser.parse_args()
    run_cycle(dry=args.dry)
