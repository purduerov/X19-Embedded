"""Tests for the X19-Embedded agent harness, invariant linter, and lifecycle hooks."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestAgentHarness(unittest.TestCase):
    def setUp(self) -> None:
        # Each hook derives the project root from its own file. Run copies so
        # formatting, session logs and pending findings cannot touch live edits.
        temp = tempfile.TemporaryDirectory(prefix="x19-hook-test-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.source = self.root / "shared" / "src"
        self.source.mkdir(parents=True)
        for pattern in (
            ".agents/hooks/*.py", ".clang-format", "docs/lessons.md",
            "tools/__init__.py", "tools/rov_cli/*.py", "tools/check_invariants.py",
            "tools/check_layers.py", "tools/check_prereqs.py",
        ):
            for original in REPO_ROOT.glob(pattern):
                target = self.root / original.relative_to(REPO_ROOT)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(original, target)

    def _run_hook(self, script_name: str, payload: dict) -> dict:
        agents = self.root / ".agents"
        res = subprocess.run(
            [sys.executable, "-I", str(agents / "hooks" / script_name)],
            cwd=agents,
            input=json.dumps(payload),
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(res.returncode, 0, msg=f"{script_name}: {res.stderr}")
        return json.loads(res.stdout.strip())

    def test_session_start_injects_context_and_lessons(self) -> None:
        out = self._run_hook("session_start.py", {"conversationId": "test-conv-1"})
        msg = out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("X19 Harness Active", msg)
        self.assertNotIn("dirty_files", msg)
        self.assertIn("Recent lessons (docs/lessons.md):", msg)
        self.assertIn("L-00", msg)

    def test_post_edit_to_pre_invocation_roundtrip_on_violation(self) -> None:
        bad_c = self.source / "_tmp_harness_bad.c"
        bad_c.write_text("void tmp_fn(void) { void *p = malloc(8); free(p); }\n", encoding="utf-8")
        post_out = self._run_hook(
            "post_edit.py",
            {
                "conversationId": "test-conv-viol",
                "toolCall": {"name": "write_file", "args": {"Path": str(bad_c)}},
            },
        )
        self.assertEqual(post_out, {})

        pre_out = self._run_hook("pre_invocation.py", {"conversationId": "test-conv-viol"})
        msg = pre_out["injectSteps"][0]["systemMessage"]["systemMessage"]
        self.assertIn("no-dynamic-alloc", msg)

        # Second invocation should be clean because pending_lint.json was consumed
        pre_out_2 = self._run_hook("pre_invocation.py", {"conversationId": "test-conv-viol"})
        self.assertEqual(pre_out_2, {})

    def test_on_stop_blocks_on_lint_then_prompts_once_then_logs(self) -> None:
        conv_id = "test-conv-stop"
        bad_c = self.source / "_tmp_harness_stop.c"
        other_c = self.source / "_tmp_harness_stop2.c"
        third_c = self.source / "_tmp_harness_stop3.c"
        bad_c.write_text("void tmp_stop(void) { void *p = malloc(4); }\n", encoding="utf-8")
        self._run_hook(
            "post_edit.py",
            {
                "conversationId": conv_id,
                "toolCall": {"name": "write_file", "args": {"Path": str(bad_c)}},
            },
        )
        # 1. Stop should block because of malloc violation
        stop_1 = self._run_hook(
            "on_stop.py",
            {
                "conversationId": conv_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": False,
            },
        )
        self.assertEqual(stop_1.get("decision"), "continue")
        self.assertIn("no-dynamic-alloc", stop_1.get("reason", ""))

        # 2. Fix file and add 2 more source files (3 total) to verify multi-file capture prompt
        bad_c.write_text("void tmp_stop(void) {}\n", encoding="utf-8")
        other_c.write_text("void tmp_stop2(void) {}\n", encoding="utf-8")
        third_c.write_text("void tmp_stop3(void) {}\n", encoding="utf-8")
        for extra in (other_c, third_c):
            self._run_hook(
                "post_edit.py",
                {
                    "conversationId": conv_id,
                    "toolCall": {"name": "write_file", "args": {"Path": str(extra)}},
                },
            )
        stop_2 = self._run_hook(
            "on_stop.py",
            {
                "conversationId": conv_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": False,
            },
        )
        self.assertEqual(stop_2.get("decision"), "continue")
        self.assertIn("Knowledge Capture Check", stop_2.get("reason", ""))

        # 3. With continuationActive=True, Stop must allow termination and log metrics
        stop_3 = self._run_hook(
            "on_stop.py",
            {
                "conversationId": conv_id,
                "terminationReason": "NO_TOOL_CALL",
                "fullyIdle": True,
                "continuationActive": True,
            },
        )
        self.assertEqual(stop_3, {})
        log_text = (self.root / ".agents" / "state" / "session_log.jsonl").read_text(encoding="utf-8")
        self.assertIn(conv_id, log_text)
        self.assertIn('"lintCatches": 1', log_text)
        self.assertIn('"capturePrompted": true', log_text)

    def test_pre_tool_use_protects_guardrails_and_destructive_commands(self) -> None:
        # Protected guardrail file -> force_ask
        res1 = self._run_hook(
            "pre_tool_use.py",
            {
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": str(self.root / ".agents" / "hooks.json")},
                }
            },
        )
        self.assertEqual(res1.get("decision"), "force_ask")

        res2 = self._run_hook(
            "pre_tool_use.py",
            {
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": str(self.root / "tools" / "check_invariants.py")},
                }
            },
        )
        self.assertEqual(res2.get("decision"), "force_ask")

        # Destructive shell command -> force_ask
        res3 = self._run_hook(
            "pre_tool_use.py",
            {
                "toolCall": {
                    "name": "run_command",
                    "args": {"CommandLine": "git reset --hard HEAD~1"},
                }
            },
        )
        self.assertEqual(res3.get("decision"), "force_ask")

        # Normal file edit & command -> allow
        res4 = self._run_hook(
            "pre_tool_use.py",
            {
                "toolCall": {
                    "name": "edit_file",
                    "args": {"Path": str(self.source / "can.c")},
                }
            },
        )
        self.assertEqual(res4.get("decision"), "allow")

    def test_post_edit_auto_formats_c_source_when_clang_format_available(self) -> None:
        with patch.object(sys, "path", [str(REPO_ROOT), *sys.path]):
            from tools.rov_cli.format import find_clang_format

        if not find_clang_format():
            self.skipTest("clang-format not installed")

        tmp_c = self.source / "_tmp_harness_fmt.c"
        tmp_c.write_text("void   tmp_fmt(  void  ){return;}\n", encoding="utf-8")
        self._run_hook(
            "post_edit.py",
            {
                "conversationId": "test-conv-fmt",
                "toolCall": {"name": "write_file", "args": {"Path": str(tmp_c)}},
            },
        )
        formatted = tmp_c.read_text(encoding="utf-8")
        self.assertIn("void tmp_fmt(void)", formatted)

    def test_repo_map_is_up_to_date(self) -> None:
        res = subprocess.run(
            [sys.executable, str(REPO_ROOT / "tools" / "gen_repo_map.py"), "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=10,
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)


if __name__ == "__main__":
    unittest.main()
