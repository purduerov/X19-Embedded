"""Offline task context works in a checkout or an exported source tree."""

import io
import os
import shlex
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

    def test_handoff_and_pr_number_take_precedence_over_the_soak_seed(self):
        for query in ("handoff", "341", "#341", "PR #341", "https://github.com/purduerov/X19-Embedded/pull/341"):
            with self.subTest(query=query):
                result = self.render(context.REPO_ROOT, query)
                self.assertIn("PR #341", result)
                self.assertIn("docs/github-issue-review.md:", result)
                self.assertIn("Where to resume", result)
                self.assertIn("Fresh PC", result)
                self.assertIn("Read before connecting hardware", result)
                self.assertIn("test --suite burnin", result)
                self.assertIn("board readiness gaps", result)
                self.assertIn("test --target --compact\n", result)
                self.assertEqual(result.count(" verification\n"), 1)
                self.assertNotIn("--python-sil soak", result)
                self.assertLessEqual(len(result.splitlines()), 22)

    def test_reviewed_issue_uses_the_exact_row_and_identifies_historical_status(self):
        for query in ("174", "#174", "issue 174", "issue #174", "https://github.com/purduerov/X19-Embedded/issues/174"):
            with self.subTest(query=query):
                result = self.render(context.REPO_ROOT, query)
                self.assertIn("Archived report #174", result)
                self.assertIn("Partial work", result)
                self.assertIn("#87", result)
                self.assertIn("Node 3 consumes stop traffic", result)
                self.assertNotIn("imu_attitude", result)
                self.assertNotIn("--suite driver", result)
                self.assertLessEqual(len(result.splitlines()), 22)
        self.assertIn("f2a1fb4", self.render(context.REPO_ROOT, "#329"))
        timing = self.render(context.REPO_ROOT, "#322")
        self.assertIn("Open at review", timing)
        self.assertIn("Later note", timing)
        self.assertIn("can timing", timing)
        self.assertIn("Later note", self.render(context.REPO_ROOT, "#342"))

    def test_explicit_pr_and_issue_lookups_do_not_cross_indexes_or_run_a_source_scan(self):
        with patch.object(context, "_lookup", side_effect=AssertionError("full source scan")):
            self.assertIn("No local handoff for PR #174", self.render(context.REPO_ROOT, "PR #174"))
            self.assertIn("No archived report #341", self.render(context.REPO_ROOT, "issue 341"))
            with tempfile.TemporaryDirectory() as tmp:
                self.assertIn("Cannot read the local handoff", self.render(Path(tmp), "handoff"))

    def test_review_lookup_is_offline_and_does_not_match_substrings_or_unrelated_links(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(
            subprocess, "run", side_effect=AssertionError("external query")
        ):
            root = Path(tmp)
            review = root / "docs/github-issue-review.md"
            review.parent.mkdir()
            review.write_text(
                "# Handoff\n\n### Partial work\n"
                "| [#174](https://github.com/purduerov/X19-Embedded/issues/174) | Original finding |\n"
                "| [#17](https://github.com/another/team/issues/17) | Other project |\n"
                "| [#17](https://github.com/purduerov/X19-Embedded/issues/18) | Label mismatch |\n"
                "| [#20](https://github.com/purduerov/X19-Embedded/issues/20) | Mentions #17 |\n",
                encoding="utf-8",
            )
            with patch.object(context, "_lookup", side_effect=AssertionError("full source scan")):
                result = self.render(root, "#174")
                self.assertIn("docs/github-issue-review.md:4", result)
                self.assertIn("Original finding", result)
                missing = self.render(root, "#17")
                self.assertIn("No archived report", missing)
                self.assertNotIn("Original finding", missing)
                self.assertNotIn("Other project", missing)
                self.assertNotIn("Label mismatch", missing)
            # Preserve literal number searches outside the issue index.
            (root / "docs/topic.md").write_text("parameter 98765\n", encoding="utf-8")
            self.assertIn("docs/topic.md:1", self.render(root, "98765"))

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

    def test_show_checkout_before_suggesting_local_commands_from_elsewhere(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "person's worktree"
            root.mkdir()
            result = self.render(root)
            local = result.splitlines()[-3]
            if os.name == "nt":
                self.assertEqual(local, "Set-Location -LiteralPath '" + str(root).replace("'", "''") + "'")
            else:
                self.assertEqual(shlex.split(local), ["cd", str(root)])

    def test_exact_node_and_suite_names_take_priority_over_incidental_hits(self):
        for topic, selector in [("Safety", "--suite safety"), ("power_slab", "--node power_slab"),
                                ("control_board", "--node control_board")]:
            with self.subTest(topic=topic):
                self.assertIn(f"test {selector} --compact", self.render(context.REPO_ROOT, topic))

    def test_prerequisites_use_offline_checks(self):
        for topic in ("check", "prerequisites", "toolchain"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn("tools/check_prereqs.py", info)
                self.assertIn("check --host-only --compact", info)
                self.assertIn("check --build-only --compact", info)

    def test_heartbeat_topics_point_to_the_suite_that_exercises_the_watchdog(self):
        for topic in ("heartbeat", "watchdog", "rov_safety", "rov_safety_feed_heartbeat",
                      "ROV_HEARTBEAT_TIMEOUT_MS"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn("shared/src/rov_safety.c", info)
                self.assertIn("tests/test_safety.c", info)
                self.assertIn("test --suite safety --compact", info)
                self.assertNotIn("test --suite bsp", info)

    def test_offline_topics_identify_the_tool_and_its_tests(self):
        for topic, source, command, tests in (
            ("can_timing", "tools/rov_can/timing.py", "can timing", "test_can_timing"),
            ("readiness", "tests/hardware/check_readiness.py", "test --target --compact", "test_readiness_report"),
            ("python-sil", "tools/rov_cli/sil_tests.py", "test --python-sil all --compact", "test_rov_sil"),
            ("loopback", "tools/rov_cli/sil_tests.py", "test --python-sil loopback --compact", "test_rov_sil"),
            ("rtt", "tools/rov_cli/rtt.py", "test --suite shared --compact", "test_rov_monitor"),
        ):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn(source, info)
                self.assertIn(command, info)
                self.assertIn("-m unittest tests." + tests, info)
                self.assertNotIn("--interface", info)
                self.assertLessEqual(len(info.splitlines()), 22)

    def test_c542_aliases_find_the_standalone_platform_and_both_host_checks(self):
        for topic in ("C542", "STM32C542CCT6", "stm32c5_mx2"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn("boards/stm32c5_mx2/platform/platform_bsp.c", info)
                self.assertIn("tests/hardware/test_c542_outputs.c", info)
                self.assertIn("tests/hardware/test_c542_startup.c", info)
                self.assertIn("docs/c542-recovery.md", info)
                self.assertIn('test -R "c542_outputs|target_startup_node2" --compact', info)
                self.assertNotIn("test --suite shared", info)
                self.assertLessEqual(len(info.splitlines()), 22)

    def test_image_checks_are_offline_and_find_the_owning_sources(self):
        for topic in ("bootloader", "can_flash", "prepare_image", "firmware_image"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn("bootloader/tools/", info)
                self.assertIn("-m unittest tests.test_can_flash tests.test_firmware_image", info)
                self.assertNotIn("--interface", info)
                self.assertNotIn("test --suite shared", info)
                if topic == "bootloader":
                    self.assertIn("bootloader/README.md", info)
                    self.assertIn("bootloader/tools/firmware_image.py", info)
                    self.assertIn("bootloader/tools/can_flash.py", info)

    def test_python_codec_lookup_includes_source_and_test_without_copied_code(self):
        info = self.render(context.REPO_ROOT, "valid_solenoid_mask")
        self.assertIn("tools/rov_can/protocol.py:", info)
        self.assertIn("tests/sil_stimulus/", info)
        self.assertNotIn("def valid_solenoid_mask", info)

    def test_tool_topics_suggest_their_offline_tests(self):
        info = self.render(context.REPO_ROOT, "tools")
        self.assertIn("tools/rov_cli/python_tests.py", info)
        self.assertIn("test --tools --compact", info)
        for topic in ("size", "stack", "context", "build", "lint"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                module = "size" if topic == "stack" else topic
                self.assertIn(f"-m unittest tests.test_rov_{module}", info)
                self.assertNotIn("test --suite shared", info)

    def test_compact_and_simulator_helpers_find_the_implementation(self):
        for topic, source, command in (
            ("compact", "tools/rov_cli/config.py:", "test --tools -k CompactOutputTests"),
            ("sil_vehicle_step_all", "tests/harness/sil_vehicle.c:", 'test -R "^test_sil_(vehicle|burnin)$"'),
            ("mock_bsp_get_solenoid_history", "tests/mocks/mock_bsp.c:", 'test -R "^test_node2_control_board$"'),
        ):
            with self.subTest(topic=topic):
                result = self.render(context.REPO_ROOT, topic)
                self.assertIn(source, result)
                self.assertIn(command + " --compact", result)

    def test_test_names_suggest_a_registered_case_or_its_owning_program(self):
        for topic, command in (
            ("TEST_BURNIN_DRIVE_AND_STOP", "-k test_burnin_drive_and_stop"),
            ("test_sil_burnin", '-R "^test_sil_burnin$"'),
            ("test_g474_passive", '-R "^test_g474_passive$"'),
            ("test_g474_outputs", '-R "^test_g474_outputs$"'),
            ("test_suite_manifest", '-R "^test_suite_manifest$"'),
            ("test_valve_writes_wait_for_the_receive_batch", '-R "^test_node2_control_board$"'),
            ("test_compensation", '-R "^(test_driver_bme280|test_driver_ms5837)$"'),
            ("test_rov_build", "--tools -k test_rov_build"),
            ("test_compact_retains_diagnostics_buried_in_long_logs",
             "--tools -k test_compact_retains_diagnostics_buried_in_long_logs"),
            ("test_invalid_duration_does_not_start_a_simulator",
             "--python-sil soak -k test_invalid_duration_does_not_start_a_simulator"),
        ):
            with self.subTest(topic=topic):
                result = self.render(context.REPO_ROOT, topic)
                self.assertIn(f"test {command} --compact", result)

    def test_a_mention_is_not_a_registered_case_or_a_safe_selector(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            (root / "tests" / "test_unregistered.c").write_text(
                "/* ROV_RUN_TEST(test_something); */\nvoid test_unknown(void) {}\n", encoding="utf-8")
            for topic in ("test_something", "test_unknown", "test_unregistered", "test_input && touch example"):
                with self.subTest(topic=topic):
                    result = self.render(root, topic)
                    self.assertIn("test --compact", result)
                    self.assertNotIn("touch example", result)

    def test_simulator_topics_find_the_owner_and_focused_python_suite(self):
        cases = (
            ("dashboard", "tests/sil_dashboard/dashboard_app.py", "dashboard"),
            ("SilDashboardClient", "tests/sil_dashboard/sil_dashboard_client.py:", "dashboard"),
            ("ThrusterCommand", "tools/rov_can/protocol.py:", "protocol"),
            ("valid_solenoid_mask", "tools/rov_can/protocol.py:", "protocol"),
            ("can_stimulus", "tools/can_stimulus.py", "stimulus"),
            ("soak", "tests/sil_stimulus/soak.py", "soak"),
            ("hil_tester", "tools/hil_tester.py", "hil"),
            ("sil_bridge_server", "tests/sil_bridge_server.c", "all"),
        )
        for topic, owner, group in cases:
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn(owner, info)
                self.assertIn(f"test --python-sil {group} --compact", info)
                self.assertNotIn(" --interface ", info)
                self.assertLessEqual(len(info.splitlines()), 22)

    def test_gateway_has_both_the_offline_mixer_and_private_transport_checks(self):
        info = self.render(context.REPO_ROOT, "pi_gateway")
        self.assertIn("tools/pi_gateway/main.cpp", info)
        self.assertIn("test --suite gateway --compact", info)
        self.assertIn("test --python-sil gateway --compact", info)
        for topic in ("SilTcpTransport", "SocketCanTransport"):
            with self.subTest(topic=topic):
                info = self.render(context.REPO_ROOT, topic)
                self.assertIn("tools/pi_gateway/transport.cpp", info)
                self.assertIn("tools/rov_can/transport.py", info)
                self.assertIn("test --python-sil gateway --compact", info)
                self.assertIn("tests.test_can_timing.TestTransportSelection", info)

    def test_bridge_lists_local_and_multi_repo_checks_separately(self):
        info = self.render(context.REPO_ROOT, "PiCoreSilBridge")
        self.assertIn("tests/sil_companion_bridge/pi_core_sil_bridge.py:", info)
        self.assertIn("test --python-sil bridge --compact", info)
        self.assertIn("test --python-sil companion --compact", info)
        self.assertIn("X19-Core", info)
        self.assertLessEqual(len(info.splitlines()), 22)

    def test_an_exact_python_definition_beats_earlier_imports_and_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("a", "b", "c", "d"):
                path = root / "tools" / f"{name}.py"
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text("from elsewhere import choose_valve\n", encoding="utf-8")
            owner = root / "tools/rov_can/protocol.py"
            owner.parent.mkdir(parents=True)
            owner.write_text("# choose_valve\ndef choose_valve(mask):\n    pass\n", encoding="utf-8")
            self.assertIn("tools/rov_can/protocol.py:2", self.render(root, "choose_valve"))

    def test_c_definitions_beat_comments_declarations_and_earlier_calls(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "drivers/src"
            folder.mkdir(parents=True)
            for name in ("a", "b", "c", "d"):
                (folder / f"{name}.c").write_text(
                    "int read_probe(void) {\n    return probe_sample();\n}\n", encoding="utf-8"
                )
            (folder / "probe.c").write_text(
                "/* probe_sample */\nstatic int probe_sample(void);\nstatic int probe_sample(void) {\n"
                "    return decode_sample(1);\n}\n", encoding="utf-8",
            )
            (folder / "bits.h").write_text(
                "/* decode_sample */\nstatic inline int decode_sample(int x) { return x; }\n", encoding="utf-8",
            )
            self.assertIn("drivers/src/probe.c:3", self.render(root, "probe_sample"))
            self.assertIn("drivers/src/bits.h:2", self.render(root, "decode_sample"))

    def test_node_lookup_finds_private_sequence_code_and_the_node_test(self):
        for topic, node, stem in (
            ("node1_app_init", "node1_pi_shield", "app"),
            ("node2_app_step", "node2_control_board", "app"),
            ("power_sequence_on_healthy_sample", "node3_power_slab", "power_sequence"),
        ):
            with self.subTest(topic=topic):
                result = self.render(context.REPO_ROOT, topic)
                self.assertIn(f"nodes/{node}/Core/Inc/{stem}.h:", result)
                self.assertIn(f"nodes/{node}/Core/Src/{stem}.c:", result)
                self.assertIn(f"test --node {node.split('_', 1)[1]} --compact", result)

    def test_node_lookup_picks_up_new_handwritten_files_but_excludes_cubemx(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for filename in ("Inc/probe.h", "Src/probe.c", "Src/main.c", "Inc/main.h",
                             "Src/stm32g4xx_it.c", "Src/system_stm32g4xx.c", "Src/gpio.c"):
                path = root / "nodes/node3_power_slab/Core" / filename
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("void probe_state(void)" + (";" if path.suffix == ".h" else " {}"),
                                encoding="utf-8")
            result = self.render(root, "probe_state")
            self.assertIn("Inc/probe.h:1", result)
            self.assertIn("Src/probe.c:1", result)
            self.assertEqual(result.count("nodes/node3_power_slab/Core/"), 2, result)
            self.assertIn("test --node power_slab --compact", result)

    def test_firmware_topics_point_to_focused_offline_checks(self):
        for topic, location, selection in (
            ("DShot", "drivers/src/dshot.c:", '-R "^test_driver_dshot$"'),
            ("ina237_read_power", "drivers/src/ina237.c:", '-R "^test_driver_ina237$"'),
            ("decode_signed_field", "drivers/src/register_decode.h:", "--suite driver"),
            ("pmbus_read_word", "drivers/src/pmbus_read.h:", "--suite driver"),
            ("spin_step", "sandbox/spin_guard.h:", "--suite safety"),
        ):
            with self.subTest(topic=topic):
                result = self.render(context.REPO_ROOT, topic)
                self.assertIn(location, result)
                self.assertIn(f"test {selection} --compact", result)
                self.assertNotIn("  tests/test_rov_context.py:", result)
                self.assertLessEqual(len(result.splitlines()), 22)
