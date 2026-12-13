"""Persistent audit state: fingerprints, notify dedupe, PR/CI tracking.

State lives OUTSIDE the repo (~/.pi/agent/audit-state.json) so it survives
worktree teardown (spec G5). Writes are atomic; corrupt files are backed up
and renamed, never silently overwritten.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

import audit.config as config

STATE_VERSION = 1
JOB_COMMIT_CAP = 50
_FIELDS = ("version", "last_run", "last_result", "cycles_run",
           "known_warnings", "last_pr", "job_commits", "notify_keys")


@dataclass
class AuditState:
    version: int = 1
    last_run: str | None = None
    last_result: str | None = None
    cycles_run: int = 0
    # fingerprint -> {"count", "first_seen", "last_seen", "file", "check"}
    known_warnings: dict[str, dict] = field(default_factory=dict)
    # {"number", "url", "head_sha", "ci_seen", "paused"} or None
    last_pr: dict | None = None
    job_commits: list[str] = field(default_factory=list)  # newest first, max 50
    notify_keys: dict[str, str] = field(default_factory=dict)  # key -> iso


def to_dict(state: AuditState) -> dict:
    """Emit exactly the dataclass fields."""
    return {name: getattr(state, name) for name in _FIELDS}


def from_dict(d: dict) -> AuditState:
    """Tolerant reconstruction: unknown keys ignored, missing keys defaulted."""
    kwargs = {k: v for k, v in d.items() if k in _FIELDS}
    return AuditState(**kwargs)


def load_state(path: Path) -> tuple[AuditState, bool]:
    """Return (state, was_corrupt). Missing file -> fresh state, False.

    Corrupt/invalid JSON -> rename to *.corrupt-<ts>.json, return fresh + True.
    """
    try:
        raw = path.read_text()
    except FileNotFoundError:
        return AuditState(), False
    try:
        d = json.loads(raw)
        if not isinstance(d, dict):
            raise ValueError("state root is not a JSON object")
    except (json.JSONDecodeError, ValueError):
        ts = datetime.now().strftime("%Y%m%dT%H%M%S")
        try:
            os.replace(path, path.with_suffix(f".corrupt-{ts}.json"))
        except OSError:
            pass  # backup is best-effort; corrupt state is still reported
        return AuditState(), True
    return from_dict(d), False


def save_state(state: AuditState, path: Path) -> None:
    """Atomic: write path.with_suffix('.tmp') then os.replace; mkdir parents."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(to_dict(state), indent=2, sort_keys=True))
    os.replace(tmp, path)


def warning_fingerprint(relpath: str, check: str, message: str) -> str:
    """sha1 over file|check|normalized message.

    Normalization lowercases and collapses whitespace; line/col never enter,
    so the same warning on a different line keeps its identity (spec G5).
    """
    norm = re.sub(r"\s+", " ", message.lower()).strip()
    return hashlib.sha1(f"{relpath}|{check}|{norm}".encode()).hexdigest()


def should_notify(state: AuditState, key: str, now: datetime) -> bool:
    """True when key was never notified, or the cooldown has elapsed."""
    last = state.notify_keys.get(key)
    if last is None:
        return True
    return (now - datetime.fromisoformat(last)).total_seconds() >= config.NOTIFY_COOLDOWN_S


def mark_notified(state: AuditState, key: str, now: datetime) -> None:
    state.notify_keys[key] = now.isoformat()


def record_warning(state: AuditState, fp: str, file: str, check: str,
                   now: datetime) -> int:
    """Increment count and set last_seen; first_seen only when new.

    Returns the new count — 1 means first time seen (spec G5 memory).
    """
    iso = now.isoformat()
    entry = state.known_warnings.get(fp)
    if entry is None:
        state.known_warnings[fp] = {
            "count": 1,
            "first_seen": iso,
            "last_seen": iso,
            "file": file,
            "check": check,
        }
        return 1
    entry["count"] += 1
    entry["last_seen"] = iso
    entry["file"] = file
    entry["check"] = check
    return entry["count"]


def record_job_commit(state: AuditState, sha: str) -> None:
    """Insert at front (newest first), dedupe, cap at 50."""
    if sha in state.job_commits:
        state.job_commits.remove(sha)
    state.job_commits.insert(0, sha)
    del state.job_commits[JOB_COMMIT_CAP:]