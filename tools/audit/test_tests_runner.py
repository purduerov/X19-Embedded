import tempfile
import unittest
from pathlib import Path
from unittest import mock

from audit import config
from audit.tests import run_tests


def write_exec(path: Path, content: str) -> None:
    path.write_text(content)
    path.chmod(0o755)


class TestRunTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.addCleanup(self._tmp.cleanup)

    def test_missing_dir_is_none_not_false(self):
        with mock.patch.object(config, "TEST_DIR", self.tmp / "nope"):
            passed, results = run_tests()
        self.assertIsNone(passed)
        self.assertEqual(results, ["not built"])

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
        self.assertIsNone(passed)
        self.assertEqual(results, ["no binaries"])