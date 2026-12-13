import unittest
from datetime import datetime, timezone

from audit.notify import notify
from audit.state import AuditState

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


class FakeCP:
    def __init__(self, returncode, stdout="", stderr=""):
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


def recorder(calls):
    def run(cmd, **kw):
        calls.append(cmd)
        return FakeCP(0, "", "")
    return run


class TestNotify(unittest.TestCase):
    def setUp(self):
        self.state = AuditState()

    def test_sends_and_marks(self):
        calls = []
        def fake_runner(cmd, **kw):
            calls.append(cmd)
            return FakeCP(0, "", "")
        ok = notify("pr-ready", "X19 Audit", "PR ready", self.state, NOW, runner=fake_runner)
        self.assertTrue(ok); self.assertEqual(len(calls), 1)
        self.assertIn("display notification", calls[0][-1])
        self.assertIn("pr-ready", self.state.notify_keys)

    def test_cooldown_suppresses(self):
        calls = []
        notify("k", "t", "b", self.state, NOW, runner=recorder(calls))
        ok = notify("k", "t", "b", self.state, NOW, runner=recorder(calls))
        self.assertFalse(ok); self.assertEqual(len(calls), 1)

    def test_escaping(self):
        calls = []
        notify("k", "t", 'say "hi" \\ bye', self.state, NOW, runner=recorder(calls))
        arg = calls[0][-1]
        self.assertIn('\\"hi\\"', arg); self.assertIn("\\\\", arg)

    def test_runner_failure_not_fatal(self):
        def boom(cmd, **kw):
            raise FileNotFoundError("osascript")
        ok = notify("k", "t", "b", self.state, NOW, runner=boom)  # must not raise
        self.assertTrue(ok); self.assertIn("k", self.state.notify_keys)