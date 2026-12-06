# Self-Sustaining Isolated Audit Job — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Rebuild the hourly audit job so it improves code quality in an isolated git worktree, never touches the user's tree/branches/stashes, verifies its own output via CI, remembers findings, and recovers from its own failure modes.

**Architecture:** Every cycle runs analysis read-only on the main tree, applies clang-format fixes inside a throwaway `git worktree` under `.worktrees/`, pushes to a job-owned `audit/auto` branch via fast-forward-only pushes (after proving it owns every commit on that branch), opens/updates one PR, watches CI on its own head each cycle, and persists fingerprinted findings + notification dedupe in `~/.pi/agent/audit-state.json`.

**Tech Stack:** Python 3.15 (stdlib only — no pytest, no new deps), stdlib `unittest`, `subprocess`, `fcntl.flock`, `shutil.which`, `osascript`; git worktrees; `gh` CLI; clang-tidy/clang-format (LLVM 21).

**Spec:** `docs/superpowers/specs/2026-12-05-audit-job-worktree-design.md`

## Global Constraints

- Job branch is **`audit/auto`**. `audit/fix` is a human/legacy branch: **never** pushed to, deleted, or rewritten (spec: Constraints).
- Job identity: commits authored `audit-loop <audit-loop@x19.local>` via per-invocation `git -c user.name=… -c user.email=…` (no global config changes).
- State lives at `~/.pi/agent/audit-state.json`; atomic writes (temp file + `os.replace`); corrupt file → rename to `.corrupt-<ts>` + fresh state.
- Worktree root: `<repo>/.worktrees/` (gitignored). Worktrees always `--detach`; push via `HEAD:refs/heads/audit/auto`, **never force**.
- **Never**: `git add -A`, `stash`, `checkout`/`reset --hard`/`delete-branch` in the main tree, force-push (anti-goals A1/A2/A5).
- Interpreter: `/opt/homebrew/opt/python@3.15/bin/python3.15` (call it `$PY` below). Tests run from `tools/` with stdlib `unittest` only.
- Exit codes: `0` = ok / no-changes / hands-off / paused / locked / dry-ok; `1` = blocked / push-conflict.
- Notifications: `osascript` (best-effort) + log; 24h cooldown per key (`NOTIFY_COOLDOWN_S = 86400`).
- Unchanged from current code: `CHECKS = "bugprone-*,cert-*,clang-analyzer-*,readability-*"`, `AUDIT_DIRS`, `EXCLUDE_PATTERNS`, `INCLUDE_FLAGS`, `TEST_DIR`, and the entry-point flags `--once|--dry|--interval|--verbose` (spec: Constraints).
- clang-tidy stays **report-only**; fixes are **clang-format only** (NG2). The job never merges its own PR (NG1).
- Known transitional breakage (accepted, documented): after Task 4 deletes the old `git_utils` functions, `audit/cycle.py` imports stale names and `run_audit.py` cannot run until Task 8 rewrites it. The launchd job is unloaded until Task 11, and no test imports `audit.cycle` before Task 8. Do not run `run_audit.py` between Tasks 4 and 8.
- Implementation happens in a git worktree created via **superpowers:using-git-worktrees** at execution time, branch `feat/audit-job-rebuild`, worktree dir `.worktrees/jobrebuild` — **do not** name it `audit-*` (the job's own stale-worktree prune deletes `.worktrees/audit-*`).

## Review Focus

The five input/failure classes most likely to bite, each pinned to a test in its owning task:

1. **Remote `audit/auto` moves between fetch and push** → push is rejected, cycle re-resolves ownership and retries once, never force-pushes; remote stays untouched. → Task 4 (`test_push_head_rejected_remote_moved`) + Task 8 (`test_push_retry_once`).
2. **State file corrupt or missing at cycle start** → fresh state, `.corrupt-<ts>` backup when corrupt, cycle proceeds normally. → Task 2 (`test_load_corrupt_backs_up`, `test_load_missing_fresh`).
3. **A crashed cycle left stale `.worktrees/audit-*` dirs/metadata** → next cycle prunes them and proceeds. → Task 4 (`test_remove_stale_worktrees`) + Task 9 (`test_stale_worktree_recovery`).
4. **osascript missing or fails (headless)** → notification failure is logged, never fatal, cooldown still marked so the log isn't spammed hourly. → Task 3 (`test_runner_failure_not_fatal`).
5. **PR merged or closed while the job was paused on red CI** → pause clears (PR gone, or CI green) and the job resumes with a fresh branch next cycle instead of staying paused forever. → Task 8 (`test_resume_when_pr_gone`, `test_resume_when_ci_green`).

## File Structure

**Create:**

| File | Responsibility |
|---|---|
| `tools/audit/state.py` | State persistence (atomic), warning fingerprints, notify dedupe, job-commit memory |
| `tools/audit/notify.py` | osascript + log notification with per-key cooldown |
| `tools/audit/testutil.py` | Test-only fixtures: scratch repo (bare origin + clone), stub `gh` script, env builder |
| `tools/audit/test_config.py` | Unit tests: tool resolution, constants |
| `tools/audit/test_state.py` | Unit tests: state roundtrip/corruption, fingerprints, cooldown |
| `tools/audit/test_notify.py` | Unit tests: send/suppress/escape/failure-tolerance |
| `tools/audit/test_git_utils.py` | Unit tests: worktrees, ownership, staging, job commit, push |
| `tools/audit/test_analysis.py` | Unit tests: clang-tidy parsing, format scoping, collector repo param |
| `tools/audit/test_tests_runner.py` | Unit tests: baseline runner statuses |
| `tools/audit/test_github.py` | Unit tests: hardened `gh()`, PR helpers, CI mapping (stub `gh`) |
| `tools/audit/test_cycle.py` | Integration tests: doctor, lock, dry, happy path, branches (scratch + stub `gh`) |
| `tools/audit_selftest.py` | Shipped end-to-end regression harness for anti-goals A1–A5 + recovery |

**Modify:**

| File | Change |
|---|---|
| `tools/audit/config.py` | New constants; `resolve_tool`/`resolve_tools`; drop hardcoded `CLANG_TIDY`/`CLANG_FORMAT` |
| `tools/audit/git_utils.py` | Rewrite: worktree/ownership/staging/commit/push primitives; delete stash/reset/checkout/force-push/delete-branch-in-main |
| `tools/audit/static_analysis.py` | Structured `Warning` dataclass + line parser; `root` param; format returns actually-changed files |
| `tools/audit/collector.py` | `repo` param on `collect_files`/`collect_all` (default `config.REPO_DIR`) |
| `tools/audit/tests.py` | `(None, "not built")` when dir/bins missing; macOS-correct executable check |
| `tools/audit/github.py` | `gh()` returns `(rc, stdout, stderr)`, never raises; `pr_open_for`/`pr_create`/`pr_edit_body`/`pr_ci_status`/`gh_auth_ok`; keep `get_pr_number`/`check_pr_comments` |
| `tools/audit/cycle.py` | Rewrite orchestration per spec cycle flow; `CycleResult`; `doctor()` |
| `tools/run_audit.py` | `--doctor`, `--status`; `--once` exits with `CycleResult.exit_code` |

Test command (used by every task): `cd tools && $PY -m unittest discover -s audit -t . -p 'test_*.py' -v`

---

### Task 1: config — constants + runtime tool resolution

**Files:**
- Modify: `tools/audit/config.py`
- Test: `tools/audit/test_config.py`

**Interfaces:**
- Produces (later tasks rely on these exact names):
  - `WORKTREE_ROOT: Path` = `REPO_DIR / ".worktrees"`; `LOCK_PATH: Path` = `WORKTREE_ROOT / "audit.lock"`
  - `STATE_PATH: Path` = `Path.home() / ".pi" / "agent" / "audit-state.json"`
  - `JOB_BRANCH: str` = `"audit/auto"`; `HANDS_OFF_BRANCH: str` = `"audit/fix"`
  - `JOB_NAME: str` = `"audit-loop"`; `JOB_EMAIL: str` = `"audit-loop@x19.local"`
  - `NOTIFY_COOLDOWN_S: int` = `86400`
  - `TOOL_FALLBACKS: dict[str, str]` = `{"clang-tidy": "/opt/homebrew/opt/llvm/bin/clang-tidy", "clang-format": "/opt/homebrew/opt/llvm/bin/clang-format", "gh": "/opt/homebrew/bin/gh", "git": "/usr/bin/git"}`
  - `resolve_tool(name: str) -> str | None` — `shutil.which(name)`; else `TOOL_FALLBACKS[name]` if it exists and is executable; else `None`. Unknown name → `None`.
  - `resolve_tools() -> dict[str, str | None]` — `{"git", "clang-tidy", "clang-format", "gh"}` resolved.
- Keep unchanged: `REPO_DIR`, `CHECKS`, `AUDIT_DIRS`, `EXCLUDE_PATTERNS`, `INCLUDE_FLAGS`, `TEST_DIR`. Delete `CLANG_TIDY`/`CLANG_FORMAT` (callers updated in Tasks 5/8).

- [ ] **Step 1: Write the failing test** — `tools/audit/test_config.py`:

```python
import unittest
from pathlib import Path
import audit.config as config


class TestResolve(unittest.TestCase):
    def test_resolve_tool_llvm_fallback(self):
        self.assertEqual(config.resolve_tool("clang-tidy"),
                         "/opt/homebrew/opt/llvm/bin/clang-tidy")

    def test_resolve_tool_missing_returns_none(self):
        self.assertIsNone(config.resolve_tool("definitely-not-a-tool-xyz"))

    def test_resolve_tools_keys(self):
        self.assertEqual(set(config.resolve_tools()),
                         {"git", "clang-tidy", "clang-format", "gh"})


class TestConstants(unittest.TestCase):
    def test_values(self):
        self.assertEqual(config.JOB_BRANCH, "audit/auto")
        self.assertEqual(config.HANDS_OFF_BRANCH, "audit/fix")
        self.assertEqual(config.JOB_EMAIL, "audit-loop@x19.local")
        self.assertEqual(config.NOTIFY_COOLDOWN_S, 86400)
        self.assertEqual(config.STATE_PATH,
                         Path.home() / ".pi" / "agent" / "audit-state.json")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_config -v`
Expected: FAIL/ERROR — `AttributeError: module 'audit.config' has no attribute 'resolve_tool'`

- [ ] **Step 3: Implement** — in `tools/audit/config.py`: add the constants above; implement `resolve_tool` (import `shutil`; `Path(f).exists() and os.access(f, os.X_OK)` for fallback) and `resolve_tools`; delete `CLANG_TIDY`/`CLANG_FORMAT`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_config -v`
Expected: PASS (5 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/config.py tools/audit/test_config.py
git commit -m "feat(audit): runtime tool resolution and job constants"
```

---

### Task 2: state — persistence, fingerprints, dedupe

**Files:**
- Create: `tools/audit/state.py`
- Test: `tools/audit/test_state.py`

**Interfaces:**
- Consumes: nothing (stdlib only).
- Produces:
  - `@dataclass AuditState` — fields: `version: int = 1`, `last_run: str | None = None`, `last_result: str | None = None`, `cycles_run: int = 0`, `known_warnings: dict[str, dict] = field(default_factory=dict)` (fingerprint → `{"count": int, "first_seen": iso, "last_seen": iso, "file": str, "check": str}`), `last_pr: dict | None = None` (`{"number": int, "url": str, "head_sha": str, "ci_seen": str, "paused": bool}`), `job_commits: list[str] = field(default_factory=list)` (max 50, newest first), `notify_keys: dict[str, str] = field(default_factory=dict)` (key → iso).
  - `load_state(path: Path) -> tuple[AuditState, bool]` — `(state, was_corrupt)`. Missing file → `(_, False)` fresh. Corrupt/invalid JSON → rename to `path.with_suffix(f".corrupt-{ts}.json")`, return fresh + `True`.
  - `save_state(state: AuditState, path: Path) -> None` — atomic: write `path.with_suffix(".tmp")` then `os.replace`. Creates parent dirs.
  - `warning_fingerprint(relpath: str, check: str, message: str) -> str` — `sha1(f"{relpath}|{check}|{normalize(message)}")` hex; `normalize` = lowercase + collapse whitespace (`re.sub(r"\s+", " ", m.lower()).strip()`). Line/col never enter (parsed out separately).
  - `should_notify(state: AuditState, key: str, now: datetime) -> bool` — key absent → `True`; else `(now - last).total_seconds() >= config.NOTIFY_COOLDOWN_S` → `True`.
  - `mark_notified(state: AuditState, key: str, now: datetime) -> None`
  - `record_warning(state: AuditState, fp: str, file: str, check: str, now: datetime) -> int` — increments count, sets `last_seen`; `first_seen` only when new; returns new count (1 ⇒ first time seen).
  - `record_job_commit(state: AuditState, sha: str) -> None` — insert at front, dedupe, cap 50.
  - `to_dict(state) -> dict` / `from_dict(dict) -> AuditState` (tolerant: unknown keys ignored, missing keys defaulted).

- [ ] **Step 1: Write the failing test** — `tools/audit/test_state.py` (assertions; `datetime` via fixed instants):

```python
class TestStatePersistence(unittest.TestCase):
    def test_roundtrip(self):
        s = AuditState(); s.cycles_run = 3; record_warning(s, "fp", "a.c", "check-x", NOW)
        save_state(s, p); s2, corrupt = load_state(p)
        self.assertFalse(corrupt); self.assertEqual(s2.cycles_run, 3)
        self.assertEqual(s2.known_warnings["fp"]["count"], 1)

    def test_load_missing_fresh(self):
        s, corrupt = load_state(tmp / "nope.json")
        self.assertFalse(corrupt); self.assertEqual((s.version, s.cycles_run), (1, 0))

    def test_load_corrupt_backs_up(self):
        p.write_text("{not json"); s, corrupt = load_state(p)
        self.assertTrue(corrupt); self.assertEqual(s.cycles_run, 0)
        self.assertTrue(list(tmp.glob("*.corrupt-*.json")))

class TestFingerprints(unittest.TestCase):
    def test_line_insensitive_normalization(self):
        self.assertEqual(warning_fingerprint("a.c", "c1", "Foo   BAR"),
                         warning_fingerprint("a.c", "c1", "foo bar"))
    def test_differs_by_file_and_check(self):
        self.assertNotEqual(warning_fingerprint("a.c", "c", "m"),
                            warning_fingerprint("b.c", "c", "m"))
        self.assertNotEqual(warning_fingerprint("a.c", "c", "m"),
                            warning_fingerprint("a.c", "d", "m"))

class TestDedupe(unittest.TestCase):
    def test_cooldown(self):
        s = AuditState()
        self.assertTrue(should_notify(s, "k", NOW))
        mark_notified(s, "k", NOW)
        self.assertFalse(should_notify(s, "k", NOW + timedelta(hours=1)))
        self.assertTrue(should_notify(s, "k", NOW + timedelta(hours=25)))

class TestMemory(unittest.TestCase):
    def test_record_warning_counts(self):
        s = AuditState()
        self.assertEqual(record_warning(s, "fp", "a.c", "c", NOW), 1)
        first = s.known_warnings["fp"]["first_seen"]
        self.assertEqual(record_warning(s, "fp", "a.c", "c", NOW + timedelta(hours=1)), 2)
        self.assertEqual(s.known_warnings["fp"]["first_seen"], first)
    def test_job_commit_cap(self):
        s = AuditState()
        for i in range(60): record_job_commit(s, f"sha{i}")
        self.assertLessEqual(len(s.job_commits), 50)
        self.assertEqual(s.job_commits[0], "sha59")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_state -v`
Expected: ERROR — `No module named 'audit.state'` (or ImportError on names)

- [ ] **Step 3: Implement** `tools/audit/state.py` per the signatures above. `from_dict` ignores unknown keys; `to_dict` emits exactly the dataclass fields. Timestamps stored as `datetime.isoformat()`; parse with `datetime.fromisoformat`.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_state -v`
Expected: PASS (8 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/state.py tools/audit/test_state.py
git commit -m "feat(audit): atomic state persistence, warning fingerprints, notify dedupe"
```

---

### Task 3: notify — osascript + log with cooldown

**Files:**
- Create: `tools/audit/notify.py`
- Test: `tools/audit/test_notify.py`

**Interfaces:**
- Consumes: `state.should_notify`, `state.mark_notified`, `config.NOTIFY_COOLDOWN_S`.
- Produces: `notify(key: str, title: str, body: str, state: AuditState, now: datetime, runner=subprocess.run) -> bool`
  - Returns `True` if an attempt was made, `False` if suppressed by cooldown (never raises).
  - Cooldown gate: `should_notify` false → log `"[notify] suppressed (cooldown): <key>"`, return `False`.
  - Attempt: build `["osascript", "-e", f'display notification "{esc(body)}" with title "{esc(title)}"']` where `esc(s)` escapes `\` → `\\` and `"` → `\"`; run via `runner(cmd, capture_output=True, text=True, check=False)`; always log `"[notify] <key>: <body>"`; always `mark_notified`.
  - Any exception from `runner` (e.g. `FileNotFoundError` when osascript is absent) or non-zero returncode → log `"[notify] channel failed for <key>: <reason>"`; still return `True` (attempted; cooldown marked so we don't retry-spam).

- [ ] **Step 1: Write the failing test** — `tools/audit/test_notify.py`:

```python
class TestNotify(unittest.TestCase):
    def test_sends_and_marks(self):
        calls = []
        def fake_runner(cmd, **kw): calls.append(cmd); return FakeCP(0, "", "")
        ok = notify("pr-ready", "X19 Audit", "PR ready", state, NOW, runner=fake_runner)
        self.assertTrue(ok); self.assertEqual(len(calls), 1)
        self.assertIn("display notification", calls[0][-1])
        self.assertIn("pr-ready", state.notify_keys)

    def test_cooldown_suppresses(self):
        calls = []
        notify("k", "t", "b", state, NOW, runner=recorder(calls))
        ok = notify("k", "t", "b", state, NOW, runner=recorder(calls))
        self.assertFalse(ok); self.assertEqual(len(calls), 1)

    def test_escaping(self):
        notify("k", "t", 'say "hi" \\ bye', state, NOW, runner=recorder(calls))
        arg = calls[0][-1]
        self.assertIn('\\"hi\\"', arg); self.assertIn("\\\\", arg)

    def test_runner_failure_not_fatal(self):
        def boom(cmd, **kw): raise FileNotFoundError("osascript")
        ok = notify("k", "t", "b", state, NOW, runner=boom)  # must not raise
        self.assertTrue(ok); self.assertIn("k", state.notify_keys)
```

(`FakeCP` = tiny namespace with `returncode/stdout/stderr`; `recorder` appends and returns `FakeCP(0,...)`.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_notify -v`
Expected: ERROR — `No module named 'audit.notify'`

- [ ] **Step 3: Implement** `tools/audit/notify.py` per the interface above.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_notify -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/notify.py tools/audit/test_notify.py
git commit -m "feat(audit): deduped osascript notifications"
```

---
### Task 4: git_utils — rewrite as isolated-worktree primitives

**Files:**
- Rewrite: `tools/audit/git_utils.py`
- Create: `tools/audit/testutil.py` (test-only fixtures)
- Test: `tools/audit/test_git_utils.py`

**Interfaces:**
- Consumes: nothing beyond stdlib + git.
- Keeps (same behavior, but `cwd` is now a **required** `Path` — the old implicit `tools/` default is gone): `run_git(cmd: list[str], cwd: Path, check: bool = False) -> CompletedProcess`, `git_stdout(cmd: list[str], cwd: Path) -> str`.
- **Deletes:** `git_checkout`, `git_commit` (the `add -A` one), `git_push` (force variant), `git_reset_hard`, `git_stash_save`, `git_stash_pop`, `git_delete_branch`, `git_branch_list`, `git_diff_stat`, `git_show_file`. (Removal is the point: A1/A2.)
- Produces:
  - `git_fetch_master(cwd: Path) -> bool` — `git fetch origin master`; True on rc 0.
  - `fetch_branch(branch: str, cwd: Path) -> bool` — `git fetch origin <branch>`; False if the ref doesn't exist or fetch fails (never raises).
  - `worktree_add(base_ref: str, path: Path, cwd: Path) -> None` — `git worktree add --detach <path> <base_ref>` (check=True).
  - `worktree_remove(path: Path, cwd: Path) -> None` — `git worktree remove --force <path>`.
  - `worktree_prune(cwd: Path) -> None` — `git worktree prune`.
  - `remove_stale_worktrees(root: Path, cwd: Path) -> list[Path]` — delete directories matching `root/audit-*` (shutil.rmtree), then `worktree_prune`; returns removed dirs.
  - `branch_ownership(branch: str, cwd: Path, identity_email: str, known_shas: list[str]) -> tuple[str, list[tuple[str, str]]]` — `("absent", [])` if `git rev-parse --verify origin/<branch>` fails; else parse `git log --format=%H%x00%ae origin/<branch> ^origin/master` into `(sha, email)` pairs; `("all-job", pairs)` if every pair has `email == identity_email` or `sha in known_shas`; else `("mixed", pairs)`.
  - `stage_paths(paths: list[str], cwd: Path) -> None` — `git add -- <paths>` (check=True).
  - `staged_names(cwd: Path) -> list[str]` — `git diff --cached --name-only`.
  - `commit_as_job(message: str, cwd: Path, name: str, email: str) -> str` — `git -c user.name=<name> -c user.email=<email> commit -m <message>`; returns HEAD sha (`git rev-parse HEAD`).
  - `push_head(branch: str, cwd: Path) -> tuple[bool, str]` — `git push origin HEAD:refs/heads/<branch>`; `(rc == 0, stdout+stderr)`. Never force.
  - `delete_remote_branch(branch: str, cwd: Path) -> tuple[bool, str]` — `git push origin :<branch>`; `(rc == 0, output)`.
  - `status_porcelain(cwd: Path) -> str`, `head_sha(cwd: Path) -> str`.
- `tools/audit/testutil.py` (test-only) produces:
  - `@dataclass ScratchEnv` — `tmp: Path`, `bare: Path`, `repo: Path`, `stub_bin: Path`, `gh_log: Path`.
  - `make_scratch(tmp: Path) -> ScratchEnv` — `bare = tmp/"bare.git"` (`git init --bare`); `repo = tmp/"repo"` (clone; initial commit on `master` containing `drivers/src/seed.c` = `int seed(void){return 0;}`; push `master`); `stub_bin = tmp/"stub"` containing the stub `gh` script below (chmod 0o755); `gh_log = tmp/"gh.log"` (created empty).
  - `git(repo: Path, *args: str) -> str` — run git in repo, return stdout (check=True).
  - `stub_env(env: ScratchEnv) -> dict` — `{"PATH": f"{env.stub_bin}:{os.environ['PATH']}", "GH_LOG": str(env.gh_log), **os.environ}`.
  - `plant_unformatted(repo: Path) -> str` — write `drivers/src/audit_target.c` with bad formatting (`int  add(int a,int b){return a+b;}`), commit it as author `human <human@x19.local>`, push master; returns the relpath.
  - Stub `gh` script (exact content — scenario markers are files next to the log):

```sh
#!/bin/sh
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
    if [ -f "$GH_LOG.ci_red" ]; then echo '[{"status":"completed","conclusion":"FAILURE"}]'
    elif [ -f "$GH_LOG.ci_green" ]; then echo '[{"status":"completed","conclusion":"SUCCESS"}]'
    else echo '[]'; fi ;;
  *) exit 0 ;;
esac
```

- [ ] **Step 1: Write the failing tests** — `tools/audit/test_git_utils.py` (scratch fixture in `setUp` via `tempfile.TemporaryDirectory` + `make_scratch`; assertions):

```python
class TestWorktrees(unittest.TestCase):
    def test_add_detach_remove(self):
        worktree_add("origin/master", wt, repo)          # wt = tmp/"wt"
        self.assertEqual(head_sha(wt), git(repo, "rev-parse", "origin/master").strip())
        self.assertEqual(git(wt, "symbolic-ref", "-q", "HEAD"), "")  # detached
        worktree_remove(wt, repo)
        self.assertFalse(wt.exists())
        self.assertNotIn(str(wt), git(repo, "worktree", "list"))

    def test_remove_stale_worktrees(self):
        (root / "audit-old").mkdir(parents=True); (root / "audit-old" / "f").write_text("x")
        (root / "keep-me").mkdir()
        removed = remove_stale_worktrees(root, repo)
        self.assertEqual(removed, [root / "audit-old"])
        self.assertFalse((root / "audit-old").exists())
        self.assertTrue((root / "keep-me").exists())      # only audit-* touched

class TestOwnership(unittest.TestCase):
    def test_absent(self):
        self.assertEqual(branch_ownership("audit/auto", repo, JOB_EMAIL, [])[0], "absent")
    def test_all_job(self):
        push_two_commits_as(tmp_clone, JOB_EMAIL)          # helper commits to origin/audit/auto
        kind, pairs = branch_ownership("audit/auto", repo, JOB_EMAIL, [])
        self.assertEqual(kind, "all-job"); self.assertEqual(len(pairs), 2)
    def test_mixed_and_known_sha(self):
        push_one_commit_as(tmp_clone, "human@x19.local")
        kind, pairs = branch_ownership("audit/auto", repo, JOB_EMAIL, [])
        self.assertEqual(kind, "mixed")
        sha = pairs[0][0]
        kind2, _ = branch_ownership("audit/auto", repo, JOB_EMAIL, [sha])
        self.assertEqual(kind2, "all-job")                 # known sha overrides

class TestStageCommitPush(unittest.TestCase):
    def test_stage_paths_only(self):
        modify_three_files(repo)
        stage_paths(["drivers/src/seed.c"], repo)
        self.assertEqual(staged_names(repo), ["drivers/src/seed.c"])
    def test_commit_as_job_author(self):
        sha = commit_as_job("m", repo, JOB_NAME, JOB_EMAIL)
        self.assertEqual(git(repo, "log", "-1", "--format=%ae", sha).strip(), JOB_EMAIL)
    def test_push_head_fast_forward(self):
        worktree_add("origin/master", wt, repo); commit_as_job("m", wt, JOB_NAME, JOB_EMAIL)
        ok, _ = push_head("audit/auto", wt)
        self.assertTrue(ok)
        self.assertEqual(git(repo, "rev-parse", "origin/audit/auto").strip(),
                         head_sha(wt))
    def test_push_head_rejected_remote_moved(self):
        # advance origin/audit/auto from a second clone, then push from stale base
        clone2 = second_clone(repo, tmp)
        git(clone2, "checkout", "-b", "audit/auto", "origin/master")
        commit_as(clone2, "remote-move", "other@x19.local")
        git(clone2, "push", "origin", "audit/auto")
        ok, err = push_head("audit/auto", wt_stale)       # wt_stale based on old master
        self.assertFalse(ok); self.assertNotEqual(err, "")
        self.assertEqual(git(repo, "rev-parse", "origin/audit/auto").strip(),
                         git(clone2, "rev-parse", "audit/auto").strip())  # remote untouched
    def test_delete_remote_branch(self):
        push_head("audit/auto", wt); ok, _ = delete_remote_branch("audit/auto", repo)
        self.assertTrue(ok)
        self.assertNotIn("audit/auto", git(repo, "branch", "-r"))
```

(Helpers `push_two_commits_as`, `push_one_commit_as`, `commit_as`, `second_clone`, `modify_three_files`, `wt_stale` are small local helpers in the test file; `second_clone` = `git clone bare tmp/clone2`.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd tools && $PY -m unittest audit.test_git_utils -v`
Expected: ERROR/FAIL — old module lacks the new names (ImportError)

- [ ] **Step 3: Rewrite `tools/audit/git_utils.py`** per the interface above; create `tools/audit/testutil.py`. Note the accepted transitional breakage: `audit/cycle.py` still imports deleted names until Task 8 — do not run `run_audit.py`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd tools && $PY -m unittest audit.test_git_utils -v`
Expected: PASS (11 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/git_utils.py tools/audit/testutil.py tools/audit/test_git_utils.py
git commit -m "feat(audit): worktree-isolated git primitives; remove stash/reset/force-push"
```

---

### Task 5: analysis layer — structured warnings, root-scoped format, repo-param collector

**Files:**
- Modify: `tools/audit/static_analysis.py`, `tools/audit/collector.py`
- Test: `tools/audit/test_analysis.py`

**Interfaces:**
- Consumes: `config` (CHECKS/INCLUDE_FLAGS/AUDIT_DIRS/EXCLUDE_PATTERNS/REPO_DIR), `resolve_tools()` (Task 1).
- Produces from `static_analysis.py`:
  - `@dataclass(frozen=True) Warning` — `file: str`, `check: str`, `message: str`.
  - `parse_tidy_line(line: str) -> Warning | None` — matches `^(?P<file>[^:]+):(?P<line>\d+):(?P<col>\d+): warning: (?P<msg>.*) \[(?P<check>[^\]]+)\]$`; returns `Warning(file, check, msg)`; `note:`/`error:`/unparsable → `None`. (Warnings only — errors stay out of the fingerprint memory.)
  - `run_clang_tidy(files: list[str], root: Path, tools: dict[str, str | None]) -> list[Warning]` — runs `tools["clang-tidy"]` with `--checks=<config.CHECKS>` and `-- -std=c11 <INCLUDE_FLAGS split>` with `cwd=root`; tool missing → log + `[]`; parses stdout+stderr lines via `parse_tidy_line`.
  - `run_clang_format(files: list[str], root: Path, clang_format: str) -> list[str]` — formats `root/<f>` in place; returns files whose bytes actually changed (compare before/after). Tool missing → log + `[]`.
- Produces from `collector.py`: `collect_files(directory: str, repo: Path, extensions=("*.c", "*.cpp", "*.h")) -> list[str]` and `collect_all(repo: Path = config.REPO_DIR) -> list[str]` (same filtering as today; only the path source becomes a parameter).

- [ ] **Step 1: Write the failing test** — `tools/audit/test_analysis.py`:

```python
TIDY_LINE = ("drivers/src/x.c:12:5: warning: variable 'x' is uninitialized "
             "[bugprone-uninitialized]")

class TestParse(unittest.TestCase):
    def test_parse_warning(self):
        w = parse_tidy_line(TIDY_LINE)
        self.assertEqual((w.file, w.check, w.message),
                         ("drivers/src/x.c", "bugprone-uninitialized",
                          "variable 'x' is uninitialized"))
    def test_parse_rejects_notes_errors_and_garbage(self):
        for s in ["drivers/src/x.c:1:1: note: see here",
                  "drivers/src/x.c:1:1: error: bad [x-y]",
                  "1 warning generated.", "garbage"]:
            self.assertIsNone(parse_tidy_line(s))

class TestFormat(unittest.TestCase):
    def test_format_only_touches_root(self):
        # scratch repo via make_scratch; plant unformatted file; format against scratch root
        changed = run_clang_format([rel], env.repo, clang_format_path)
        self.assertEqual(changed, [rel])
        self.assertNotEqual(content(rel), ORIGINAL)          # actually changed
    def test_already_formatted_returns_empty(self):
        self.assertEqual(run_clang_format([formatted_rel], env.repo, clang_format_path), [])

class TestTidy(unittest.TestCase):
    def test_missing_tool_returns_empty(self):
        self.assertEqual(run_clang_tidy(["drivers/src/seed.c"], env.repo,
                                        {"clang-tidy": None, ...}), [])

class TestCollector(unittest.TestCase):
    def test_collect_all_repo_param(self):
        # scratch: drivers/src/a.c, drivers/src/main.c (excluded), drivers/src/sub/b.h
        self.assertEqual(collect_all(env.repo), ["drivers/src/a.c", "drivers/src/sub/b.h"])
    def test_default_repo_is_real(self):
        files = collect_all()
        self.assertTrue(files)
        self.assertFalse(any(f.endswith("main.c") for f in files))
```

(`clang_format_path` = `config.resolve_tool("clang-format")`; `content(rel)` reads scratch bytes.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_analysis -v`
Expected: FAIL/ERROR — old signatures (`parse_tidy_line` missing, `run_clang_format` wrong arity)

- [ ] **Step 3: Implement** per the interfaces; update `collector.py` signatures only (filtering logic unchanged).

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_analysis -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/static_analysis.py tools/audit/collector.py tools/audit/test_analysis.py
git commit -m "feat(audit): structured clang-tidy warnings and root-scoped formatting"
```

---

### Task 6: tests runner — honest baseline statuses

**Files:**
- Modify: `tools/audit/tests.py`
- Test: `tools/audit/test_tests_runner.py`

**Interfaces:**
- Consumes: `config.TEST_DIR`.
- Produces: `run_tests() -> tuple[bool | None, list[str]]` —
  - `TEST_DIR` missing → `(None, ["not built"])` (was `(False, ["Test directory not found"])`).
  - No `test_*` executables → `(None, ["no binaries"])` (was `(False, [...])`).
  - Else `(all_passed, results)` exactly as today, but executable discovery drops the broken ELF/`file` check in favor of `p.is_file() and os.access(p, os.X_OK)` (macOS binaries are Mach-O; the old ELF test never matched and only the fallback saved it).

- [ ] **Step 1: Write the failing test** — `tools/audit/test_tests_runner.py`:

```python
class TestRunTests(unittest.TestCase):
    def test_missing_dir_is_none_not_false(self):
        with mock.patch.object(config, "TEST_DIR", self.tmp / "nope"):
            passed, results = run_tests()
        self.assertIsNone(passed); self.assertEqual(results, ["not built"])
    def test_pass_and_fail_binaries(self):
        write_exec(self.tmp / "test_ok", "#!/bin/sh\nexit 0\n")
        write_exec(self.tmp / "test_bad", "#!/bin/sh\nexit 1\n")
        with mock.patch.object(config, "TEST_DIR", self.tmp):
            passed, results = run_tests()
        self.assertFalse(passed)
        self.assertTrue(any("test_ok" in r and "✓" in r for r in results))
        self.assertTrue(any("test_bad" in r and "✗" in r for r in results))
    def test_all_pass(self):
        write_exec(self.tmp / "test_ok", "#!/bin/sh\nexit 0\n")
        with mock.patch.object(config, "TEST_DIR", self.tmp):
            passed, _ = run_tests()
        self.assertTrue(passed)
    def test_no_binaries_is_none(self):
        with mock.patch.object(config, "TEST_DIR", self.tmp):
            passed, results = run_tests()
        self.assertIsNone(passed); self.assertEqual(results, ["no binaries"])
```

(`write_exec` writes + `chmod 0o755`; `mock` = `unittest.mock`.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_tests_runner -v`
Expected: FAIL — old code returns `False` for missing/no-binaries cases

- [ ] **Step 3: Implement** per the interface.

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_tests_runner -v`
Expected: PASS (4 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/tests.py tools/audit/test_tests_runner.py
git commit -m "fix(audit): honest test-baseline statuses and macOS executable check"
```

---

### Task 7: github — hardened `gh()` + PR/CI helpers

**Files:**
- Modify: `tools/audit/github.py`
- Test: `tools/audit/test_github.py` (uses `testutil.make_scratch` stub `gh`)

**Interfaces:**
- Consumes: `testutil` stub `gh` for tests; real `gh` in production (resolved via PATH/`env`).
- Produces:
  - `gh(args: list[str], cwd: Path | None = None, env: dict | None = None) -> tuple[int, str, str]` — `(returncode, stdout, stderr)`. `FileNotFoundError` (binary missing) → `(127, "", "gh not found: <name>")`. Never raises.
  - `gh_auth_ok(env: dict | None = None) -> bool` — `gh ["auth", "status"]` rc == 0.
  - `pr_open_for(branch: str, cwd: Path | None = None, env: dict | None = None) -> dict | None` — `gh ["pr", "list", "--head", branch, "--state", "open", "--json", "number,url,headRefOid"]`; first JSON object or `None` (also `None` on rc != 0 or unparsable JSON).
  - `pr_create(branch: str, title: str, body: str, cwd: Path | None = None, env: dict | None = None) -> str | None` — `gh ["pr", "create", "--base", "master", "--head", branch, "--title", title, "--body", body]`; returns stripped stdout URL when rc == 0 and stdout looks like a URL (starts with `http`), else `None`. No `--label`/`--fill` (label may not exist; `--fill` opens editor risk).
  - `pr_edit_body(number: int, body: str, cwd: Path | None = None, env: dict | None = None) -> bool` — `gh ["pr", "edit", str(number), "--body", body]`; rc == 0.
  - `pr_ci_status(head_sha: str, cwd: Path | None = None, env: dict | None = None) -> str` — `gh ["run", "list", "--commit", head_sha, "--json", "status,conclusion", "--limit", "10"]` → mapping: any conclusion in `{FAILURE, CANCELLED, TIMED_OUT, STALE, ACTION_REQUIRED}` → `"red"`; else any status in `{queued, in_progress, waiting, requested}` → `"pending"`; else any runs → `"green"`; empty list/rc != 0 → `"none"`.
  - Keep: `get_pr_number(url: str) -> str | None`; `@dataclass PRComment`; `check_pr_comments(number: str, cwd: Path | None = None, env: dict | None = None) -> list[PRComment]` (same actionable-word filter; reimplemented on the new `gh()` tuple API).
  - **Delete:** `create_pr`, `_get_existing_pr_url`, `_build_pr_body` (PR body construction moves to `cycle.py`).
  - All `gh` invocations pass `cwd` so `gh` resolves the repo from the worktree/repo directory, and `env` so tests can inject the stub PATH.

- [ ] **Step 1: Write the failing test** — `tools/audit/test_github.py` (scratch env + `stub_env` in `setUp`):

```python
class TestGhHardened(unittest.TestCase):
    def test_missing_binary_returns_127(self):
        rc, out, err = gh(["auth", "status"], env={"PATH": "/nonexistent", **os.environ})
        self.assertEqual(rc, 127); self.assertIn("not found", err)
    def test_gh_auth_ok(self):
        self.assertTrue(gh_auth_ok(env=self.env)); # stub exits 0 for auth status
    def test_pr_open_for(self):
        self.assertIsNone(pr_open_for("audit/auto", env=self.env))
        (self.env.gh_log.parent / "gh.log.pr_open").touch()   # marker beside gh_log
        pr = pr_open_for("audit/auto", env=self.env)
        self.assertEqual(pr["number"], 1)
    def test_pr_create_returns_url(self):
        url = pr_create("audit/auto", "t", "b", env=self.env)
        self.assertEqual(url, "https://github.com/x/y/pull/1")
        self.assertIn("pr create", self.env.gh_log.read_text())
    def test_pr_edit_body(self):
        self.assertTrue(pr_edit_body(1, "body", env=self.env))
        self.assertIn("pr edit 1 --body body", self.env.gh_log.read_text())
    def test_ci_status_mapping(self):
        self.assertEqual(pr_ci_status("abc", env=self.env), "none")      # stub []
        (self.env.gh_log.parent / "gh.log.ci_red").touch()
        self.assertEqual(pr_ci_status("abc", env=self.env), "red")
        os.remove(self.env.gh_log.parent / "gh.log.ci_red")
        (self.env.gh_log.parent / "gh.log.ci_green").touch()
        self.assertEqual(pr_ci_status("abc", env=self.env), "green")

class TestKept(unittest.TestCase):
    def test_get_pr_number(self):
        self.assertEqual(get_pr_number("https://github.com/o/r/pull/314"), "314")
        self.assertIsNone(get_pr_number("garbage"))
```

(Stub marker files live next to `gh_log` because the stub script derives them from `$GH_LOG` — see Task 4 stub: markers are `$GH_LOG.pr_open`, `$GH_LOG.ci_red`, `$GH_LOG.ci_green`. Test helper `marker(name)` = `Path(str(env.gh_log) + name)`.)

- [ ] **Step 2: Run test to verify it fails**

Run: `cd tools && $PY -m unittest audit.test_github -v`
Expected: ERROR/FAIL — old `gh()` returns a bare string; helpers missing

- [ ] **Step 3: Implement** per the interfaces; delete the old functions; re-implement `check_pr_comments` on the tuple API (keep the same `actionable_words` set and `PRComment` dataclass).

- [ ] **Step 4: Run test to verify it passes**

Run: `cd tools && $PY -m unittest audit.test_github -v`
Expected: PASS (7 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/github.py tools/audit/test_github.py
git commit -m "feat(audit): hardened gh wrapper, PR helpers, CI status mapping"
```

---

### Task 8: cycle — rewrite the orchestration

**Files:**
- Rewrite: `tools/audit/cycle.py`
- Test: `tools/audit/test_cycle.py` (scratch repo + stub `gh`)

**Interfaces:**
- Consumes: everything from Tasks 1–7 (`config`, `state`, `notify`, `git_utils`, `static_analysis`, `tests`, `github`, `collector`, `testutil`).
- Produces:
  - `@dataclass(frozen=True) CycleResult` — `exit_code: int`, `result: str` (`ok | no-changes | blocked | hands-off | paused | push-conflict | locked | dry-ok`).
  - `doctor(tools: dict[str, str | None], repo: Path, env: dict | None = None) -> tuple[bool, list[str]]` — checks: all four tools resolve (non-`None`); `gh_auth_ok(env)`; `git_fetch_master(repo)`. Returns `(ok, problems)` with human-readable problem strings (`"clang-tidy not found"`, `"gh auth failed"`, `"git fetch origin master failed"`).
  - `build_pr_body(cycle_ts: str, files_changed: list[str], new_warnings: list[Warning], known_count: int, baseline: str, cycle_id: str) -> str` — markdown: header (cycle id/timestamp), summary lines (files changed, new/known warning counts, baseline test status), changed-file list, top-10 new warnings with file:check:message, known-warning count, and a note that CI is watched automatically each cycle.
  - `run_cycle(dry: bool = False, *, repo: Path | None = None, state_path: Path | None = None, env: dict | None = None) -> CycleResult` — defaults: `repo = config.REPO_DIR`, `state_path = config.STATE_PATH`, `env = None` (real PATH). All git/gh calls receive `repo`/worktree `cwd` and `env`.

  Cycle flow (spec: Design → Cycle flow; implement exactly, in order):
  1. `cycle_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")`; log prefix `[audit <cycle_id>]`.
  2. `dry`: run `doctor` + analyze (collect + clang-tidy + baseline tests) + log summary; return `CycleResult(0, "dry-ok")`. No lock, no worktree, no writes anywhere.
  3. Non-dry: `tools = resolve_tools()`; `ok, problems = doctor(tools, repo, env)` → not ok: `notify("blocked:tools", ...)`, `save_state(last_result="blocked")`, return `CycleResult(1, "blocked")`.
  4. Lock: `lock_path = repo / ".worktrees" / "audit.lock"` (mkdir parents first); `os.open(O_CREAT|O_RDWR)` + `fcntl.flock(LOCK_EX|LOCK_NB)`; `OSError` → log, return `CycleResult(0, "locked")`. Hold fd for the cycle; close in `finally`.
  5. `state, corrupt = load_state(state_path)`; corrupt → `notify("state-corrupt", ...)`; `state.cycles_run += 1`; `now = datetime.now(timezone.utc)`.
  6. CI check: if `state.last_pr`: `ci = pr_ci_status(head_sha, cwd=repo, env=env)`; set `ci_seen`; if `"red"` → `paused = True`; elif `pr_open_for(config.JOB_BRANCH, cwd=repo, env=env) is None` → `paused = False`; elif `"green"` → `paused = False`. If `paused` → `save_state`, return `CycleResult(0, "paused")`.
  7. Prune: `remove_stale_worktrees(repo / ".worktrees", repo)`.
  8. Analyze (read-only): `files = collect_all(repo)`; `warnings = run_clang_tidy(files, repo, tools)`; for each: `fp = warning_fingerprint(...)`; `count = record_warning(state, fp, w.file, w.check, now)`; count == 1 → new_warnings list. `baseline_passed, baseline_results = run_tests()`; `baseline = "passed"|"failed"|"not built"`.
  9. Ownership: `kind, commits = branch_ownership(config.JOB_BRANCH, repo, config.JOB_EMAIL, state.job_commits)`; `pr = pr_open_for(config.JOB_BRANCH, cwd=repo, env=env)`.
     - `kind == "mixed"` → `notify("ownership-conflict", ...)`, `save_state(last_result="hands-off")`, return `CycleResult(0, "hands-off")`.
     - `kind == "all-job"` and `pr is None` → `delete_remote_branch(config.JOB_BRANCH, repo)` (log failure, continue); `base = "origin/master"`.
     - `kind == "all-job"` and `pr` → `base = f"origin/{config.JOB_BRANCH}"`.
     - `kind == "absent"` → `base = "origin/master"`.
  10. Worktree: `wt = repo / ".worktrees" / f"audit-{cycle_id}"`; `worktree_add(base, wt, repo)` — on exception: log, `worktree_remove` best-effort, return `CycleResult(1, "blocked")` (wrap the whole remaining body in try/finally for cleanup).
  11. Fix: `changed = run_clang_format(files, wt, tools["clang-format"])`; `modified = [p for p in status_porcelain(wt).splitlines() ...]` (porcelain `XY path` → take the path field, strip quotes); keep only `p in set(files)`; dropped extras → log (A5 belt-and-braces).
  12. No diff: `changed` empty → cleanup, `save_state(last_run=now.isoformat(), last_result="no-changes")`, return `CycleResult(0, "no-changes")`.
  13. Commit+push: `stage_paths(changed, wt)`; `staged = staged_names(wt)`; assert `set(staged) <= set(files)` (violation → log, abort cycle, `CycleResult(1, "blocked")`); message = `f"audit: clang-format fixes ({len(staged)} files)"` + body lines (cycle id, `warnings: X new / Y known`, `baseline tests: <baseline>`); `sha = commit_as_job(message, wt, config.JOB_NAME, config.JOB_EMAIL)`; `record_job_commit(state, sha)`; `ok, out = push_head(config.JOB_BRANCH, wt)`; not ok → `fetch_branch(config.JOB_BRANCH, repo)`; re-run step 9 ownership; if still pushable → retry `push_head` once; else `notify("push-conflict", ...)`, return `CycleResult(1, "push-conflict")`.
  14. PR: `head = head_sha(wt)`; `body = build_pr_body(...)`; if `pr` (open) → `pr_edit_body(pr["number"], body)`; `notify(f"pr-updated:{pr['number']}:{head}", ...)`; else `url = pr_create(config.JOB_BRANCH, f"audit: automated clang-format fixes ({len(staged)} files)", body)`; `notify("pr-ready", ...)`; update `state.last_pr = {"number": int(get_pr_number(url) or 0), "url": url or "", "head_sha": head, "ci_seen": "none", "paused": False}`.
  15. Cleanup (`finally`): `worktree_remove(wt, repo)` (best-effort, log failures); close lock fd; `state.last_run = now.isoformat()`; `state.last_result = "ok"` (or the failure result); `save_state(state_path)`.

- [ ] **Step 1: Write the failing tests** — `tools/audit/test_cycle.py` (scratch + stub env via `make_scratch`/`stub_env`; `state_path = tmp/"state.json"`):

```python
class TestDoctor(unittest.TestCase):
    def test_ok(self):
        ok, problems = doctor(resolve_tools(), env.repo, env=self.env)
        self.assertTrue(ok, problems); self.assertEqual(problems, [])
    def test_missing_tool(self):
        tools = resolve_tools(); tools["clang-tidy"] = None
        ok, problems = doctor(tools, env.repo, env=self.env)
        self.assertFalse(ok); self.assertTrue(any("clang-tidy" in p for p in problems))

class TestDryAndLock(unittest.TestCase):
    def test_dry_readonly(self):
        before = status_porcelain(env.repo)
        r = run_cycle(dry=True, repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual(r.result, "dry-ok"); self.assertEqual(r.exit_code, 0)
        self.assertEqual(status_porcelain(env.repo), before)
    def test_lock_contention(self):
        (env.repo / ".worktrees").mkdir(parents=True, exist_ok=True)
        fd = os.open(env.repo / ".worktrees" / "audit.lock", os.O_CREAT | os.O_RDWR)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual((r.exit_code, r.result), (0, "locked")); os.close(fd)

class TestCyclePaths(unittest.TestCase):
    def test_happy_path(self):
        plant_unformatted(env.repo)
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual((r.exit_code, r.result), (0, "ok"))
        self.assertIn("refs/heads/audit/auto", git(env.bare, "branch", "-a", "--list"))
        files = git(env.bare, "diff", "--name-only", "master", "audit/auto").split()
        self.assertEqual(files, ["drivers/src/audit_target.c"])
        self.assertIn("pr create", env.gh_log.read_text())
        st, _ = load_state(sp); self.assertEqual(st.last_pr["number"], 1)
        self.assertEqual(st.last_result, "ok")
    def test_no_diff_quiet(self):
        write_formatted_file(env.repo)          # already clang-format clean
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual(r.result, "no-changes")
        self.assertNotIn("pr create", env.gh_log.read_text())
        self.assertNotIn("refs/heads/audit/auto", git(env.bare, "branch", "-a", "--list"))
    def test_mixed_ownership_hands_off(self):
        plant_unformatted(env.repo)
        clone2 = second_clone(env.repo, env.tmp)
        git(clone2, "checkout", "-b", "audit/auto", "origin/master")
        commit_as(clone2, "human work", "human@x19.local"); git(clone2, "push", "origin", "audit/auto")
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual((r.exit_code, r.result), (0, "hands-off"))
        st, _ = load_state(sp); self.assertIn("ownership-conflict", st.notify_keys)
    def test_push_retry_once(self):
        plant_unformatted(env.repo)
        calls = {"n": 0}
        real_push = git_utils.push_head
        def flaky(branch, cwd):
            calls["n"] += 1
            if calls["n"] == 1: return False, "stale info"
            return real_push(branch, cwd)
        with mock.patch.object(git_utils, "push_head", flaky):
            r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual(r.result, "ok"); self.assertEqual(calls["n"], 2)
    def test_paused_on_red_ci(self):
        seed_state_with_last_pr(sp, head_sha="abc", paused=False)   # helper writes state
        (env.gh_log.parent / "gh.log.ci_red").touch()               # stub markers key off GH_LOG
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertEqual(r.result, "paused")
        self.assertNotIn("refs/heads/audit/auto", git(env.bare, "branch", "-a", "--list"))
    def test_resume_when_pr_gone(self):
        seed_state_with_last_pr(sp, head_sha="abc", paused=True)    # no markers → ci "none", no open PR
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertNotEqual(r.result, "paused")
    def test_resume_when_ci_green(self):
        seed_state_with_last_pr(sp, head_sha="abc", paused=True)
        (env.gh_log.parent / "gh.log.ci_green").touch()
        (env.gh_log.parent / "gh.log.pr_open").touch()
        r = run_cycle(repo=env.repo, state_path=sp, env=self.env)
        self.assertNotEqual(r.result, "paused")
```

(`seed_state_with_last_pr` writes a valid state JSON with `last_pr` set; `write_formatted_file` plants a clang-format-clean file; helpers as in Task 4.)

- [ ] **Step 2: Run tests to verify they fail**

Run: `cd tools && $PY -m unittest audit.test_cycle -v`
Expected: ERROR — old `cycle.py` has no `CycleResult`/`doctor` and imports stale `git_utils` names

- [ ] **Step 3: Rewrite `tools/audit/cycle.py`** per the flow above. Keep `_check_pr_feedback` behavior (report-only) by calling `check_pr_comments(pr_number, cwd=repo, env=env)` after PR create/update and logging actionable comments. Every log line carries the cycle id.

- [ ] **Step 4: Run tests to verify they pass**

Run: `cd tools && $PY -m unittest audit.test_cycle -v`
Expected: PASS (9 tests)

- [ ] **Step 5: Commit**

```bash
git add tools/audit/cycle.py tools/audit/test_cycle.py
git commit -m "feat(audit): worktree-isolated cycle orchestration with ownership guards"
```

---

### Task 9: audit_selftest — shipped end-to-end regression harness

**Files:**
- Create: `tools/audit_selftest.py`

**Interfaces:**
- Consumes: `run_cycle`, `doctor`, all Task 1–8 modules, `testutil.make_scratch`.
- Produces: standalone runnable harness — `cd tools && $PY audit_selftest.py -v` — exit 0 when all scenarios pass. This is the **regression net for anti-goals A1–A5** and must be green before Task 11.

Scenarios (each a `unittest.TestCase` method; fresh scratch per scenario in `setUp`):

1. `test_main_tree_untouched` (A1): snapshot `status --porcelain`, `HEAD` sha, `git stash list` of the scratch **main tree** (which itself simulates the user's tree — plant uncommitted WIP edit + untracked junk `.pi-glla/x.json`, `build/z.o` before the cycle); plant an unformatted audit-set file; run a full cycle; assert porcelain/HEAD/stash-list **identical** afterward, and `.worktrees/` contains no leftover `audit-*` dir.
2. `test_commit_scope` (A2/A5): after scenario-1-style cycle, `git --git-dir=bare diff --name-only master audit/auto` == exactly the planted file; commit author email == `config.JOB_EMAIL`; junk files absent from the commit.
3. `test_human_commit_hands_off` (A2): human commit on `origin/audit/auto` (via second clone) → cycle returns `hands-off`; bare has no new ref movement; `ownership-conflict` in state `notify_keys`.
4. `test_doctor_blocked_no_mutation` (A1/G6): run with `env={"PATH": str(empty_dir)}` (no git/gh/tools) → `doctor` fails → `run_cycle` returns `(1, "blocked")`; main-tree porcelain unchanged; no `.worktrees/audit-*` created.
5. `test_quiet_cycle_no_churn` (G5): pre-formatted repo → `no-changes`; `gh_log` contains no `pr create`/`pr edit`; state `cycles_run == 1`, `last_result == "no-changes"`.
6. `test_stale_worktree_recovery` (A1/G7): plant `.worktrees/audit-stale/f` dir + `git worktree add .worktrees/audit-stale origin/master` (real metadata); plant unformatted file; cycle → succeeds (`ok`), `audit-stale` dir gone, `git worktree list` clean, main tree untouched.
7. `test_notification_cooldown_end_to_end` (A4/G8): human commit on `origin/audit/auto` (same setup as scenario 3), then run **two consecutive cycles**; both return `hands-off` and both attempt `notify("ownership-conflict", ...)`. Assert: `state.notify_keys["ownership-conflict"]` holds a single timestamp, and the second cycle's captured stdout contains the notify `suppressed (cooldown)` line while the first does not.

- [ ] **Step 1: Write the harness** with the seven scenarios above (assertions as code, reusing `testutil` helpers; capture stdout for log assertions via `contextlib.redirect_stdout`).

- [ ] **Step 2: Run it**

Run: `cd tools && $PY audit_selftest.py -v`
Expected: PASS (7 tests). Any failure → fix the offending Task 1–8 module (not the test) and re-run; this is the integration gate for the whole plan.

- [ ] **Step 3: Run the full unit suite**

Run: `cd tools && $PY -m unittest discover -s audit -t . -p 'test_*.py' -v`
Expected: PASS (all module tests: config 5, state 8, notify 4, git_utils 11, analysis 7, tests_runner 4, github 7, cycle 9 = 55)

- [ ] **Step 4: Commit**

```bash
git add tools/audit_selftest.py
git commit -m "test(audit): end-to-end regression harness for anti-goals A1-A5"
```

---

### Task 10: run_audit — `--doctor`, `--status`, exit codes

**Files:**
- Modify: `tools/run_audit.py`

**Interfaces:**
- Consumes: `audit.cycle.run_cycle`, `audit.cycle.doctor`, `audit.config.resolve_tools`, `audit.state.load_state`.
- Produces (CLI contract — `tools/launch_audit.sh` calls `run_audit.py --once` and must keep working):
  - `--once` → `sys.exit(run_cycle(dry=args.dry).exit_code)`.
  - `--dry` → unchanged meaning (read-only analyze; now returns `dry-ok`).
  - `--interval N` loop → unchanged behavior; each iteration logs `CycleResult.result` and continues on any `CycleResult` (never crashes the loop); exceptions still caught + logged + loop continues.
  - `--doctor` → print a report: each tool's resolved path or `MISSING`; `gh auth: ok|FAIL`; `git fetch origin master: ok|FAIL`; `state file: <path> (present|absent)`; `lock dir writable: yes|no`. Exit 0 when all checks pass, else 1. Does not create worktrees or take the lock.
  - `--status` → print state summary: `last_run`, `last_result`, `cycles_run`, known-warning count, `last_pr` (number, url, head_sha, ci_seen, paused), notify-key count; when the state file is absent print `no state yet` and exit 0.
  - Existing flags `--verbose` kept (passed through to logging verbosity if/when implemented; no behavior change required now).

- [ ] **Step 1: Add the flags** per the contract; keep the module's banner printing for `--once`/loop mode.

- [ ] **Step 2: Verify on the real machine** (this machine has all tools + gh auth, verified 2026-12-05):

```bash
cd tools
$PY run_audit.py --doctor; echo "doctor exit: $?"        # expect: exit 0, all ok
$PY run_audit.py --status; echo "status exit: $?"         # expect: exit 0 ("no state yet" on first run)
git -C .. status --porcelain > /tmp/pre.txt               # snapshot real tree
$PY run_audit.py --once --dry; echo "dry exit: $?"        # expect: exit 0, dry-ok summary
git -C .. status --porcelain > /tmp/post.txt
diff /tmp/pre.txt /tmp/post.txt && echo "TREE UNTOUCHED"  # expect: identical
```

Expected: doctor 0, status 0, dry 0, `TREE UNTOUCHED`.

- [ ] **Step 3: Verify the launchd wrapper path still resolves** (job bypasses it, but `launch_audit.sh` uses bare `python3`):

```bash
python3 --version    # expect >= 3.10 (cycle uses `X | None` syntax); note if older
```

If `python3` is older than 3.10, update `tools/launch_audit.sh` to the 3.15 interpreter (one-line change) — the plist does not use this wrapper, so this is hygiene only.

- [ ] **Step 4: Commit**

```bash
git add tools/run_audit.py tools/launch_audit.sh   # launch_audit.sh only if Step 3 changed it
git commit -m "feat(audit): --doctor/--status entry points and CycleResult exit codes"
```

---

### Task 11: ship — push, PR, CI, reload the job (user go-ahead gate)

**Files:**
- No source changes; ops + review steps. (Fix-forward commits allowed if CI flags something.)

**Interfaces:**
- Consumes: everything above green.
- Produces: a merged-quality PR + a live, verified hourly job.

- [ ] **Step 1: Pre-flight** — full suites green one more time:

```bash
cd tools && $PY -m unittest discover -s audit -t . -p 'test_*.py' -v && $PY audit_selftest.py -v
```

Expected: 55 unit tests + 7 selftest scenarios, all PASS.

- [ ] **Step 2: Push the branch and open the PR** (from the implementation worktree):

```bash
git push -u origin feat/audit-job-rebuild
gh pr create --base master --head feat/audit-job-rebuild \
  --title "refactor(audit): rebuild audit job — worktree isolation, ownership guards, CI watch, findings memory" \
  --body "<summarize: why (2026-12-05 sabotage of PR #314), what changed per spec goals G1-G8, test evidence (55 unit + 7 selftest), anti-goals A1-A5 net>"
```

Title/body must match actual contents (user constraint). Record the PR number.

- [ ] **Step 3: Watch CI to green** — `gh pr checks <number> --watch` (or poll); the only check is "Cross-Compile STM32 Firmware & Check Formatting". Any red → fix forward on the branch, re-push, re-watch. **Never merge your own PR** (NG1) — hand to the user for review/merge.

- [ ] **Step 4: Wait for user merge**, then sync and reload the job (user go-ahead required — design call #8). Run the sync **in the main repo working tree** (it is on `master`; do not check out `master` inside the implementation worktree — it is already checked out there):

```bash
cd <main-repo> && git pull --ff-only
plutil -lint ~/Library/LaunchAgents/com.purduerov.audit-loop.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.purduerov.audit-loop.plist
launchctl print gui/$(id -u)/com.purduerov.audit-loop | head -5   # expect: loaded, program args point at python3.15 + run_audit.py --once
```

- [ ] **Step 5: Kick a live cycle and verify** —

```bash
launchctl kickstart gui/$(id -u)/com.purduerov.audit-loop
sleep 30 && tail -40 ~/.pi/agent/audit-loop.log      # path per plist StandardOutPath; also check error log
```

Expected: a clean cycle log line (`[audit <id>] …` with result `ok | no-changes | …`), no traceback, main tree untouched (`git status --porcelain` clean), `.worktrees/` contains only the (removed) cycle dir or is empty.

- [ ] **Step 6: Verify the CI-watch loop** — if the cycle opened/updated a PR, the *next* cycle's step 0.5 must log a CI check for the recorded head sha (check log for the `ci` line or `state.json` `last_pr.ci_seen` changing from `"none"`). Report the observed value to the user.

- [ ] **Step 7: Report** — summarize to the user: PR number + URL, CI status, job reload confirmation, first cycle result, and (if a PR exists) that it awaits their review — the job will not merge it.

---

## Definition of Done

1. `cd tools && $PY -m unittest discover -s audit -t . -p 'test_*.py' -v` → 55 tests PASS.
2. `cd tools && $PY audit_selftest.py -v` → 7 scenarios PASS (A1–A5 regression net green).
3. `$PY run_audit.py --doctor` → exit 0 on this machine.
4. Live `--once --dry` cycle leaves `git status --porcelain` byte-identical.
5. PR opened with accurate title/body, CI green, **merged by the user** (never the job).
6. launchd job reloaded (user go-ahead), first live cycle logged cleanly, CI-watch verified on the following cycle.
7. Main tree never modified at any point: no stash entries created, no branch checkouts in the main tree, `audit/fix` untouched.
