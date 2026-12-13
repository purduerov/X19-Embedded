import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from audit.state import (
    AuditState,
    from_dict,
    load_state,
    mark_notified,
    record_job_commit,
    record_warning,
    save_state,
    should_notify,
    warning_fingerprint,
)

NOW = datetime(2026, 12, 5, 12, 0, 0, tzinfo=timezone.utc)


class _TmpDirMixin:
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)
        self.p = self.tmp / "state.json"


class TestStatePersistence(_TmpDirMixin, unittest.TestCase):
    def test_roundtrip(self):
        s = AuditState(); s.cycles_run = 3; record_warning(s, "fp", "a.c", "check-x", NOW)
        save_state(s, self.p); s2, corrupt = load_state(self.p)
        self.assertFalse(corrupt); self.assertEqual(s2.cycles_run, 3)
        self.assertEqual(s2.known_warnings["fp"]["count"], 1)

    def test_load_missing_fresh(self):
        s, corrupt = load_state(self.tmp / "nope.json")
        self.assertFalse(corrupt); self.assertEqual((s.version, s.cycles_run), (1, 0))

    def test_load_corrupt_backs_up(self):
        self.p.write_text("{not json"); s, corrupt = load_state(self.p)
        self.assertTrue(corrupt); self.assertEqual(s.cycles_run, 0)
        self.assertTrue(list(self.tmp.glob("*.corrupt-*.json")))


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

    def test_from_dict_tolerant(self):
        s = from_dict({"cycles_run": 7, "bogus_key": 1, "last_pr": None})
        self.assertEqual(s.cycles_run, 7)
        self.assertEqual(s.version, 1)
        self.assertIsNone(s.last_pr)
        self.assertEqual(s.known_warnings, {})