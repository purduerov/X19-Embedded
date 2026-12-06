"""End-to-end regression harness for the audit job (plan Task 9).

Standalone runnable: ``cd tools && $PY audit_selftest.py -v`` -- exit 0 when
every scenario passes. This is the regression net for the anti-goals A1-A5
and the recovery/notification goals G5-G8; it must be green before the job
ships (Task 11).

Each scenario builds a fresh scratch (bare remote + clone + stub gh) with
``testutil.make_scratch`` and drives the *real* ``run_cycle`` against it --
no network and no real repository are touched. Real clang-tidy/clang-format
run via ``config.TOOL_FALLBACKS`` (Homebrew llvm); only ``gh`` is stubbed.

Scenario contract (docs/superpowers/plans/2026-12-05-audit-job-worktree.md):
  1. test_main_tree_untouched            (A1)    main tree porcelain/HEAD/stash identical
  2. test_commit_scope                   (A2/A5) commit touches only the planted file
  3. test_human_commit_hands_off         (A2)    human commit -> hands-off, no ref move
  4. test_doctor_blocked_no_mutation     (A1/G6) empty PATH -> blocked, no mutation
  5. test_quiet_cycle_no_churn           (G5)    pre-formatted -> no-changes, no PR churn
  6. test_stale_worktree_recovery        (A1/G7) stale worktree pruned, cycle succeeds
  7. test_notification_cooldown_end_to_end (A4/G8) second notify suppressed by cooldown
"""
from __future__ import annotations

import contextlib
import logging
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

# Make the sibling `audit` package importable no matter the cwd.
sys.path.insert(0, str(Path(__file__).resolve().parent))

import audit.config as config
from audit.cycle import run_cycle
from audit.state import load_state
from audit.testutil import git, make_scratch, plant_unformatted, stub_env


# -- small git/scratch helpers ----------------------------------------------

def _porcelain(repo: Path) -> str:
    return git(repo, "status", "--porcelain")


def _head(repo: Path) -> str:
    return git(repo, "rev-parse", "HEAD").strip()


def _stash_list(repo: Path) -> str:
    return git(repo, "stash", "list")


def _worktree_entries(repo: Path) -> list[str]:
    """Names inside <repo>/.worktrees ("" list when the dir is absent)."""
    wt = repo / ".worktrees"
    return sorted(p.name for p in wt.iterdir()) if wt.exists() else []


def _commit_as(cwd: Path, msg: str, email: str) -> str:
    """One commit authored by `email` on top of cwd's HEAD (test_cycle pattern)."""
    seed = Path(cwd) / "drivers" / "src" / "seed.c"
    seed.write_text(seed.read_text() + f"// {msg}\n")
    git(cwd, "-c", "user.name=test", "-c", f"user.email={email}",
        "commit", "-qam", msg)
    return git(cwd, "rev-parse", "HEAD").strip()


def _second_clone(env, name: str = "clone2") -> Path:
    """A fresh clone of the BARE remote, so pushes land where run_cycle fetches."""
    clone = env.tmp / name
    git(env.tmp, "clone", "-q", str(env.bare), str(clone))
    git(clone, "config", "user.name", "test")
    git(clone, "config", "user.email", "test@x19.local")
    return clone


# -- log capture (notify() logs via `logging`, not stdout) -------------------

class _LogCapture(logging.Handler):
    """Collects formatted log messages so notify's cooldown line is assertable.

    The plan suggested contextlib.redirect_stdout, but notify() emits through
    the `logging` module (log.warning), which does not write to sys.stdout.
    Attaching a handler to the root logger captures it regardless of stream.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.msgs: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.msgs.append(record.getMessage())


@contextlib.contextmanager
def _capture_logs():
    """Capture INFO+ records for the duration of the block."""
    cap = _LogCapture()
    root = logging.getLogger()
    old_level = root.level
    root.addHandler(cap)
    root.setLevel(logging.INFO)
    try:
        yield cap
    finally:
        root.removeHandler(cap)
        root.setLevel(old_level)


# -- shared fixture ----------------------------------------------------------

class _SelftestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.env = make_scratch(self.tmp)
        self.ghe = stub_env(self.env)
        self.repo = self.env.repo
        self.bare = self.env.bare
        self.sp = self.tmp / "state.json"
        # Pin TEST_DIR to a nonexistent path so run_tests is deterministically
        # "not built" (no real firmware build), mirroring the unit-test suite.
        p = mock.patch.object(config, "TEST_DIR", self.tmp / "no-build")
        p.start()
        self.addCleanup(p.stop)

    def cycle(self):
        return run_cycle(repo=self.repo, state_path=self.sp, env=self.ghe)

    def plant_and_dirty(self) -> str:
        """Commit an unformatted audit file, then dirty the main tree with an
        uncommitted WIP edit plus untracked junk -- simulating the user's tree.

        Returns the planted (relative) path the cycle is expected to reformat.
        """
        rel = plant_unformatted(self.repo)
        seed = self.repo / "drivers" / "src" / "seed.c"
        seed.write_text(seed.read_text() + "// wip\n")
        (self.repo / ".pi-glla").mkdir()
        (self.repo / ".pi-glla" / "x.json").write_text("{}\n")
        (self.repo / "build").mkdir()
        (self.repo / "build" / "z.o").write_text("junk\n")
        return rel

    def human_owns_branch(self) -> None:
        """Put a human-authored commit on origin/audit/auto via a second clone."""
        clone2 = _second_clone(self.env)
        git(clone2, "checkout", "-q", "-b", "audit/auto", "origin/master")
        _commit_as(clone2, "human work", "human@x19.local")
        git(clone2, "push", "-q", "origin", "audit/auto")


# -- the seven scenarios -----------------------------------------------------

class TestAuditSelftest(_SelftestBase):

    def test_main_tree_untouched(self):
        """A1: a full cycle never disturbs the user's main tree."""
        self.plant_and_dirty()
        before = (_porcelain(self.repo), _head(self.repo), _stash_list(self.repo))
        r = self.cycle()
        self.assertEqual(r.result, "ok")
        after = (_porcelain(self.repo), _head(self.repo), _stash_list(self.repo))
        self.assertEqual(after, before)
        # No leftover audit-* worktree dir (audit.lock is the persistent lock).
        leftover = [e for e in _worktree_entries(self.repo)
                    if e.startswith("audit-") and e != "audit.lock"]
        self.assertEqual(leftover, [])

    def test_commit_scope(self):
        """A2/A5: the job commit touches only the planted audit file."""
        rel = self.plant_and_dirty()
        r = self.cycle()
        self.assertEqual(r.result, "ok")
        files = git(self.bare, "diff", "--name-only", "master", "audit/auto").split()
        self.assertEqual(files, [rel])
        author = git(self.bare, "log", "-1", "--format=%ae", "audit/auto").strip()
        self.assertEqual(author, config.JOB_EMAIL)
        # Untracked junk must never enter the commit.
        self.assertNotIn(".pi-glla/x.json", files)
        self.assertNotIn("build/z.o", files)

    def test_human_commit_hands_off(self):
        """A2: a human commit on the job branch -> hands-off, remote untouched."""
        plant_unformatted(self.repo)
        self.human_owns_branch()
        bare_before = git(self.bare, "rev-parse", "audit/auto").strip()
        r = self.cycle()
        self.assertEqual(r.result, "hands-off")
        bare_after = git(self.bare, "rev-parse", "audit/auto").strip()
        self.assertEqual(bare_after, bare_before)
        st, _ = load_state(self.sp)
        self.assertIn("ownership-conflict", st.notify_keys)

    def test_doctor_blocked_no_mutation(self):
        """A1/G6: no tools on PATH -> doctor blocks before any mutation."""
        plant_unformatted(self.repo)
        before = _porcelain(self.repo)
        empty_bin = self.tmp / "empty-bin"
        empty_bin.mkdir()
        r = run_cycle(repo=self.repo, state_path=self.sp,
                      env={"PATH": str(empty_bin)})
        self.assertEqual((r.exit_code, r.result), (1, "blocked"))
        self.assertEqual(_porcelain(self.repo), before)
        self.assertEqual([e for e in _worktree_entries(self.repo)
                          if e.startswith("audit-")], [])

    def test_quiet_cycle_no_churn(self):
        """G5: an already-clean repo produces no-changes and no PR churn."""
        r = self.cycle()
        self.assertEqual(r.result, "no-changes")
        gh_log = self.env.gh_log.read_text()
        self.assertNotIn("pr create", gh_log)
        self.assertNotIn("pr edit", gh_log)
        st, _ = load_state(self.sp)
        self.assertEqual(st.cycles_run, 1)
        self.assertEqual(st.last_result, "no-changes")

    def test_stale_worktree_recovery(self):
        """A1/G7: a stale audit-* worktree is pruned and the cycle proceeds."""
        (self.repo / ".worktrees").mkdir(parents=True, exist_ok=True)
        git(self.repo, "worktree", "add", "--detach",
            str(self.repo / ".worktrees" / "audit-stale"), "origin/master")
        (self.repo / ".worktrees" / "audit-stale" / "f").mkdir()
        plant_unformatted(self.repo)
        before = _porcelain(self.repo)
        r = self.cycle()
        self.assertEqual(r.result, "ok")
        self.assertFalse((self.repo / ".worktrees" / "audit-stale").exists())
        wl = [ln for ln in git(self.repo, "worktree", "list").splitlines()
              if ln.strip()]
        self.assertEqual(len(wl), 1)  # only the main tree remains
        self.assertEqual(_porcelain(self.repo), before)

    def test_notification_cooldown_end_to_end(self):
        """A4/G8: the second hands-off notify is suppressed by the cooldown."""
        plant_unformatted(self.repo)
        self.human_owns_branch()
        with _capture_logs() as cap1:
            r1 = self.cycle()
        self.assertEqual(r1.result, "hands-off")
        st1, _ = load_state(self.sp)
        ts = st1.notify_keys.get("ownership-conflict")
        self.assertIsNotNone(ts)
        self.assertFalse(any("suppressed (cooldown)" in m for m in cap1.msgs))

        with _capture_logs() as cap2:
            r2 = self.cycle()
        self.assertEqual(r2.result, "hands-off")
        st2, _ = load_state(self.sp)
        # Single timestamp: the suppressed cycle must not re-mark it.
        self.assertEqual(st2.notify_keys.get("ownership-conflict"), ts)
        self.assertTrue(any("suppressed (cooldown)" in m for m in cap2.msgs))


if __name__ == "__main__":
    unittest.main()