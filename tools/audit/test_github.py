import os
import tempfile
import unittest
from pathlib import Path

from audit.github import (
    check_pr_comments,
    gh,
    gh_auth_ok,
    get_pr_number,
    pr_ci_status,
    pr_create,
    pr_edit_body,
    pr_open_for,
)
from audit.testutil import make_scratch, stub_env


def marker(env, name: str) -> Path:
    """Stub marker file beside gh_log (the stub derives $GH_LOG.pr_open etc.)."""
    return Path(str(env.gh_log) + name)


class TestGhHardened(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.scratch = make_scratch(self.tmp)
        self.env = stub_env(self.scratch)

    def test_missing_binary_returns_127(self):
        # os.environ first so the bad PATH wins (Task 4 stub_env ruling)
        rc, out, err = gh(["auth", "status"],
                          env={**os.environ, "PATH": "/nonexistent"})
        self.assertEqual(rc, 127)
        self.assertIn("not found", err)

    def test_gh_auth_ok(self):
        self.assertTrue(gh_auth_ok(env=self.env))

    def test_gh_auth_ok_targets_github_host(self):
        # Ruling (Option A): gh_auth_ok must target the repo's host
        # (github.com) rather than every configured gh host, so a broken or
        # unrelated host (e.g. a stale GitHub Enterprise token) cannot block
        # the X19 audit. The stub logs "$@", so assert the -h flag is passed.
        self.assertTrue(gh_auth_ok(env=self.env))
        self.assertIn("auth status -h github.com",
                      self.scratch.gh_log.read_text())

    def test_gh_auth_ok_derives_host_from_origin(self):
        # Follow-up to the Option A ruling: gh_auth_ok must target the repo's
        # ACTUAL origin host, derived from the remote -- not a hardcoded
        # github.com -- so a GitHub Enterprise repo checks its own host. Still
        # exactly one host, so a broken unrelated token cannot block the audit.
        import subprocess
        ent = self.tmp / "ent"
        ent.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=ent, check=True)
        subprocess.run(
            ["git", "remote", "add", "origin",
             "https://git.example.com/rov/repo.git"],
            cwd=ent, check=True)
        self.assertTrue(gh_auth_ok(env=self.env, cwd=ent))
        self.assertIn("auth status -h git.example.com",
                      self.scratch.gh_log.read_text())

    def test_host_from_url_forms(self):
        from audit.github import _host_from_url
        self.assertEqual(
            _host_from_url("https://git.example.com/rov/repo.git"),
            "git.example.com")
        self.assertEqual(_host_from_url("git@github.com:rov/repo.git"),
                         "github.com")
        self.assertEqual(_host_from_url("ssh://git@github.com/rov/repo.git"),
                         "github.com")
        # Local-path origin (test mirror) and blank input have no host.
        self.assertIsNone(_host_from_url("/tmp/xyz/bare.git"))
        self.assertIsNone(_host_from_url("   "))

    def test_pr_open_for(self):
        self.assertIsNone(pr_open_for("audit/auto", env=self.env))
        marker(self.scratch, ".pr_open").touch()
        pr = pr_open_for("audit/auto", env=self.env)
        self.assertEqual(pr["number"], 1)

    def test_pr_create_returns_url(self):
        url = pr_create("audit/auto", "t", "b", env=self.env)
        self.assertEqual(url, "https://github.com/x/y/pull/1")
        self.assertIn("pr create", self.scratch.gh_log.read_text())

    def test_pr_edit_body(self):
        self.assertTrue(pr_edit_body(1, "body", env=self.env))
        self.assertIn("pr edit 1 --body body", self.scratch.gh_log.read_text())

    def test_ci_status_mapping(self):
        self.assertEqual(pr_ci_status("abc", env=self.env), "none")
        marker(self.scratch, ".ci_red").touch()
        self.assertEqual(pr_ci_status("abc", env=self.env), "red")
        os.remove(marker(self.scratch, ".ci_red"))
        marker(self.scratch, ".ci_green").touch()
        self.assertEqual(pr_ci_status("abc", env=self.env), "green")

    def test_ci_status_ignores_preexisting_master_failure(self):
        # A workflow failing on BOTH the PR and master is pre-existing, not a
        # regression. Master has carried a red Cross-Compile check since before
        # the audit work; if the CI gate paused on inherited red the cycle could
        # never advance, so a baseline-aware verdict must not count it.
        marker(self.scratch, ".ci_red").touch()
        marker(self.scratch, ".ci_base_red").touch()
        self.assertEqual(
            pr_ci_status("abc", env=self.env, baseline_branch="master"),
            "green")

    def test_ci_status_flags_new_failure_against_master(self):
        # A workflow failing on the PR but NOT on master is a real regression
        # from the audit's own changes: that must still pause the cycle.
        marker(self.scratch, ".ci_red").touch()
        self.assertEqual(
            pr_ci_status("abc", env=self.env, baseline_branch="master"),
            "red")

    def test_ci_status_flags_failure_after_master_recovers(self):
        marker(self.scratch, ".ci_red").touch()
        marker(self.scratch, ".ci_base_recovered").touch()
        self.assertEqual(
            pr_ci_status("abc", env=self.env, baseline_branch="master"),
            "red")


class TestKept(unittest.TestCase):
    def test_get_pr_number(self):
        self.assertEqual(get_pr_number("https://github.com/o/r/pull/314"), "314")
        self.assertIsNone(get_pr_number("garbage"))