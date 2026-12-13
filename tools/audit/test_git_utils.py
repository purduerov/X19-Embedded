import tempfile
import unittest
from pathlib import Path

from audit.config import JOB_EMAIL, JOB_NAME
from audit.git_utils import (
    branch_ownership,
    commit_as_job,
    delete_remote_branch,
    fetch_branch,
    git_fetch_master,
    head_sha,
    push_head,
    remove_stale_worktrees,
    stage_paths,
    staged_names,
    status_porcelain,
    worktree_add,
    worktree_remove,
)
from audit.testutil import ScratchEnv, git, make_scratch


def commit_as(cwd: Path, msg: str, email: str) -> str:
    """Append a change to seed.c and commit as <email>; returns the sha."""
    seed = Path(cwd) / "drivers" / "src" / "seed.c"
    seed.write_text(seed.read_text() + f"// {msg}\n")
    git(cwd, "-c", "user.name=test", "-c", f"user.email={email}",
        "commit", "-qam", msg)
    return git(cwd, "rev-parse", "HEAD").strip()


def push_commits_as(clone: Path, email: str, n: int) -> None:
    """n commits as <email> on origin/audit/auto (from clone's HEAD)."""
    for i in range(n):
        commit_as(clone, f"c{i}", email)
    git(clone, "push", "-q", "origin", "HEAD:refs/heads/audit/auto")


def clone_of_remote(env: ScratchEnv, name: str) -> Path:
    """A fresh clone of the scratch bare remote, with local user config."""
    clone = env.tmp / name
    git(env.tmp, "clone", "-q", str(env.bare), str(clone))
    git(clone, "config", "user.name", "test")
    git(clone, "config", "user.email", "test@x19.local")
    return clone


class _ScratchMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.env = make_scratch(self.tmp)
        self.repo = self.env.repo


class TestWorktrees(_ScratchMixin, unittest.TestCase):
    def test_add_detach_remove(self):
        wt = self.tmp / "wt"
        worktree_add("origin/master", wt, self.repo)
        self.assertEqual(head_sha(wt),
                         git(self.repo, "rev-parse", "origin/master").strip())
        self.assertEqual(git(wt, "symbolic-ref", "-q", "HEAD", check=False), "")
        worktree_remove(wt, self.repo)
        self.assertFalse(wt.exists())
        self.assertNotIn(str(wt), git(self.repo, "worktree", "list"))

    def test_remove_stale_worktrees(self):
        root = self.repo / ".worktrees"
        (root / "audit-old").mkdir(parents=True)
        (root / "audit-old" / "f").write_text("x")
        (root / "keep-me").mkdir()
        removed = remove_stale_worktrees(root, self.repo)
        self.assertEqual(removed, [root / "audit-old"])
        self.assertFalse((root / "audit-old").exists())
        self.assertTrue((root / "keep-me").exists())  # only audit-* touched

    def test_status_porcelain(self):
        self.assertEqual(status_porcelain(self.repo), "")  # clean scratch
        (self.repo / "drivers" / "src" / "seed.c").write_text(
            "int seed(void){return 5;}\n")
        self.assertIn("drivers/src/seed.c", status_porcelain(self.repo))


class TestOwnership(_ScratchMixin, unittest.TestCase):
    def test_absent(self):
        self.assertEqual(
            branch_ownership("audit/auto", self.repo, JOB_EMAIL, [])[0],
            "absent")

    def test_all_job(self):
        clone = clone_of_remote(self.env, "clone")
        push_commits_as(clone, JOB_EMAIL, 2)
        self.assertTrue(fetch_branch("audit/auto", self.repo))
        kind, pairs = branch_ownership("audit/auto", self.repo, JOB_EMAIL, [])
        self.assertEqual(kind, "all-job")
        self.assertEqual(len(pairs), 2)

    def test_mixed_and_known_sha(self):
        clone = clone_of_remote(self.env, "clone")
        push_commits_as(clone, "human@x19.local", 1)
        fetch_branch("audit/auto", self.repo)
        kind, pairs = branch_ownership("audit/auto", self.repo, JOB_EMAIL, [])
        self.assertEqual(kind, "mixed")
        sha = pairs[0][0]
        kind2, _ = branch_ownership("audit/auto", self.repo, JOB_EMAIL, [sha])
        self.assertEqual(kind2, "all-job")  # known sha overrides


class TestFetch(_ScratchMixin, unittest.TestCase):
    def test_fetch_master_and_branch(self):
        self.assertTrue(git_fetch_master(self.repo))
        clone = clone_of_remote(self.env, "clone")
        push_commits_as(clone, JOB_EMAIL, 1)
        self.assertTrue(fetch_branch("audit/auto", self.repo))
        # missing ref: False, never raises
        self.assertFalse(fetch_branch("no-such-branch", self.repo))


class TestStageCommitPush(_ScratchMixin, unittest.TestCase):
    def _stage_seed(self, cwd: Path, ret: str = "1") -> None:
        (cwd / "drivers" / "src" / "seed.c").write_text(
            f"int seed(void){{return {ret};}}\n")
        stage_paths(["drivers/src/seed.c"], cwd)

    def test_stage_paths_only(self):
        (self.repo / "drivers" / "src" / "a.c").write_text("int a;\n")
        (self.repo / "drivers" / "src" / "b.c").write_text("int b;\n")
        self._stage_seed(self.repo)
        self.assertEqual(staged_names(self.repo), ["drivers/src/seed.c"])

    def test_commit_as_job_author(self):
        self._stage_seed(self.repo)
        sha = commit_as_job("m", self.repo, JOB_NAME, JOB_EMAIL)
        self.assertEqual(
            git(self.repo, "log", "-1", "--format=%ae", sha).strip(), JOB_EMAIL)

    def test_push_head_fast_forward(self):
        wt = self.tmp / "wt"
        worktree_add("origin/master", wt, self.repo)
        self._stage_seed(wt, ret="2")
        commit_as_job("m", wt, JOB_NAME, JOB_EMAIL)
        ok, _ = push_head("audit/auto", wt)
        self.assertTrue(ok)
        # a push does not update the pushing repo's remote-tracking refs
        fetch_branch("audit/auto", self.repo)
        self.assertEqual(
            git(self.repo, "rev-parse", "origin/audit/auto").strip(),
            head_sha(wt))

    def test_push_head_rejected_remote_moved(self):
        wt_stale = self.tmp / "wt_stale"
        worktree_add("origin/master", wt_stale, self.repo)
        self._stage_seed(wt_stale, ret="9")
        commit_as_job("m", wt_stale, JOB_NAME, JOB_EMAIL)
        # advance origin/audit/auto from a second clone, then push stale base
        clone2 = clone_of_remote(self.env, "clone2")
        git(clone2, "checkout", "-q", "-b", "audit/auto", "origin/master")
        commit_as(clone2, "remote-move", "other@x19.local")
        git(clone2, "push", "-q", "origin", "audit/auto")
        ok, err = push_head("audit/auto", wt_stale)
        self.assertFalse(ok)
        self.assertNotEqual(err, "")
        fetch_branch("audit/auto", self.repo)
        self.assertEqual(
            git(self.repo, "rev-parse", "origin/audit/auto").strip(),
            git(clone2, "rev-parse", "audit/auto").strip())  # remote untouched

    def test_delete_remote_branch(self):
        wt = self.tmp / "wt"
        worktree_add("origin/master", wt, self.repo)
        self._stage_seed(wt, ret="3")
        commit_as_job("m", wt, JOB_NAME, JOB_EMAIL)
        ok, _ = push_head("audit/auto", wt)
        self.assertTrue(ok)
        fetch_branch("audit/auto", self.repo)
        self.assertIn("audit/auto", git(self.repo, "branch", "-r"))
        ok, _ = delete_remote_branch("audit/auto", self.repo)
        self.assertTrue(ok)
        git(self.repo, "fetch", "--prune", "-q", "origin")
        self.assertNotIn("audit/auto", git(self.repo, "branch", "-r"))