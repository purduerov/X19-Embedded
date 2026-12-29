"""Offline task context works in a checkout or an exported source tree."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.rov_cli import cli, context


class ContextTests(unittest.TestCase):
    def render(self, root, topic=""):
        with patch.object(context, "REPO_ROOT", root), patch.object(
            sys, "argv", ["rov", "context", *([topic] if topic else [])]
        ), patch.object(sys, "stdout", new_callable=io.StringIO) as out:
            cli.main()
        return out.getvalue()

    def test_live_source_lookup_works_without_git_or_generated_map(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ["drivers/include/foo.h", "drivers/src/foo.c", "tests/drivers/test_foo.c", "docs/example.md"]:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("first line\nvoid foo_read(void);\n", encoding="utf-8")
            with patch.object(subprocess, "run", side_effect=AssertionError("unexpected subprocess")):
                result = self.render(root, "FOO_read")
            self.assertIn("Git state unavailable", result)
            self.assertIn("drivers/include/foo.h:2", result)
            self.assertIn("drivers/src/foo.c:2", result)
            self.assertIn("tests/drivers/test_foo.c:2", result)
            self.assertIn("docs/example.md:2", result)
            self.assertIn("test --suite driver --compact", result)

    def test_status_is_local_bounded_and_includes_untracked_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(["git", *args], cwd=root, text=True).strip()
            git("init", "-q", "-b", "context-branch")
            git("-c", "user.name=Test", "-c", "user.email=test@example.org", "-c", "commit.gpgsign=false",
                "commit", "--allow-empty", "-qm", "local")
            for i in range(35):
                (root / f"item{i}.txt").write_text("private content", encoding="utf-8")
            before = git("status", "--short")
            result = self.render(root)
            self.assertIn("context-branch", result)
            self.assertIn(git("rev-parse", "--short", "HEAD"), result)
            self.assertIn("?? item0.txt", result)
            self.assertIn("29 more", result)
            self.assertNotIn("private content", result)
            self.assertEqual(git("status", "--short"), before)
            self.assertLess(len(result), 1800)

    def test_search_is_literal_and_skips_generated_or_vendor_trees(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "boards/board/Drivers").mkdir(parents=True)
            (root / "boards/board/Drivers/hal.c").write_text(".*", encoding="utf-8")
            result = self.render(root, ".*")
            self.assertIn("No matches", result)
            self.assertNotIn("hal.c", result)
            self.assertIn("test --compact", result)

    def test_real_checkout_keeps_safety_and_test_guidance_short(self):
        for topic in ["G474", "bsp_dshot_init", "CAN", ""]:
            with self.subTest(topic=topic):
                result = self.render(context.REPO_ROOT, topic)
                self.assertIn("12 V", result)
                self.assertIn("G474", result)
                self.assertIn("lint --format-check --compact", result)
                launcher = r".\rov.bat" if os.name == "nt" else "./rov"
                self.assertIn(f"{launcher} test ", result)
                self.assertIn(f"{launcher} lint ", result)
                self.assertLessEqual(len(result.splitlines()), 22)
                self.assertLess(len(result), 2200)
                if topic == "bsp_dshot_init":
                    self.assertIn("shared/include/bsp_actuator.h:", result)
                    self.assertIn("nodes/node2_control_board/Core/Src/app.c:", result)
                    self.assertIn("tests/hardware/test_g474_passive.c:", result)
                    self.assertIn("test --suite bsp --compact", result)
                if topic == "G474":
                    self.assertIn("test --suite bsp --compact", result)
                if topic == "CAN":
                    self.assertIn("shared/include/can_interface.h", result)
                    self.assertIn("test --suite shared --compact", result)

    def test_exact_node_and_suite_names_take_priority_over_incidental_hits(self):
        for topic, selector in [("Safety", "--suite safety"), ("power_slab", "--node power_slab"),
                                ("control_board", "--node control_board")]:
            with self.subTest(topic=topic):
                self.assertIn(f"test {selector} --compact", self.render(context.REPO_ROOT, topic))
