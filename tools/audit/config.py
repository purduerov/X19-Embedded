"""Constants and paths for the audit loop."""
import os
import shutil
from pathlib import Path

REPO_DIR = Path(__file__).resolve().parents[2]
CHECKS = ["Cross-Compile STM32 Firmware & Check Formatting"]
# Audit scope: source and headers only, excluding build artifacts, tooling, and vendor directories.
# This prevents the bot from modifying generated code (build-native/) or CI workflows
# that are outside the intended scope.
AUDIT_DIRS = ["drivers/inc", "drivers/src", "nodes/*/Core/Src", "nodes/*/Core/Inc", "boards/*/platform", "boards/*/config", "tests"]
EXCLUDE_PATTERNS = ["*.pb-c.c", "*.pb.c", "*.pb-g.c", "*.pb-h.c", "main.c", "FreeRTOS*", "cmsis*", "system_*", "stm32xx_hal_*", "lvgl*", "build*", "*.log", "*.d", ".cache/**", "tests/sil_stimulus/**", "tests/sil_das/**"]
INCLUDE_FLAGS = ["-warnings-as-errors=*", "--warnings-as-errors=*", "--checks=-*,clang-diagnostic-*"]

# Unit/SIL test binaries the cycle runs to verify fixes (spec G4). The build
# tree is outside the audit scope — the bot reads but never edits it.
TEST_DIR = REPO_DIR / "build-native" / "tests"

# Worktree isolation: every cycle runs in a throwaway worktree under here
# (spec G1/G7); the lock serializes concurrent runs.
WORKTREE_ROOT = REPO_DIR / ".worktrees"
LOCK_PATH = WORKTREE_ROOT / "audit.lock"

# Persistent state (fingerprints, notify dedupe, PR/CI tracking) lives outside
# the repo so it survives worktree teardown (spec G5).
STATE_PATH = Path.home() / ".pi" / "agent" / "audit-state.json"

# Branch ownership (spec G3): the job only ever pushes JOB_BRANCH;
# HANDS_OFF_BRANCH belongs to humans.
JOB_BRANCH = "audit/auto"
HANDS_OFF_BRANCH = "audit/fix"
JOB_NAME = "audit-loop"
JOB_EMAIL = "audit-loop@x19.local"

NOTIFY_COOLDOWN_S = 86400

# launchd runs with a minimal PATH; fall back to known Homebrew locations
# when a tool is not on PATH (spec G6).
TOOL_FALLBACKS = {
    "clang-tidy": "/opt/homebrew/opt/llvm/bin/clang-tidy",
    "clang-format": "/opt/homebrew/opt/llvm/bin/clang-format",
    "gh": "/opt/homebrew/bin/gh",
    "git": "/usr/bin/git",
}


def resolve_tool(name: str) -> str | None:
    """Return an executable path for `name`, or None.

    Checks PATH first (shutil.which), then TOOL_FALLBACKS. Unknown names
    resolve to None.
    """
    found = shutil.which(name)
    if found:
        return found
    fallback = TOOL_FALLBACKS.get(name)
    if fallback is None:
        return None
    if Path(fallback).exists() and os.access(fallback, os.X_OK):
        return fallback
    return None


def resolve_tools() -> dict[str, str | None]:
    """Resolve every tool the cycle needs, keyed by tool name."""
    return {name: resolve_tool(name)
            for name in ("git", "clang-tidy", "clang-format", "gh")}