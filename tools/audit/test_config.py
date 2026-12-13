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


class TestAuditScope(unittest.TestCase):
    def test_every_audit_dir_resolves(self):
        """Each AUDIT_DIRS entry must match something real under the repo.

        A glob (nodes/*/Core/Src) must match >=1 dir; a literal path must
        exist. Catches typos like 'drivers/inc' (the real dir is
        'drivers/include') that would silently skip a whole subtree.
        """
        import glob
        for entry in config.AUDIT_DIRS:
            self.assertTrue(
                glob.glob(str(config.REPO_DIR / entry)),
                f"AUDIT_DIRS entry {entry!r} matches nothing "
                f"under {config.REPO_DIR}")