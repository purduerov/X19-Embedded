"""Desktop notifications with per-key cooldown (spec G8, anti-goal A4).

Best-effort: a missing or failing osascript must never break the audit cycle.
Every attempt is also logged, so notifications survive on headless machines.
"""
from __future__ import annotations

import logging
import subprocess
from datetime import datetime

from audit.state import AuditState, mark_notified, should_notify

log = logging.getLogger(__name__)


def _esc(s: str) -> str:
    """Escape backslash then double-quote for an AppleScript string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def notify(key: str, title: str, body: str, state: AuditState, now: datetime,
           runner=subprocess.run) -> bool:
    """Send a deduped desktop notification; returns True if attempted.

    False when suppressed by cooldown. Never raises: a failed channel is
    logged and still marked, so we don't retry-spam.
    """
    if not should_notify(state, key, now):
        log.warning("[notify] suppressed (cooldown): %s", key)
        return False
    script = f'display notification "{_esc(body)}" with title "{_esc(title)}"'
    cmd = ["osascript", "-e", script]
    log.info("[notify] %s: %s", key, body)
    try:
        proc = runner(cmd, capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            log.warning("[notify] channel failed for %s: %s", key,
                        (proc.stderr or "").strip() or f"rc={proc.returncode}")
    except Exception as exc:  # best-effort channel: any failure is non-fatal
        log.warning("[notify] channel failed for %s: %s", key, exc)
    mark_notified(state, key, now)
    return True