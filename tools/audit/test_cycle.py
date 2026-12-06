"""Cycle-level tests: the orchestration contract of run_cycle (Task 8).

Exercises the full cycle against a scratch bare remote + clone + stub gh,
so real git operations run without network or the real repository.

Helpers mirror test_git_utils (commit_as / second-clone-of-bare); the only
new ones are write_formatted_file and seed_state_with_last_pr.
"""
from __future__ import annotations

import fcntl
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import audit.config as config
from audit import git_utils
from audit.cycle import build_pr_body, doctor, run_cycle
from audit.state import AuditState, load_state, save_state
from audit.static_analysis import Warning
from audit.testutil import git, make_scratch, plant_unformatted, stub_env


def commit_as(cwd, msg, email):
    """Append one commit authored by `email` (same helper as test_git_utils)."""
    seed = Path(cwd) / "drivers" / "src" / "seed.c"
    seed.write_text(seed.read_text() + f"// {msg}\n")
    git(cwd, "-c", "user.name=test", "-c", f"user.email={email}",
        "commit", "-qam", msg)
    return git(cwd, "rev-parse", "HEAD").strip()


def second_clone(env, name="clone2"):
    """A fresh clone of the bare remote (task-4 clone_of_remote pattern).

    Clones the BARE, not the working clone, so pushes land on the shared
    remote that run_cycle's repo fetches from.
    """
    clone = env.tmp / name
    git(env.tmp, "clone", "-q", str(env.bare), str(clone))
    git(clone, "config", "user.name", "test")
    git(clone, "config", "user.email", "test@x19.local")
    return clone


def write_formatted_file(repo):
    """Plant a clang-format-clean file, committed and pushed to master.

    One-line form: the scratch has no .clang-format, so clang-format -i
    uses the LLVM default, which collapses short functions to one line.
    """
    rel = "drivers/src/audit_clean.c"
    (repo / rel).write_text("int audit_clean(void) { return 0; }\n")
    git(repo, "add", rel)
    git(repo, "commit", "-qm", "plant clean")
    git(repo, "push", "-q", "origin", "master")
    return rel


def seed_state_with_last_pr(sp, head_sha, paused):
    """Write a state file that already tracks an open PR."""
    st = AuditState()
    st.last_pr = {"number": 1, "url": "https://github.com/x/y/pull/1",
                  "head_sha": head_sha, "ci_seen": "none", "paused": paused}
    save_state(st, sp)


class _CycleTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.env = make_scratch(self.tmp)
        self.ghe = stub_env(self.env)
        self.repo = self.env.repo
        self.sp = self.tmp / "state.json"
        # Pin TEST_DIR to a nonexistent path: run_tests stays un-mocked (per
        # brief), but the baseline is deterministically "not built" even if a
        # real firmware build (build-native/tests) exists on this machine.
        p = mock.patch.object(config, "TEST_DIR", self.tmp / "no-build")
        p.start()
        self.addCleanup(p.stop)

    def refs(self):
        """All ref names on the bare remote ("" if none / rc!=0)."""
        return git(self.env.bare, "show-ref", check=False)


class TestDoctor(_CycleTestBase):
    def test_ok(self):
        ok, problems = doctor(config.resolve_tools(), self.repo, env=self.ghe)
        self.assertTrue(ok, problems)

    def test_missing_tool(self):
        tools = config.resolve_tools()
        tools["gh"] = None
        ok, problems = doctor(tools, self.repo, env=self.ghe)
        self.assertFalse(ok)
        self.assertIn("gh not found", problems)


class TestDryAndLock(_CycleTestBase):
    def test_dry_readonly(self):
        before = git_utils.status_porcelain(self.repo)
        r = run_cycle(dry=True, repo=self.repo, state_path=self.sp,
                      env=self.ghe)
        self.assertEqual((r.exit_code, r.result), (0, "dry-ok"))
        self.assertEqual(git_utils.status_porcelain(self.repo), before)

    def test_lock_contention(self):
        (self.repo / ".worktrees").mkdir(parents=True, exist_ok=True)
        fd = os.open(str(self.repo / ".worktrees" / "audit.lock"),
                     os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
            self.assertEqual((r.exit_code, r.result), (0, "locked"))
        finally:
            os.close(fd)


class TestCyclePaths(_CycleTestBase):
    def test_happy_path(self):
        plant_unformatted(self.repo)
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertEqual((r.exit_code, r.result), (0, "ok"))
        self.assertIn("refs/heads/audit/auto", self.refs())
        files = git(self.env.bare, "diff", "--name-only",
                    "master", "audit/auto").split()
        self.assertEqual(files, ["drivers/src/audit_target.c"])
        self.assertIn("pr create", self.env.gh_log.read_text())
        st, _ = load_state(self.sp)
        self.assertEqual(st.last_pr["number"], 1)
        self.assertEqual(st.last_result, "ok")

    def test_push_retry_once(self):
        plant_unformatted(self.repo)
        calls = {"n": 0}
        real_push = git_utils.push_head

        def flaky(branch, cwd):
            calls["n"] += 1
            if calls["n"] == 1:
                return False, "stale info"
            return real_push(branch, cwd)

        with mock.patch.object(git_utils, "push_head", flaky):
            r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertEqual(r.result, "ok")
        self.assertEqual(calls["n"], 2)

    def test_no_diff_quiet(self):
        write_formatted_file(self.repo)
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertEqual(r.result, "no-changes")
        self.assertNotIn("pr create", self.env.gh_log.read_text())
        self.assertNotIn("refs/heads/audit/auto", self.refs())

    def test_mixed_ownership_hands_off(self):
        plant_unformatted(self.repo)
        clone2 = second_clone(self.env)
        git(clone2, "checkout", "-q", "-b", "audit/auto", "origin/master")
        commit_as(clone2, "human work", "human@x19.local")
        git(clone2, "push", "-q", "origin", "audit/auto")
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertEqual((r.exit_code, r.result), (0, "hands-off"))
        st, _ = load_state(self.sp)
        self.assertIn("ownership-conflict", st.notify_keys)

    def test_paused_on_red_ci(self):
        seed_state_with_last_pr(self.sp, head_sha="abc", paused=False)
        (self.env.gh_log.parent / "gh.log.ci_red").touch()
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertEqual(r.result, "paused")
        self.assertNotIn("refs/heads/audit/auto", self.refs())

    def test_resume_when_pr_gone(self):
        seed_state_with_last_pr(self.sp, head_sha="abc", paused=True)
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertNotEqual(r.result, "paused")

    def test_resume_when_ci_green(self):
        seed_state_with_last_pr(self.sp, head_sha="abc", paused=True)
        (self.env.gh_log.parent / "gh.log.ci_green").touch()
        (self.env.gh_log.parent / "gh.log.pr_open").touch()
        r = run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)
        self.assertNotEqual(r.result, "paused")


class TestPrBody(unittest.TestCase):
    def test_build_pr_body(self):
        body = build_pr_body(
            "2026-12-05 12:00:00 UTC",
            ["drivers/src/a.c"],
            [Warning("drivers/src/a.c", "check-x", "msg-y")],
            3, "not built", "20261205T120000Z")
        self.assertIn("20261205T120000Z", body)          # cycle id header
        self.assertIn("**Files changed:** 1", body)       # summary: file count
        self.assertIn("**Known warnings:** 3", body)      # summary: known count
        self.assertIn("**Baseline tests:** not built", body)  # summary: baseline
        self.assertIn("drivers/src/a.c", body)            # changed-files list
        self.assertIn("drivers/src/a.c:check-x:msg-y", body)  # warning line
        self.assertIn("watch", body.lower())              # auto-watch note


if __name__ == "__main__":
    unittest.main()