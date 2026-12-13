# Design: Self-Sustaining Isolated Audit Job (X19-Embedded)

**Date:** 2026-12-05
**Status:** draft for approval
**Scope:** `tools/run_audit.py` + `tools/audit/*`, launchd plist, new self-test harness

## Intent & why

The hourly launchd job (`com.purduerov.audit-loop` → `tools/run_audit.py --once` →
`tools/audit/cycle.py`) applies clang-format fixes, reports clang-tidy warnings, runs
the unit-test binaries, and proposes a PR (`audit/fix` → `master`).

On 2026-12-05 it stashed the user's uncommitted work (`git stash --include-untracked`),
committed agent-state junk (`.pi-glla/`) via `git add -A`, and force-pushed the result
over the real fix sitting on open PR #314 — wiping the PR's diff. The tool must be
rebuilt so that class of failure is **structurally impossible**, its output is
**verified**, its state **remembers**, and it **recovers** from its own failure modes
instead of half-mutating the repo.

## Goals

- **G1 — Main-tree inviolability.** The job never modifies the user's working tree,
  branches, index, or stashes. All writes happen in an isolated git worktree under
  `.worktrees/` (gitignored since #315). The main tree is touched read-only (analysis).
- **G2 — Scoped output.** Only files the job itself formatted may be staged
  (path-filtered `git add -- <paths>`; never `add -A`). Junk dirs (`.pi-glla/`,
  `build*/`, `.worktrees/`) can never enter a commit.
- **G3 — Branch ownership.** The job pushes to `audit/fix` only when every commit on
  `origin/audit/fix` (since the merge-base with `master`) is job-authored (author email
  `audit-loop@x19.local`, or sha recorded in state). Human commits on the branch →
  hands off + notify. **Never force-push.**
- **G4 — Verified output.** The job watches CI on its own PR head (async, once per
  cycle). Red CI on a job commit → pause further pushes to that branch until green or
  a human acts. Baseline test status is recorded in the PR body; CI is the quality gate.
- **G5 — Memory.** Fingerprinted findings, last PR/head, CI status seen, notification
  dedupe keys persist in `~/.pi/agent/audit-state.json` (outside the repo → can never
  be committed). New vs. known warnings are distinguished; a quiet cycle (no diff, no
  new warnings) produces **no PR churn**.
- **G6 — Self-sustaining failure.** Missing tools, `gh` auth failure, network failure,
  lock contention, crashed prior cycle: each degrades to log + (deduped) notify + clean
  exit. Worktree cleanup runs in `finally`. State writes are atomic. The job never
  half-mutates state.
- **G7 — Re-entrancy safety.** `flock` on a lockfile; a second concurrent cycle exits
  immediately. A cycle killed mid-run is recovered by `git worktree prune` + stale
  worktree removal on the next run.
- **G8 — Notify, don't spam.** macOS notifications (`osascript`) + log for: PR
  ready/updated, CI red, ownership conflict, blocked (tool/auth), push conflict.
  Deduped per key with a 24h cooldown (re-notify only when the key's severity changes).

## Non-goals

- **NG1 — Auto-merge.** A human reviews and merges. The job never merges its own PR.
- **NG2 — Wider fix scope.** Fixes remain clang-format-only this change. clang-tidy
  stays report-only; `clang-tidy --fix` is a future opt-in (separate design).
- **NG3 — Auto-revert.** Red CI → notify + pause, not automatic revert commits
  (auto-revert can thrash against human pushes).
- **NG4 — New cadence.** Hourly `StartInterval` and `RunAtLoad` stay as-is.
- **NG5 — Other repos.** X19-Embedded only.

## Anti-goals (a failure even if it technically works)

- **A1.** Any modification of the user's tree/branches/stashes under any circumstance
  (including "harmless" stash/pop or checkout).
- **A2.** Force-pushing over any commit the job did not author.
- **A3.** Leaving a PR up without having checked its CI.
- **A4.** More than one notification per key per cooldown window.
- **A5.** Committing anything outside the job's own formatted-file set.

## Constraints

- macOS launchd; Homebrew python3.15; `gh` (plist PATH fixed 2026-12-05, job currently
  unloaded); clang-tidy/clang-format under `/opt/homebrew/opt/llvm/bin` — resolved at
  runtime via `shutil.which` with configured fallback, never assumed.
- Repo flow is PRs to `master` (branch protection may require PRs; direct master pushes
  are not assumed possible).
- `.worktrees/` is the designated worktree root (gitignored, #315).
- Job identity: commits authored `audit-loop <audit-loop@x19.local>` via per-invocation
  `git -c user.name=… -c user.email=…` (no global config changes).
- **Job branch is `audit/auto`.** `audit/fix` is a human/legacy branch (it holds merged
  human work and loop-era commits): the job never pushes to, deletes, or rewrites it.
- State lives outside the repo: `~/.pi/agent/audit-state.json`.
- Entry point preserved: `run_audit.py --once|--dry|--interval|--verbose`; adds
  `--doctor` (preflight report) and `--status` (state + last run summary).

## Approaches considered

1. **In-place with guards** (clean-tree check, filtered staging, no force-push).
   *Rejected:* the stash/reset/checkout pattern is the tool's current nature; guards
   reduce but don't eliminate the interference class, and a crash between stash-save
   and stash-pop strands user work — which is exactly what happened on 2026-12-05.
2. **Isolated worktree per cycle (chosen).** `git worktree add --detach
   .worktrees/audit-<ts> <base>`; all formatting/commits happen there; push
   `HEAD:refs/heads/audit/fix`; `git worktree remove` in `finally`. Main tree is
   read-only. Cost ≈ zero (shared object store); isolation is complete for
   index/HEAD/working-tree purposes.
3. **Full clone per cycle.** *Rejected:* re-clones the object store hourly (slow,
   disk-hungry) with no isolation benefit over worktrees for this tool.

## Design

### Cycle flow (`cycle.py` rewrite)

```
0. doctor()    verify git, clang-tidy, clang-format, gh + `gh auth status`;
               `git fetch origin master`. Any failure → notify(blocked:<tool>)
               + log + exit 1 (interval scheduler won't storm).
0.5 ci-check   if state.last_pr exists: query CI for state.last_pr.head_sha
               (gh pr checks / gh run list). Record green|red|none in state.
               red on a job head → set paused=true (gates step 5).
1. lock        flock(.worktrees/audit.lock, LOCK_EX|LOCK_NB); held → log + exit 0.
2. state       atomic load; corrupt → rename .corrupt-<ts>, fresh state,
               notify(state-corrupt).
3. prune       `git worktree prune`; remove stale .worktrees/audit-* dirs
               (recovery from a killed cycle).
4. analyze     main tree, READ-ONLY: collect files; clang-tidy → warnings,
               fingerprinted (sha1 of relpath + check + normalized message;
               line/column EXCLUDED — formatting shifts them);
               baseline tests (existing binaries, build-native) → status.
5. ownership   resolve branch/base state for audit/auto (audit/fix is never
               considered — see Constraints):
                 - paused (red CI on job head) → exit 0 (auto-resumes when CI
                   goes green or the PR merges/closes).
                 - origin/audit/auto absent, or PR merged/closed → delete the
                   job's own stale remote branch IF it exists and every commit
                   on it is job-authored (safe: job's own work, superseded);
                   base = origin/master, fresh push.
                 - open PR + all branch commits job-authored → base =
                   origin/audit/auto tip, append (normal push; no force).
                 - any non-job commit on origin/audit/auto → notify
                   (ownership-conflict) + exit 0 (hands off; branch untouched).
               Ensure WORKTREE_ROOT (.worktrees/) exists before worktree ops.
6. worktree    `git worktree add --detach .worktrees/audit-<ts> <base>`.
7. fix         clang-format -i on collected files INSIDE the worktree;
               `git status --porcelain` → modified set; keep only paths ⊆
               collected files (log any drops).
8. no-diff     modified set empty → remove worktree, update state
               (last_run, known warnings), exit 0 quietly. No PR churn.
9. commit+push stage exactly the modified paths (`git add -- <paths>`); re-verify
               `git diff --cached --name-only` ⊆ collected; commit as job author
               with cycle metadata (date, new/known warning counts, baseline test
               status); `git push origin HEAD:refs/heads/audit/fix` (NEVER force).
               Rejected (remote moved) → fetch once → re-run step 5 → retry once
               → else notify(push-conflict) + exit 1.
10. PR         open PR exists → `gh pr edit --body` (current report: new/known
               warnings, files, baseline tests, CI link, cycles-run count).
               Else `gh pr create --base master --head audit/fix --title
               "audit: automated clang-format fixes (N files)" --body …`.
               Record PR number + head sha in state; notify(pr-ready | pr-updated,
               deduped per (pr, head_sha)).
11. cleanup    finally: `git worktree remove --force .worktrees/audit-<ts>`
               (force only inside the job's own worktree dir); release lock;
               atomic state write.
```

Exit codes: `0` = healthy/quiet/hands-off/paused (expected states); `1` = blocked or
push-conflict (visible in launchd logs, no storm because scheduling is interval-based).

### Branch-ownership state machine (the heart of "smart")

The job uses **`audit/auto`** as its branch and treats it as **shared state it may only
append to**, and only after proving it owns every existing commit. `audit/fix` is never
read-modified-written: it holds merged human work (#314) and loop-era commits, and the
job must not rewrite or delete it under any circumstance.

| origin/audit/auto | open PR for audit/auto | decision |
|---|---|---|
| absent | – | fresh branch from origin/master |
| all commits job-authored | open | append new commit(s) on the tip, normal push |
| all commits job-authored | merged/closed | delete own stale remote branch (safe — job's own work), then fresh push from origin/master; only push if a diff exists |
| any non-job commit | any | **hands off** + notify(ownership-conflict); job never rewrites audit/auto |

Ownership test per commit: author email == `audit-loop@x19.local` OR sha ∈
`state.job_commits`. Merge commits on the branch are treated as non-job (hands off) —
conservative by design. Deleting own stale branch uses `git push origin :audit/auto`
only when the all-job-authored test passes; otherwise the fresh push is skipped and the
conflict is notified.

### State schema (`~/.pi/agent/audit-state.json`)

```json
{
  "version": 1,
  "last_run": "2026-12-05T15:00:00-08:00",
  "last_result": "ok | no-changes | blocked | hands-off | paused | push-conflict",
  "cycles_run": 42,
  "known_warnings": {
    "<fingerprint>": {"count": 3, "first_seen": "...", "last_seen": "...",
                       "file": "drivers/src/x.c", "check": "bugprone-..."}
  },
  "last_pr": {"number": 314, "url": "...", "head_sha": "...",
               "ci_seen": "green | red | none", "paused": false},
  "job_commits": ["<sha>", "..."],
  "notify_keys": {"<key>": "<last-notified iso>"}
}
```

Atomic write: temp file + `os.replace`. Corrupt load → `.corrupt-<ts>` backup + fresh
state + notify. `job_commits` capped at last 50 (author-email check is primary).

### Notifications (`notify.py`)

- Channel: `osascript -e 'display notification "<body>" with title "X19 Audit"'`
  (best-effort; failure logged, never fatal) + always logged to stdout/launchd log.
- Keys: `pr-ready`, `pr-updated:<pr>:<head_sha>`, `ci-red`, `ownership-conflict`,
  `blocked:<tool>`, `push-conflict`, `state-corrupt`.
- Cooldown: 24h per key; re-notify immediately if the key changes (e.g. new head_sha).

### Modules

| File | Change |
|---|---|
| `config.py` | add WORKTREE_ROOT, STATE_PATH, JOB_IDENTITY, NOTIFY_COOLDOWN_S; runtime tool resolution (`shutil.which` + fallbacks) |
| `git_utils.py` | rewrite: worktree_add/remove/prune, fetch, branch-ownership inspection (`git log origin/audit/fix ^origin/master`), stage_paths, commit_as_job, push_head_no_force. **Delete:** stash, reset-hard, delete-branch-in-main, force-push |
| `state.py` | new: atomic load/save, warning fingerprints, notify dedupe |
| `notify.py` | new: osascript + log, cooldown |
| `static_analysis.py` | clang-tidy report-only + fingerprinting; clang-format takes a root dir (worktree), never the main tree |
| `tests.py` | baseline run; missing `build-native` → `(None, "not built")`, not a failure |
| `github.py` | `gh()` hardened (missing binary/auth → None + reason, never raise); add `pr_edit_body`, `pr_ci_status(head_sha)`, `pr_open_for(branch)`; keep comment check (report-only) |
| `cycle.py` | orchestration above; cycle id on every log line; try/finally cleanup |
| `run_audit.py` | add `--doctor`, `--status`; keep existing flags |

### Self-test harness (how we verify the tool doesn't lie)

`tools/audit_selftest.py` — builds a scratch repo in a temp dir (bare repo as
`origin`), a stub `gh` script on PATH (records calls, returns canned JSON), and plants:

- (a) an unformatted source file inside the audit set,
- (b) untracked junk (`.pi-glla/x.json`, `build/z.o`),
- (c) a pre-existing **human** commit on `origin/audit/fix`,
- (d) uncommitted user WIP in the main tree.

Runs cycles and asserts:

1. Main tree porcelain + HEAD sha **identical** before/after; no new stash (A1).
2. Pushed commit contains only (a), formatted; never (b) (A2/A5).
3. Case (c) present → hands-off: no push, ownership-conflict notify recorded (A2).
4. Doctor failure (stub `gh` missing) → exit 1, blocked notify, zero git mutations.
5. Quiet cycle (already formatted) → no push, no PR call (G5).
6. Killed-cycle recovery: stale `.worktrees/audit-*` + lock held → next run prunes
   and proceeds (G7).

This is the regression net for anti-goals A1–A5 and must pass before the job is
reloaded.

### Migration / cleanup

- Reload the launchd job **only after** implementation + selftest green + user go-ahead
  (plist PATH fix already in place, job currently unloaded).
- `stash@{0}` (today's incident WIP, superseded by merged #314): user decides
  drop/keep; the job never touches stashes.
- `audit/fix` (local and remote) left completely alone — it holds the merged #314 work
  and loop-era commits. The job's branch is `audit/auto`; it pushes via refspec from a
  detached worktree and never checks any branch out in the main tree.

## What's left to the builder

Fingerprint normalization details, notification wording, retry timings, selftest stub
fidelity. (`flock` needs no stale-lock handling: the kernel releases it when the job
process dies; crash recovery is the worktree prune in step 3.) All remaining items are
local decisions; none change user-visible behavior.

## Verification (definition of done)

1. `tools/audit_selftest.py` passes all six assertions.
2. `run_audit.py --doctor` reports green on this machine.
3. One live `--dry` cycle: main tree porcelain identical before/after.
4. One live cycle against a scratch repo with a planted format diff: stub-`gh` PR
   create/edit calls correct, pushed commit scoped.
5. Job reloaded (user go-ahead); first hourly run logs cleanly; CI on any job PR is
   watched on the following cycle.