"""Verify firmware selection without running a programmer or touching build caches."""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.rov_cli import build, cli, config, flash


class FirmwareSelectionTests(unittest.TestCase):
    def test_discovered_alias_and_folder_use_same_real_target(self):
        cfg = config.load_config()
        node = cfg["nodes"]["control_board"]
        for key in ("zz", "zz_can"):
            self.assertEqual(node[f"target_{key}"], "zz_can_node2_control_board.elf")
            self.assertEqual(
                node[f"binary_{key}"],
                "build/arm-m4-debug/boards/zz_can/zz_can_node2_control_board.elf",
            )
        self.assertEqual(node["binary_g474_nucleo"], node["binary_g474"])
        self.assertEqual(cfg["nodes"]["sandbox"]["target_zz"], "zz_can_sandbox.elf")

    def test_missing_binary_cannot_select_unrelated_elf(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "REPO_ROOT", Path(tmp)), patch.object(
            build, "run_cmd"
        ):
            tree = Path(tmp) / "build/arm-m4-debug"
            tree.mkdir(parents=True)
            (tree / "wrong.elf").touch()
            with self.assertRaisesRegex(SystemExit, "g474_node2_control_board.elf"):
                build.build_target("control_board", "g474")
            expected = tree / "boards/g474_nucleo/g474_node2_control_board.elf"
            expected.parent.mkdir(parents=True)
            expected.touch()
            self.assertEqual(Path(build.build_target("control_board", "g474")), expected)

    def test_release_routes_to_its_own_tree_and_rejects_a_debug_only_preset(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "REPO_ROOT", Path(tmp)), patch.object(
            build, "run_cmd"
        ) as run:
            tree = Path(tmp) / "build/arm-m4-release"
            expected = tree / "boards/g474_nucleo/g474_node2_control_board.elf"
            expected.parent.mkdir(parents=True)
            expected.touch()
            self.assertEqual(Path(build.build_target("control_board", "g474", "release")), expected)
            self.assertEqual(run.call_args_list[0].args[0], ["cmake", "--preset", "arm-m4-release"])
            self.assertIn(str(tree), run.call_args_list[1].args[0])
            run.reset_mock()
            with self.assertRaisesRegex(SystemExit, "No release preset"):
                build.build_target("control_board", "stm32c5_mx2", "release")
            run.assert_not_called()

    def test_cubemx2_is_only_configured_for_control_board(self):
        cfg = config.load_config()
        self.assertEqual(config.resolve_target(None, "stm32c5_mx2", cfg)[0], "control_board")
        with patch.object(build, "run_cmd") as run:
            for name in ("pi_shield", "power_slab", "sandbox", "rnd"):
                with self.assertRaisesRegex(SystemExit, "not configured"):
                    build.build_target(name, "stm32c5_mx2")
            run.assert_not_called()

    def test_explicit_sandbox_file_is_never_ignored(self):
        source = Path("sandbox/sandbox.c").resolve()
        with patch.object(cli, "build_target", return_value="image") as target, patch.object(cli, "flash_binary") as program:
            with patch.object(sys, "argv", ["rov", "build", "sandbox", "-f", str(source), "-b", "g474"]):
                cli.main()
            target.assert_called_once_with("sandbox", "g474", "debug", source.as_posix())
            with patch.object(sys, "argv", ["rov", "flash", "pi_shield", "-f", str(source), "-b", "g474"]):
                with self.assertRaises(SystemExit) as error:
                    cli.main()
                self.assertEqual(error.exception.code, 2)
            self.assertEqual(target.call_count, 1)
            program.assert_not_called()

    def test_scanner_targets_and_unsupported_boards(self):
        cfg = config.load_config()
        rnd = cfg["nodes"]["rnd"]
        for key in ("g474", "g474_nucleo", "f411", "f411_nucleo", "f446"):
            self.assertEqual(rnd[f"target_{key}"], key.split("_")[0] + "_i2c_scanner.elf")
            self.assertTrue(rnd[f"binary_{key}"].endswith("/" + rnd[f"target_{key}"]))
        with patch.object(build, "run_cmd") as run:
            for board in ("f401", "g431"):
                with self.assertRaisesRegex(SystemExit, "not configured"):
                    build.build_target("control_board", board)
            run.assert_not_called()

    def test_multiple_probes_use_the_selected_board_for_the_build(self):
        probes = [{"sn": "a", "board": "F411"}, {"sn": "b", "board": "G474"}]
        with (
            patch.object(cli, "get_stlink_probes", return_value=probes),
            patch.object(cli, "build_target", return_value="image") as target,
            patch.object(cli, "flash_binary") as program,
            patch("builtins.input", side_effect=["oops", "-1", "2", "1"]),
            patch.object(sys, "argv", ["rov", "flash"]),
        ):
            cli.main()
            target.assert_called_once_with("control_board", "g474", "debug", None)
            program.assert_called_once_with("image", "b")
        self.assertIs(flash.select_probe(probes, "b"), probes[1])
        with self.assertRaisesRegex(SystemExit, "not found"):
            flash.select_probe(probes, "c")

    def test_host_and_unidentified_probe_cannot_be_flashed_by_default(self):
        with (
            patch.object(cli, "get_stlink_probes", return_value=[{"sn": "unknown"}]),
            patch.object(cli, "build_target") as target,
            patch.object(cli, "flash_binary") as program,
        ):
            for args in (["flash", "-b", "host"], ["flash"], ["run"]):
                with patch.object(sys, "argv", ["rov", *args]), self.assertRaises(SystemExit):
                    cli.main()
            target.assert_not_called()
            program.assert_not_called()


class TestCTestSelection(unittest.TestCase):
    def command(self, *args):
        with patch.object(sys, "argv", ["rov", "test", *args]), patch.object(cli, "run_cmd") as run:
            cli.main()
        return run.call_args.args[0]

    def test_target_filter_keeps_anchored_regex_and_all_labels(self):
        pattern = "^target_startup_node2$"
        cmd = self.command("--target", "-R", pattern, "--node", "control_board", "--suite", "bsp")
        self.assertEqual(cmd[cmd.index("-R") + 1], pattern)
        self.assertEqual([cmd[i + 1] for i, arg in enumerate(cmd) if arg == "-L"],
                         ["^target$", "^node:control_board$", "^suite:bsp$"])
        self.assertNotIn("-E", cmd)
        self.assertIn("--no-tests=error", cmd)

    def test_host_includes_startup_and_rejects_empty_selection(self):
        cmd = self.command("--preset", "sil-debug")
        self.assertEqual(cmd[cmd.index("--test-dir") + 1], "build/sil-debug")
        self.assertEqual(cmd[cmd.index("-E") + 1], "^target_bsp_")
        self.assertIn("--no-tests=error", cmd)
