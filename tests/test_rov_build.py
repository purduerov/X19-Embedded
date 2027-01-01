"""Verify firmware selection without running a programmer or touching build caches."""

import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, call, patch

from tools import check_prereqs, flash_firmware, setup_dev_env
from tools.rov_cli import build, cli, config, discovery, flash, monitor
from tools.rov_cli import format as formatting


class PrerequisiteTests(unittest.TestCase):
    def test_host_check_reports_python_problems_before_reading_workspace(self):
        for version, reason in (((3, 9), "3.10"), ((3, 10), "tomli")):
            with (
                patch.object(sys, "version_info", version),
                patch.dict(sys.modules, {"tomli": None}),
                patch.object(sys, "argv", ["rov", "check", "--host-only", "--json"]),
                patch.object(cli, "load_config", side_effect=AssertionError("read rov.toml")),
                patch.object(check_prereqs.shutil, "which", side_effect=lambda name: name),
                patch.object(check_prereqs, "_first_line", return_value="version 4.1.0"),
                redirect_stdout(io.StringIO()) as output,
                self.assertRaises(SystemExit) as result,
            ):
                cli.main()
            self.assertEqual(result.exception.code, 1)
            report = json.loads(output.getvalue())
            self.assertEqual(report["failed_required"], ["python"])
            self.assertIn(reason, report["tools"]["python"]["error"])
            self.assertEqual(report["tools"]["python"]["path"], sys.executable)

    def test_python_310_needs_tomli_and_python_311_uses_the_standard_library(self):
        for version, name in (((3, 10), "tomli"), ((3, 11), "tomllib")):
            modules = {"tomli": None, "tomllib": None}
            modules[name] = Mock()
            with self.subTest(version=version), patch.object(sys, "version_info", version), patch.dict(sys.modules, modules):
                self.assertIs(check_prereqs.toml_parser(), modules[name])

    def test_linux_setup_previews_the_required_arm_libraries_without_installing(self):
        with (
            patch.object(setup_dev_env, "platform_key", return_value="Linux"),
            patch.object(setup_dev_env, "find_arm_gcc", return_value=(None, False)),
            patch.object(setup_dev_env.shutil, "which", return_value="/usr/bin/sudo"),
            patch.object(subprocess, "Popen", side_effect=AssertionError("installer launched")),
            redirect_stdout(io.StringIO()) as output,
        ):
            setup_dev_env.step_toolchain(dry_run=True)
        for token in ("--no-install-recommends", "gcc-arm-none-eabi", "binutils-arm-none-eabi",
                      "libnewlib-arm-none-eabi"):
            self.assertIn(token, output.getvalue())
            self.assertIn(token, check_prereqs.INSTALL_HINTS["arm-none-eabi-gcc"])

    def test_host_check_json_probes_only_native_tools_and_accepts_missing_optional_tools(self):
        def lookup(name):
            self.assertIn(name, {"cmake", "ctest", "ninja", "clang", "clang++", "clang-format", "ccache"})
            return None if name == "ccache" else name

        with (
            patch.object(sys, "argv", ["rov", "check", "--host-only", "--json"]),
            patch.object(check_prereqs, "find_arm_gcc", side_effect=AssertionError("cross tools")),
            patch.object(check_prereqs, "find_cube_programmer", side_effect=AssertionError("hardware")),
            patch.object(check_prereqs.shutil, "which", side_effect=lookup),
            patch.object(check_prereqs, "_has_module", return_value=False),
            patch.object(check_prereqs, "_first_line", return_value="version 3.22.0"),
            patch.dict(os.environ, {"ROV_COMPACT": "1"}),
            redirect_stdout(io.StringIO()) as output,
            self.assertRaises(SystemExit) as result,
        ):
            cli.main()
        self.assertEqual(result.exception.code, 0)
        report = json.loads(output.getvalue())
        self.assertEqual(report["scope"], "host")
        self.assertTrue(report["ok"])
        self.assertEqual(report["failed_required"], [])
        for name in ("ccache", "streamlit", "python-can", "cantools"):
            self.assertIn(name, report["failed_optional"])
            self.assertFalse(report["tools"][name]["required"])
        for name in ("cmake", "ctest", "ninja", "clang", "clang++", "python"):
            self.assertTrue(report["tools"][name]["required"])
        self.assertNotIn("pyserial", report["tools"])

    def test_bad_versions_and_missing_compilers_cannot_report_success(self):
        def version(argv):
            return {"cmake": "cmake version 3.9.5", "ctest": "ctest version 3.22.0", "ninja": ""}.get(argv[0], "ok")

        with (
            patch.object(check_prereqs.shutil, "which", side_effect=lambda n: None if n == "clang++" else n),
            patch.object(check_prereqs, "_first_line", side_effect=version),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(check_prereqs.main(host_only=True, json_output=True), 1)
        report = json.loads(output.getvalue())
        self.assertFalse(report["ok"])
        self.assertCountEqual(report["failed_required"], ["cmake", "clang++", "ninja"])
        self.assertIn("3.22", report["tools"]["cmake"]["error"])
        self.assertIn("--version", report["tools"]["ninja"]["error"])

    def test_compact_build_check_names_missing_arm_tools(self):
        missing = {"arm-none-eabi-nm", "arm-none-eabi-g++"}
        with (
            patch.object(check_prereqs, "find_cube_programmer", side_effect=AssertionError("hardware")),
            patch.object(check_prereqs, "find_arm_gcc", return_value=(Path("gcc"), True)),
            patch.object(check_prereqs, "_missing_runtime", return_value=[]),
            patch.object(check_prereqs.shutil, "which", side_effect=lambda n: None if n in missing else n),
            patch.object(check_prereqs, "_first_line", return_value="version 4.1.0"),
            redirect_stdout(io.StringIO()) as output,
        ):
            self.assertEqual(check_prereqs.main(build_only=True, compact=True), 1)
        lines = output.getvalue().splitlines()
        self.assertLessEqual(len(lines), 3)
        for name in missing:
            self.assertIn(name, output.getvalue())

    def test_missing_m4_newlib_cannot_hide_behind_a_working_compiler(self):
        def output(argv):
            if argv[-1] == "--version":
                return "version 4.1.0"
            name = argv[-1].split("=")[-1]
            if "-mcpu=cortex-m4" in argv and name == "libc_nano.a":
                return name  # GCC echoes an unresolved filename.
            return str(Path(__file__).resolve())

        with (
            patch.object(check_prereqs, "find_arm_gcc", return_value=(Path("gcc"), True)),
            patch.object(check_prereqs.shutil, "which", side_effect=lambda name: name),
            patch.object(check_prereqs, "_first_line", side_effect=output),
            redirect_stdout(io.StringIO()) as stdout,
        ):
            self.assertEqual(check_prereqs.main(build_only=True, json_output=True), 1)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["failed_required"], ["arm-runtime"])
        self.assertIn("cortex-m4", report["tools"]["arm-runtime"]["error"])
        self.assertIn("libc_nano.a", report["tools"]["arm-runtime"]["error"])
        self.assertNotIn("cortex-m33", report["tools"]["arm-runtime"]["error"])

    def test_failing_executable_and_empty_output_are_unavailable(self):
        for code, out, err, expected in (
            (0, "   \n", "", ""), (2, "error", "", ""), (0, "", "first\nsecond\n", "first"),
        ):
            with self.subTest(code=code), patch.object(
                subprocess, "run", return_value=subprocess.CompletedProcess([], code, out, err)
            ):
                self.assertEqual(check_prereqs._first_line(["test", "--version"]), expected)

    def test_build_scopes_cannot_be_combined(self):
        with (
            patch.object(sys, "argv", ["rov", "check", "--host-only", "--build-only"]),
            redirect_stderr(io.StringIO()) as error,
            self.assertRaises(SystemExit) as result,
        ):
            cli.main()
        self.assertEqual(result.exception.code, 2)
        self.assertIn("not allowed", error.getvalue())


class DeveloperEntryPointTests(unittest.TestCase):
    def test_programmer_lookup_is_shared_and_uses_the_newest_viable_candidate(self):
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(check_prereqs.shutil, "which", return_value=None),
            patch.object(check_prereqs, "CUBE_PROGRAMMER_PATTERNS",
                         {check_prereqs.platform_key(): [f"{root}/CubeCLT*/programmer"]}),
        ):
            for version in ("1.9", "1.22", "1.100"):
                binary = Path(root, f"CubeCLT{version}", "programmer")
                binary.parent.mkdir()
                if version == "1.100":
                    binary.mkdir()
                else:
                    binary.touch(mode=0o755)
            expected = Path(root, "CubeCLT1.22", "programmer")
            self.assertEqual(check_prereqs.find_cube_programmer(), expected)
            self.assertEqual(discovery.find_stm32programmer_cli(), str(expected))
            self.assertEqual(flash_firmware.find_cube_programmer(), expected)
            with patch.object(check_prereqs.shutil, "which", return_value="from-path"):
                self.assertEqual(discovery.find_stm32programmer_cli(), "from-path")

    def test_scaffold_only_borrows_an_explicit_matching_bench_device(self):
        cases = [
            ("STM32F411RETx", "STM32F4", "f411_platform"),
            ("STM32F446RET6", "STM32F4", "f446_platform"),
            ("STM32G474RET6", "STM32G4", "g474_platform"),
            ("STM32G474CET6", "STM32G4", ""),
            ("STM32F411RCT6", "STM32F4", ""),
            ("STM32F401RET6", "STM32F4", ""),
            ("STM32G474RET6", "STM32F4", ""),
            ("STM32H743ZIT6", "STM32H7", ""),
            ("", "", ""),
        ]
        for part, family, expected in cases:
            with self.subTest(part=part, family=family), tempfile.TemporaryDirectory() as root:
                board = Path(root) / "example"
                board.mkdir()
                (board / "example.ioc").write_text(f"Mcu.CPN={part}\nMcu.Family={family}\n", encoding="utf-8")
                content = build.scaffold_board_cmakelists(board).read_text(encoding="utf-8")
                self.assertIn("x19_bench_for_ioc(BENCH_PLATFORM", content)
                self.assertNotIn("GLOB FALLBACK_STARTUP", content)
                self.assertIn("X19_CORE_SOURCES", content)
                self.assertIn("X19_LINKER_SCRIPT", content)
                script = board / "inspect.cmake"
                cmake_file = config.REPO_ROOT / "boards/bench/device.cmake"
                script.write_text(
                    f'include("{cmake_file.as_posix()}")\n'
                    'x19_bench_for_ioc(platform "example.ioc")\n'
                    'message("selection=[${platform}]")\n', encoding="utf-8"
                )
                output = subprocess.check_output(
                    ["cmake", "-P", script.name], cwd=board, text=True, stderr=subprocess.STDOUT
                )
                self.assertIn(f"selection=[{expected}]", output)

    def test_f411_alias_and_f446_cube_project_are_distinct(self):
        boards = config.load_config()["boards"]
        self.assertEqual(boards["f411_nucleo"]["mcu"], boards["f411"]["mcu"])
        lookup, _ = build.discover_ioc_targets()
        self.assertNotIn("f411", lookup)
        self.assertEqual(lookup["f446"].name, "f411_nucleo.ioc")
        self.assertTrue(config.parse_ioc_info(lookup["f446"])["mcu"].startswith("STM32F446"))
        with patch.object(build, "find_cubemx", return_value=None), patch.object(
            subprocess, "run", side_effect=AssertionError("generator called")
        ), self.assertRaisesRegex(SystemExit, "F411"):
            build.generate_cubemx("f411")

    def test_new_board_uses_the_shared_sandbox_options_only_on_its_sandbox(self):
        with tempfile.TemporaryDirectory() as root:
            board = Path(root) / "fixture_dev"
            board.mkdir()
            (board / "board.ioc").write_text("Mcu.Name=STM32G474RET6\nMcu.Family=STM32G4\n", encoding="utf-8")
            config_file = build.scaffold_board_cmakelists(board).read_text(encoding="utf-8")
            self.assertIn("include(../bench/sandbox.cmake)", config_file)
            self.assertIn("x19_configure_sandbox(fixture_dev_sandbox.elf", config_file)
            self.assertEqual(config_file.count("x19_configure_sandbox("), 1)
            self.assertNotIn("_printf_float", config_file)

    def test_launchers_resolve_the_checkout_outside_the_repository(self):
        with tempfile.TemporaryDirectory() as other:
            for script in ("rov.py", "tools/rov.py"):
                with self.subTest(script=script):
                    result = subprocess.run(
                        [sys.executable, "-E", str(config.REPO_ROOT / script), "can", "timing"],
                        cwd=other, capture_output=True, text=True, timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn("C542", result.stdout)

    def test_checkout_owns_tests_and_bootloader_even_with_unrelated_packages_installed(self):
        with tempfile.TemporaryDirectory() as other:
            for package in ("tests", "bootloader"):
                directory = Path(other) / package
                directory.mkdir()
                (directory / "__init__.py").touch()
            result = subprocess.run(
                [sys.executable, str(config.REPO_ROOT / "tools/rov.py"), "test", "--tools",
                 "-k", "tests.test_can_flash.", "--compact"],
                cwd=other, capture_output=True, text=True, timeout=30,
                env={**os.environ, "PYTHONPATH": other},
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("skipped=0", result.stdout)

    def test_default_editor_build_only_configures_and_builds_host_sil(self):
        tasks = json.loads((config.REPO_ROOT / ".vscode/tasks.json").read_text(encoding="utf-8"))["tasks"]
        defaults = [task for task in tasks if isinstance(group := task.get("group"), dict)
                    and group.get("kind") == "build" and group.get("isDefault")]
        self.assertEqual([task["label"] for task in defaults], ["Build: Host SIL (Debug)"])
        build_task, = defaults
        configure, = [task for task in tasks if task["label"] == build_task["dependsOn"]]
        self.assertNotIn("dependsOn", configure)
        self.assertEqual([configure["command"], *configure["args"]], ["cmake", "--preset", "sil-debug"])
        self.assertEqual([build_task["command"], *build_task["args"]], ["cmake", "--build", "--preset", "sil-debug"])

    def test_editor_uses_the_correct_build_tree_for_each_board(self):
        editor = config.REPO_ROOT / ".vscode"
        tasks = json.loads((editor / "tasks.json").read_text(encoding="utf-8"))
        launch = json.loads(re.sub(r"(?m)^\s*//.*$", "", (editor / "launch.json").read_text(encoding="utf-8")))
        inputs = {item["id"]: item for item in tasks["inputs"]}
        for manual in ("node1Firmware", "node3Firmware", "f411Firmware", "flashFile"):
            self.assertNotIn("default", inputs[manual])
        c542 = config.load_config()["nodes"]["control_board"]["binary_stm32c5_mx2"]
        self.assertEqual(inputs["node2Firmware"]["default"], "${workspaceFolder}/" + c542)
        executables = {entry["device"]: entry["executable"] for entry in launch["configurations"]
                       if entry.get("type") == "cortex-debug"}
        for device, board in (("STM32F446RE", "f446Firmware"), ("STM32G474xx", "g474Firmware")):
            self.assertEqual(executables[device], inputs[board]["default"])
        self.assertIn("nodes/testing_and_rnd/Projects/build/Debug/", executables["STM32F446RE"])
        self.assertIn("nodes/node2_control_board/build/Debug/", executables["STM32G474xx"])

    def test_named_editor_swd_tasks_check_the_expected_mcu(self):
        tasks = json.loads((config.REPO_ROOT / ".vscode/tasks.json").read_text(encoding="utf-8"))["tasks"]
        named = {}
        for task in tasks:
            args = task.get("args", [])
            if "tools/flash_firmware.py" in args and "SWD" in args:
                named[args[args.index("--file") + 1]] = args[args.index("--board") + 1]
        self.assertEqual(named, {
            "${input:node1Firmware}": "stm32c5_mx2",
            "${input:node2Firmware}": "stm32c5_mx2",
            "${input:node3Firmware}": "stm32c5_mx2",
            "${input:g474Firmware}": "g474",
            "${input:f446Firmware}": "f446",
            "${input:f411Firmware}": "f411",
        })


class FirmwareSelectionTests(unittest.TestCase):
    def test_cached_arm_build_checks_flags_before_reusing_the_elf(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "REPO_ROOT", Path(tmp)), patch.object(
            build, "run_cmd", side_effect=SystemExit(1)
        ) as run:
            tree = Path(tmp) / "build/arm-m4-debug"
            tree.mkdir(parents=True)
            (tree / "CMakeCache.txt").write_text(
                "CMAKE_AR:FILEPATH=/bin/arm-none-eabi-ar\nX19_ARM_CPU:STRING=cortex-m4\n"
                "CMAKE_C_FLAGS:STRING=-mcpu=cortex-m33\n"
            )
            with self.assertRaises(SystemExit):
                build.build_target("control_board", "g474")
            run.assert_called_once_with(["cmake", "--preset", "arm-m4-debug"], cwd=Path(tmp))

    def test_default_build_uses_workspace_without_querying_usb(self):
        with (
            patch.object(cli, "detect_connected_board", side_effect=AssertionError("USB discovery")),
            patch.object(cli, "get_stlink_probes", side_effect=AssertionError("probe listing")),
            patch.object(cli, "build_target", return_value="image") as target,
            patch.object(sys, "argv", ["rov", "build"]),
        ):
            cli.main()
            workspace = config.load_config()["workspace"]
            target.assert_called_once_with(workspace["default_node"], workspace["default_board"], "debug", None)

    def test_firmware_build_preserves_parent_project_and_ninja_files(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "REPO_ROOT", Path(tmp)), patch.object(
            build, "run_cmd"
        ):
            parent = Path(tmp) / "build"
            tree = parent / "arm-m4-debug"
            expected = tree / "boards/g474_nucleo/g474_node2_control_board.elf"
            expected.parent.mkdir(parents=True)
            expected.touch()
            files = [parent / name for name in ("CMakeCache.txt", "CMakeCache-copy.txt", "CMakeFiles/keep",
                                                 "Testing/keep", "build.ninja", "compile_commands.json")]
            files += [tree / ".ninja_lock", tree / ".ninja_log.restat"]
            for path in files:
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"owned by another build")
            (tree / "CMakeCache.txt").write_text("CMAKE_AR:FILEPATH=/bin/arm-none-eabi-ar\n")
            self.assertEqual(Path(build.build_target("control_board", "g474")), expected)
            for path in files:
                self.assertEqual(path.read_bytes(), b"owned by another build")

    def test_incompatible_preset_cache_stops_before_build_without_removing_anything(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(build, "REPO_ROOT", Path(tmp)), patch.object(
            build, "run_cmd"
        ) as run:
            tree = Path(tmp) / "build/arm-m4-debug"
            tree.mkdir(parents=True)
            keep = tree / "local-result.txt"
            keep.write_bytes(b"important")
            cache = tree / "CMakeCache.txt"
            arm = "CMAKE_C_COMPILER:FILEPATH=arm-none-eabi-gcc\n"
            for content in ("CMAKE_C_COMPILER:FILEPATH=/usr/bin/clang\n//arm-none-eabi\n", "",
                            arm + "CMAKE_HOME_DIRECTORY:INTERNAL=/other/project\n",
                            arm + "X19_ARM_CPU:STRING=cortex-m33\n", arm + "CMAKE_BUILD_TYPE:STRING=Release\n"):
                with self.subTest(content=content):
                    cache.write_text(content, encoding="utf-8")
                    with self.assertRaisesRegex(SystemExit, "CMakeCache.txt"):
                        build.build_target("control_board", "g474")
                    run.assert_not_called()
                    self.assertEqual(cache.read_text(encoding="utf-8"), content)
                    self.assertEqual(keep.read_bytes(), b"important")

    def test_discovery_and_config_sync_skip_support_directories(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "REPO_ROOT", Path(tmp)), patch.object(
            config, "CONFIG_PATH", Path(tmp) / "rov.toml"
        ):
            root = Path(tmp) / "boards"
            (root / "bench/platform").mkdir(parents=True)
            (root / "bench/platform.cmake").touch()
            (root / "backup").mkdir()
            (root / "backup/.hidden.ioc").touch()
            (root / "project").mkdir()
            (root / "project/project.ioc").write_text(
                "Mcu.CPN=STM32G474RET6\nMcu.Name=STM32G474R(B-C-E)Tx\nMcu.Family=STM32G4\n", encoding="utf-8"
            )
            config.CONFIG_PATH.write_text("[nodes.control_board]\nsupported_boards=[]\n", encoding="utf-8")
            cfg = config.load_config()
            self.assertEqual(set(cfg["boards"]), {"project"})
            self.assertEqual(cfg["boards"]["project"]["mcu"], "STM32G474RET6")
            self.assertEqual(cfg["nodes"]["control_board"]["supported_boards"], ["project"])
            config.sync_rov_toml()
            first = config.CONFIG_PATH.read_bytes()
            self.assertEqual(set(check_prereqs.toml_parser().loads(first.decode())["boards"]), {"project"})
            config.sync_rov_toml()
            self.assertEqual(config.CONFIG_PATH.read_bytes(), first)

    def test_discovered_alias_and_folder_use_same_real_target(self):
        cfg = config.load_config()
        self.assertNotIn("bench", cfg["boards"])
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

    def test_c542_configures_and_rebuilds_with_and_without_cube(self):
        preset = "debug_GCC_STM32C542CCT6"
        for cube in (None, "ST Tools/cube"):
            with self.subTest(cube=cube), tempfile.TemporaryDirectory() as tmp, patch.object(
                build, "REPO_ROOT", Path(tmp)
            ), patch.object(build, "find_cubemx2_cli", return_value=cube), patch.object(build, "run_cmd") as run:
                project = Path(tmp) / "boards/stm32c5_mx2"
                tree = project / "build" / preset
                tree.mkdir(parents=True)
                expected = tree / "stm32c5_mx2.elf"
                expected.touch()
                prefix = [cube, "--cwd", str(project), "cmake"] if cube else ["cmake"]
                cwd = Path(tmp) if cube else project
                configure = call([*prefix, "--preset", preset], cwd=cwd)
                compile_image = call([*prefix, "--build", "--preset", preset], cwd=cwd)
                self.assertEqual(Path(build.build_target("control_board", "stm32c5_mx2")), expected)
                self.assertEqual(run.call_args_list, [configure, compile_image])
                run.reset_mock()
                (tree / "CMakeCache.txt").write_text("CMAKE_C_COMPILER:FILEPATH=arm-none-eabi-gcc\n")
                self.assertEqual(Path(build.build_target("control_board", "stm32c5_mx2")), expected)
                self.assertEqual(run.call_args_list, [compile_image])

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
        program.assert_called_once_with("image", "b", board="g474")
        self.assertIs(flash.select_probe(probes, "b"), probes[1])
        with self.assertRaisesRegex(SystemExit, "not found"):
            flash.select_probe(probes, "c")

    def test_known_probe_mismatch_stops_before_programming_or_monitoring(self):
        probes = [{"sn": "dev", "board": "NUCLEO-G474RE"}, {"sn": "vehicle", "board": "STM32C542CCT6"}]
        with (
            patch.object(cli, "get_stlink_probes", return_value=probes),
            patch.object(cli, "build_target", return_value="image"),
            patch.object(flash, "find_stm32programmer_cli", return_value="fake"),
            patch.object(flash, "get_stlink_probes", return_value=probes),
            patch.object(flash, "run_cmd") as program,
            patch.object(cli, "match_serial_port") as monitor,
            patch.object(cli, "open_monitor", side_effect=AssertionError("serial port opened")),
        ):
            for action in ("flash", "run"):
                for board, sn in (("g474", "vehicle"), ("stm32c5_mx2", "dev"), ("f411", "dev")):
                    with self.subTest(action=action, board=board), patch.object(
                        sys, "argv", ["rov", action, "-b", board, "-s", sn]
                    ), self.assertRaisesRegex(SystemExit, "does not match"):
                        cli.main()
            program.assert_not_called()
            monitor.assert_not_called()

    def test_probe_selection_never_passes_an_empty_or_duplicate_serial(self):
        for probes in ([{"sn": ""}], [{"sn": "  "}], [{"sn": "a"}, {"sn": "a"}]):
            with self.subTest(probes=probes), self.assertRaisesRegex(SystemExit, "serial"):
                flash.select_probe(probes, probes[0]["sn"])

    def test_other_c5_models_cannot_auto_select_c542(self):
        for name in ("STM32C5", "NUCLEO-C552ZE-Q", "C5"):
            self.assertIsNone(discovery.detect_connected_board([{"board": name, "sn": "s"}])[0])

    def test_listing_preserves_individual_probe_and_board_pairs(self):
        listing = """===== STLink Interface =====
 ST-LINK Probe 0 :
    ST-LINK SN  : 001A
    Board Name : NUCLEO-F411RE
 ST-Link Probe 1 :
    ST-Link SN  : 002B
    Board Name : NUCLEO-G474RE
 ST-LINK Probe 2 :
    ST-LINK SN  : 003C
"""
        with (
            patch.object(discovery, "find_stm32programmer_cli", return_value="fake"),
            patch.object(subprocess, "run", return_value=Mock(stdout=listing)),
        ):
            probes = discovery.get_stlink_probes()
        self.assertEqual(probes, [
            {"sn": "001A", "board": "NUCLEO-F411RE"},
            {"sn": "002B", "board": "NUCLEO-G474RE"},
            {"sn": "003C"},
        ])
        self.assertEqual(discovery.detect_connected_board(probes), (None, None, None))

    def test_ambiguous_listings_cannot_fall_back_to_a_single_probe(self):
        for listing in (
            "ST-Link Probe 0:\nBoard Name: G474\nST-Link Probe 1:\nST-LINK SN: 123",
            "ST-Link Probe 0:\nST-LINK SN: 123\nST-LINK SN: 456",
            "ST-Link Probe 0:\nST-LINK SN: 123\nBoard Name: F411\nBoard Name: G474",
            "ST-Link Probe 0:\nST-LINK SN: 01AF\nST-LINK Probe 1:\nST-LINK SN: 01af",
        ):
            with (
                self.subTest(listing=listing),
                patch.object(discovery, "find_stm32programmer_cli", return_value="fake"),
                patch.object(subprocess, "run", return_value=Mock(stdout=listing)),
                patch("builtins.input", side_effect=AssertionError("ambiguous list")),
                self.assertRaises(SystemExit),
            ):
                flash.select_probe(discovery.get_stlink_probes())

    def test_probe_model_must_match_the_configured_package_and_capacity(self):
        for label, expected in (
            ("NUCLEO-F411RE", "f411"), ("stm32f446ret6", "f446"), ("STM32C542CCT6", "stm32c5_mx2"),
            ("NUCLEO-G474RE (STM32G474RET6)", "g474"), ("STM32G431RBT6", "g431"), ("F401", "f401"),
            ("STM32F411RCT6", None), ("NUCLEO-G474VE", None), ("STM32F446REZ6", None),
            ("G474RE / F411RE", None), ("G474RE-STM32G474VET6", None), ("NOF411", None),
            ("G474prototype", None), ("NUCLEO-C552ZE-Q", None),
        ):
            with self.subTest(label=label):
                probe = {"sn": "1", "board": label}
                self.assertEqual(discovery.detect_connected_board([probe]), (expected, "1", label))

    def test_explicit_board_cannot_override_a_different_probe_part(self):
        boards = config.load_config()["boards"]
        boards["custom"] = {"mcu": "STM32F411RETx"}
        with (
            patch.object(flash, "find_stm32programmer_cli", return_value="fake"),
            patch.object(flash, "get_stlink_probes") as scan,
            patch.object(flash, "run_cmd") as program,
            patch.object(config, "load_config", return_value={"boards": boards}),
        ):
            for board, label in (
                ("stm32c5_mx2", "NUCLEO-C552ZE-Q"), ("f411", "STM32F411RCT6"),
                ("f411_nucleo", "STM32F446RET6"), ("g474", "NUCLEO-G474VE"),
                ("zz_can", "G474RE / F411RE"), ("custom", "NUCLEO-G474RE"),
            ):
                scan.return_value = [{"sn": "1", "board": label}]
                with self.subTest(board=board, label=label), self.assertRaisesRegex(SystemExit, "does not match"):
                    flash.flash_binary("example.elf", board=board)
            program.assert_not_called()
            for board, label in (("g474", ""), ("zz", "NUCLEO-G474RE"), ("custom", "STM32F411RET6")):
                scan.return_value = [{"sn": "1", "board": label}]
                self.assertEqual(flash.flash_binary("example.elf", board=board), "1")
            self.assertEqual(program.call_count, 3)

    def test_serial_monitor_does_not_fall_back_to_a_different_probe(self):
        with patch.object(discovery, "serial") as serial, patch.object(discovery.glob, "glob", return_value=[]) as paths:
            port = Mock(device="COM7", serial_number="different", vid=0x0483)
            serial.tools.list_ports.comports.return_value = [port]
            self.assertIsNone(discovery.match_serial_port("chosen"))
            self.assertIsNone(discovery.match_serial_port("diff"))
            self.assertEqual(discovery.match_serial_port("different"), port.device)
            self.assertEqual(discovery.match_serial_port(), port.device)
            serial.tools.list_ports.comports.return_value = [port, Mock(device="COM8", serial_number="different")]
            paths.return_value = ["/dev/cu.usbmodemdifferent"]
            with patch.object(sys, "platform", "darwin"):
                self.assertIsNone(discovery.match_serial_port("different"))
                self.assertIsNone(discovery.match_serial_port("diff"))

    def test_rtt_cannot_skip_serial_validation(self):
        with (
            patch.object(monitor, "find_stm32programmer_cli", return_value="fake"),
            patch.object(monitor, "get_stlink_probes") as scan,
            patch.object(subprocess, "Popen", side_effect=AssertionError("RTT opened")),
        ):
            for probes, sn in (([{}], None), ([{"sn": "A"}, {"sn": "A"}], "A"), ([{"sn": "A"}], "B")):
                scan.return_value = probes
                with self.subTest(probes=probes, sn=sn), self.assertRaises(SystemExit):
                    monitor.open_rtt_monitor(probe_sn=sn)

    def test_manual_editor_path_pins_swd_to_one_serial(self):
        probes = [{"sn": "01A", "board": "F411"}, {"sn": "02B", "board": "G474"}]
        with (
            tempfile.TemporaryDirectory() as root,
            patch.object(flash_firmware, "find_cube_programmer", return_value="fake"),
            patch.object(flash_firmware, "get_stlink_probes", return_value=probes) as scan,
            patch.object(subprocess, "run", return_value=Mock(returncode=0)) as invoke,
        ):
            image = Path(root, "sample.elf").resolve()
            image.touch()
            write = ["--file", str(image), "--board", "f411"]
            for args in ([*write, "-s", "02B"], [*write, "-s", "03C"], ["--read-only", "-s", "03C"]):
                with patch.object(sys, "argv", ["editor", *args]), self.assertRaises(SystemExit):
                    flash_firmware.main()
            invoke.assert_not_called()
            for args, expected in ((write, ["-w", str(image), "-v", "-rst"]),
                                   (["--read-only"], ["-r32", "0x08000000", "16"])):
                with patch.object(sys, "argv", ["editor", *args, "-s", "01a"]):
                    self.assertEqual(flash_firmware.main(), 0)
                scan.assert_called_with("fake")
                invoke.assert_called_once_with(["fake", "-c", "port=SWD", "sn=01A", *expected])
                invoke.reset_mock()
            scan.reset_mock()
            with patch.object(sys, "argv", ["editor", "--port", "USB1", "--read-only"]):
                self.assertEqual(flash_firmware.main(), 0)
            scan.assert_not_called()
            invoke.assert_called_once_with(["fake", "-c", "port=USB1", "-r32", "0x08000000", "16"])
            invoke.reset_mock()
            with patch.object(sys, "argv", ["editor", "--port", "USB1", "--read-only", "-s", "01A"]):
                with self.assertRaises(SystemExit):
                    flash_firmware.main()
            invoke.assert_not_called()

    def test_monitor_respects_explicit_serial_number(self):
        with (
            patch.object(cli, "get_stlink_probes", side_effect=AssertionError("unnecessary query")),
            patch.object(cli, "match_serial_port", return_value="COM7") as match,
            patch.object(cli, "open_monitor") as monitor,
            patch.object(sys, "argv", ["rov", "monitor", "-s", "chosen"]),
        ):
            cli.main()
            match.assert_called_once_with("chosen")
            monitor.assert_called_once_with("COM7", 115200, None)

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
    def setUp(self):
        # No command here should read or configure the developer's actual tree.
        probe = patch.object(subprocess, "check_output", return_value="{}")
        self.discovery = probe.start()
        self.addCleanup(probe.stop)

    @staticmethod
    def manifest(*labels):
        return json.dumps({"tests": [
            {"name": f"selected_{index}", "properties": [{"name": "LABELS", "value": names}]}
            for index, names in enumerate(labels)
        ]})

    def test_list_configures_and_shows_only_selected_cases_without_building(self):
        self.discovery.return_value = self.manifest(
            ["suite:safety", "case:test_heartbeat", "case:test_stop", "build:test_safety"]
        )
        with (
            patch.object(sys, "argv", ["rov", "test", "--list", "--preset", "sil-debug",
                                      "--suite", "safety", "-R", "^selected_", "-k", "heartbeat"]),
            patch.object(cli, "run_cmd") as run, redirect_stdout(io.StringIO()) as out,
        ):
            cli.main()
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][:3], ["cmake", "--preset", "sil-debug"])
        self.assertTrue(run.call_args.kwargs["compact"])
        query = self.discovery.call_args.args[0]
        self.assertEqual(query[:3], ["ctest", "--test-dir", "build/sil-debug"])
        for word in ("--show-only=json-v1", "^suite:safety$", "^selected_", "^case:.*heartbeat", "^target_bsp_"):
            self.assertIn(word, query)
        listing = out.getvalue()
        for word in ("selected_0", "suite:safety", "test_heartbeat"):
            self.assertIn(word, listing)
        for word in ("test_stop", "build:", "passed"):
            self.assertNotIn(word, listing)

    def test_list_shows_script_only_target_checks_and_preserves_target_filter(self):
        self.discovery.return_value = self.manifest(["target", "node:control_board", "build:none"])
        with (
            patch.object(sys, "argv", ["rov", "test", "--list", "--target", "--node", "control_board"]),
            patch.object(cli, "run_cmd") as run, redirect_stdout(io.StringIO()) as out,
        ):
            cli.main()
        run.assert_called_once()
        query = self.discovery.call_args.args[0]
        self.assertIn("^target$", query)
        self.assertNotIn("-E", query)
        self.assertIn("node:control_board", out.getvalue())
        self.assertIn("selected_0", out.getvalue())

    def test_list_rejects_empty_or_unreadable_selections_without_building(self):
        for value in (self.manifest(), "{}", "{", '{"tests": [{}, null]}', '{"tests": "x"}'):
            self.discovery.return_value = value
            with (
                self.subTest(value=value),
                patch.object(sys, "argv", ["rov", "test", "--list", "-k", "dshot"]),
                patch.object(cli, "run_cmd") as run, redirect_stderr(io.StringIO()) as err,
                self.assertRaises(SystemExit) as failure,
            ):
                cli.main()
            run.assert_called_once()
            self.assertNotEqual(failure.exception.code, 0)
            if value == self.manifest():
                self.assertIn("-R", err.getvalue())
                self.assertIn("Unity", err.getvalue())

    def test_list_dry_run_and_timed_soak_do_no_work(self):
        for extra in (["--soak", "1"], ["--dry-run"]):
            with (
                self.subTest(extra=extra), patch.object(sys, "argv", ["rov", "test", "--list", *extra]),
                patch.object(cli, "run_cmd") as run, redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()) as out,
            ):
                if extra == ["--dry-run"]:
                    cli.main()
                    self.assertIn("--show-only=json-v1", out.getvalue())
                    self.assertNotIn("--build", out.getvalue())
                else:
                    with self.assertRaises(SystemExit):
                        cli.main()
                self.discovery.assert_not_called()
                run.assert_not_called()

    def test_empty_case_run_hints_at_executable_filter_and_still_uses_ctest_exit_status(self):
        self.discovery.return_value = self.manifest()
        with (
            patch.object(sys, "argv", ["rov", "test", "-k", "dshot"]),
            patch.object(cli, "run_cmd", side_effect=[None, SystemExit(8)]) as run,
            redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as failure,
        ):
            cli.main()
        self.assertEqual(failure.exception.code, 8)
        self.assertEqual([item.args[0][0] for item in run.call_args_list], ["cmake", "ctest"])
        self.assertIn("-R", err.getvalue())
        self.assertIn("Unity", err.getvalue())

    def test_filtered_build_uses_only_targets_reported_by_the_same_ctest_selection(self):
        self.discovery.return_value = self.manifest(
            ["node:control_board", "build:test_safety"], ["build:none"],
            ["build:command_reference"], ["build:test_safety"],
        )
        with (
            patch.object(sys, "argv", ["rov", "test", "--preset", "sil-debug", "-k", "heartbeat",
                                       "--suite", "safety", "-R", "^test_"]),
            patch.object(cli, "run_cmd") as run,
        ):
            cli.main()
        configure, build, test = [item.args[0] for item in run.call_args_list]
        self.assertEqual(configure, ["cmake", "--preset", "sil-debug", f"-DPYTHON3_EXECUTABLE:FILEPATH={sys.executable}"])
        self.assertEqual(build, ["cmake", "--build", "--preset", "sil-debug", "--target",
                                 "command_reference", "test_safety"])
        self.assertEqual(self.discovery.call_args.args[0], [*test, "--show-only=json-v1"])
        self.assertIn("^case:.*heartbeat", test)
        self.assertIn("^suite:safety$", test)
        self.assertIn("^test_", test)

    def test_script_only_and_empty_selections_still_run_ctest_without_building(self):
        for result in (self.manifest(["build:none"]), self.manifest()):
            self.discovery.return_value = result
            with (
                self.subTest(result=result),
                patch.object(sys, "argv", ["rov", "test", "--target", "--node", "control_board"]),
                patch.object(cli, "run_cmd") as run,
            ):
                cli.main()
                self.assertEqual([item.args[0][0] for item in run.call_args_list], ["cmake", "ctest"])
                self.assertIn("--no-tests=error", run.call_args.args[0])

    def test_unknown_target_metadata_keeps_the_full_build(self):
        for result in ("{", self.manifest(["suite:shared"]), self.manifest(["build:--help"]),
                       self.manifest(["build:test_safety"], ["unlabelled"])):
            self.discovery.return_value = result
            with (
                self.subTest(result=result), patch.object(sys, "argv", ["rov", "test", "--suite", "shared"]),
                patch.object(cli, "run_cmd") as run,
            ):
                cli.main()
                self.assertEqual(run.call_args_list[1].args[0], ["cmake", "--build", "build-native"])

    def test_dry_run_describes_selection_without_using_a_stale_tree(self):
        with (
            patch.object(sys, "argv", ["rov", "test", "-k", "heartbeat", "--dry-run"]),
            patch.object(cli, "run_cmd") as run, redirect_stdout(io.StringIO()) as out,
        ):
            cli.main()
        run.assert_not_called()
        self.discovery.assert_not_called()
        self.assertIn("--show-only=json-v1", out.getvalue())
        self.assertIn("--target", out.getvalue())

    def test_dry_run_preserves_spaced_interpreter_and_ctest_arguments(self):
        executable = "/tmp/user's projects/venv/bin/python"
        pattern = "^foo (bar|baz)$"
        with (
            patch.object(sys, "platform", "darwin"),
            patch.object(sys, "executable", executable),
            patch.object(sys, "argv", ["rov", "test", "--dry-run", "-R", pattern]),
            patch.object(cli, "run_cmd") as run, redirect_stdout(io.StringIO()) as out,
        ):
            cli.main()
        run.assert_not_called()
        commands = [shlex.split(line) for line in out.getvalue().splitlines()]
        configure = next(cmd for cmd in commands if cmd[0] == "cmake")
        self.assertIn(f"-DPYTHON3_EXECUTABLE:FILEPATH={executable}", configure)
        matches = [cmd[cmd.index("-R") + 1] for cmd in commands if cmd[0] == "ctest"]
        self.assertEqual(matches, [pattern, pattern])

    def test_powershell_previews_keep_special_characters_literal(self):
        with patch.object(sys, "platform", "win32"):
            self.assertEqual(
                config.command_text(["ctest", "-R", "^(one|two)$", "owner's dir"]),
                "ctest -R '^(one|two)$' 'owner''s dir'",
            )
            self.assertEqual(config.command_text(["path with spaces/tool.exe", "arg"]), "& 'path with spaces/tool.exe' arg")

    def test_native_build_respects_an_existing_cmake_generator(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "REPO_ROOT", Path(tmp)), patch.object(
            sys, "argv", ["rov", "test", "--compact"]
        ), patch.object(cli, "run_cmd") as run:
            cli.main()
            python = f"-DPYTHON3_EXECUTABLE:FILEPATH={sys.executable}"
            self.assertEqual(run.call_args_list[0].args[0], ["cmake", "-B", "build-native", "-G", "Ninja", python])
            cache = Path(tmp) / "build-native/CMakeCache.txt"
            cache.parent.mkdir()
            content = "CMAKE_GENERATOR:INTERNAL=Unix Makefiles\n"
            cache.write_text(content, encoding="utf-8")
            run.reset_mock()
            cli.main()
            self.assertEqual(run.call_args_list[0].args[0], ["cmake", "-B", "build-native", python])
            self.assertEqual(run.call_args_list[1].args[0], ["cmake", "--build", "build-native"])
            self.assertEqual(cache.read_text(encoding="utf-8"), content)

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

    def test_sanitizer_preset_builds_and_runs_in_its_own_tree(self):
        with patch.object(sys, "argv", ["rov", "test", "--preset", "sil-sanitize"]), patch.object(
            cli, "run_cmd"
        ) as run:
            cli.main()
        configure, build, test = [entry.args[0] for entry in run.call_args_list]
        self.assertEqual(configure, ["cmake", "--preset", "sil-sanitize", f"-DPYTHON3_EXECUTABLE:FILEPATH={sys.executable}"])
        self.assertEqual(build, ["cmake", "--build", "--preset", "sil-sanitize"])
        self.assertEqual(test[:3], ["ctest", "--test-dir", "build/sil-sanitize"])

    def test_test_command_rejects_arm_and_unknown_presets_before_build(self):
        for name in ("arm-m4-debug", "arm-c542-release", "typo"):
            with (
                self.subTest(name=name),
                patch.object(sys, "argv", ["rov", "test", "--preset", name]),
                patch.object(cli, "run_cmd") as run,
            ):
                with self.assertRaisesRegex(SystemExit, "host test preset"):
                    cli.main()
                run.assert_not_called()

    def test_bad_preset_file_cannot_fall_back_to_default_tree(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(cli, "REPO_ROOT", Path(tmp)):
            for content in ("{", "{}", "[]"):
                (Path(tmp) / "CMakePresets.json").write_text(content)
                with self.subTest(content=content), self.assertRaisesRegex(SystemExit, "preset"):
                    self.command("--preset", "sil-release")

    def test_case_filter_is_literal_and_only_applies_to_the_test_process(self):
        with patch.dict(os.environ, ROV_TEST_FILTER="prior"), patch.object(
            sys, "argv", ["rov", "test", "-k", "test.a", "--suite", "safety"]
        ), patch.object(cli, "run_cmd") as run:
            cli.main()
            cmd = run.call_args.args[0]
            self.assertIn(r"^case:.*test\.a", cmd)
            self.assertIn("^suite:safety$", cmd)
            self.assertIn("--no-tests=error", cmd)
            self.assertEqual(run.call_args.kwargs["env_overrides"], {"ROV_TEST_FILTER": "test.a"})
            self.assertEqual(os.environ["ROV_TEST_FILTER"], "prior")
            for invocation in run.call_args_list[:-1]:
                self.assertNotIn("env_overrides", invocation.kwargs)

    def test_environment_case_filter_is_not_ignored_during_selection(self):
        with patch.dict(os.environ, ROV_TEST_FILTER="test_beta"):
            self.assertIn("^case:.*test_beta", self.command())

    def test_compact_does_not_suppress_failed_assertions(self):
        for flags, env in [(["--compact"], "0"), ([], "1")]:
            with self.subTest(flags=flags), patch.dict(os.environ, ROV_COMPACT=env), patch.object(
                sys, "argv", ["rov", "test", "--suite", "bsp", *flags]
            ), patch.object(cli, "run_cmd") as run:
                cli.main()
                self.assertEqual(len(run.call_args_list), 3)
                for invocation in run.call_args_list:
                    self.assertTrue(invocation.kwargs["compact"])
                cmd = run.call_args.args[0]
                self.assertIn("--output-on-failure", cmd)
                self.assertNotIn("--quiet", cmd)
                self.assertIn("^suite:bsp$", cmd)


class FormatCheckTests(unittest.TestCase):
    def test_setup_and_formatter_agree_on_off_path_homebrew_llvm(self):
        for prefix in ["/opt/homebrew", "/usr/local"]:
            tool = Path(prefix) / "opt/llvm/bin/clang-format"
            with (
                self.subTest(prefix=prefix),
                patch.object(check_prereqs, "platform_key", return_value="Darwin"),
                patch.object(check_prereqs.shutil, "which", return_value=None),
                patch.object(check_prereqs, "_first_line", return_value="clang-format version 21"),
                patch.object(Path, "is_file", lambda p: p == tool),
                patch.object(os, "access", return_value=True),
            ):
                self.assertEqual(formatting.find_clang_format(), tool)
                row = check_prereqs._check_tools("host")["tools"]["clang-format"]
                self.assertTrue(row["ok"])
                self.assertEqual(row["path"], str(tool))

    def test_non_executable_llvm_installation_is_ignored(self):
        with (
            patch.object(check_prereqs.shutil, "which", return_value=None),
            patch.object(Path, "is_file", return_value=True),
            patch.object(os, "access", return_value=False),
        ):
            self.assertIsNone(formatting.find_clang_format())

    def test_windows_llvm_prefers_path_then_matching_executable(self):
        tool = Path(r"C:\Program Files\LLVM\bin") / "clang-tidy.exe"
        with (
            patch.object(check_prereqs, "platform_key", return_value="Windows"),
            patch.object(check_prereqs.shutil, "which", side_effect=["explicit.exe", None]),
            patch.object(Path, "is_file", lambda p: p == tool),
            patch.object(os, "access", return_value=True),
        ):
            self.assertEqual(formatting.find_clang_format(), Path("explicit.exe"))
            self.assertEqual(formatting.find_llvm_tool("clang-tidy"), tool)

    def run_check(self, files, results):
        with patch.object(formatting, "find_clang_format", return_value=Path("clang-format")), patch.object(
            formatting, "collect_format_files", return_value=files
        ), patch.object(subprocess, "run", side_effect=results) as run, patch.object(
            sys, "stdout", new_callable=io.StringIO
        ) as out:
            rc = formatting.run_format(check_only=True)
        return rc, out.getvalue(), [c.args[0] for c in run.call_args_list]

    def test_check_batches_files_once_and_lists_errors_from_each_batch(self):
        paths = [config.REPO_ROOT / f"file {i}.c" for i in range(101)]
        def failure(*bad):
            lines = [f"{paths[i]}:1:2: error: code should be clang-formatted [-Wclang-format-violations]" for i in bad]
            return subprocess.CompletedProcess([], 1, "", "\n".join(lines))
        rc, text, cmds = self.run_check(paths, [failure(0, 0, 49), subprocess.CompletedProcess([], 0), failure(100)])
        self.assertEqual(rc, 1)
        self.assertEqual(len(cmds), 3)
        self.assertIn("3 file(s)", text)
        for i in (0, 49, 100):
            self.assertIn(f"file {i}.c", text)
        for cmd in cmds:
            self.assertIn("--dry-run", cmd)
            self.assertIn("--Werror", cmd)
            self.assertNotIn("-i", cmd)
        self.assertEqual([arg for cmd in cmds for arg in cmd if arg.endswith(".c")], list(map(str, paths)))

    def test_configuration_failures_are_not_reported_as_bad_formatting(self):
        rc, text, _ = self.run_check([Path("test.c")], [subprocess.CompletedProcess([], 1, "", "unknown option")])
        self.assertNotEqual(rc, 0)
        self.assertIn("unknown option", text)
        self.assertNotIn("not formatted", text)


class CompactOutputTests(unittest.TestCase):
    def invoke(self, cmd, output, rc):
        def simulate(argv, **kwargs):
            kwargs["stdout"].write(output)
            self.assertEqual(kwargs["stderr"], subprocess.STDOUT)
            return subprocess.CompletedProcess(argv, rc)

        with patch.object(subprocess, "run", side_effect=simulate), patch.object(
            sys, "stdout", new_callable=io.StringIO
        ) as out, patch.object(sys, "stderr", new_callable=io.StringIO) as err:
            if rc:
                with self.assertRaises(SystemExit) as stop:
                    config.run_cmd(cmd, compact=True)
                self.assertEqual(stop.exception.code, rc)
            else:
                config.run_cmd(cmd, compact=True)
        return out.getvalue() + err.getvalue()

    def test_success_has_only_the_test_summary(self):
        self.assertEqual(self.invoke(["cmake", "--build", "build-native"], "[1/1] Building\n", 0), "")
        for summary in ("100% tests passed, 0 tests failed out of 48\n", "100% tests passed out of 10\n"):
            self.assertEqual(self.invoke(["ctest"], "Start 1: test_a\n" + summary + "Label Time Summary:\n", 0), summary)

    def test_failure_includes_assertions_and_preserves_exit_code(self):
        progress = "   Start 1: test_a\n1/2 Test #1: test_a ...........   Passed   0.01 sec\n"
        msg = self.invoke(["ctest"], progress * 50 + "2/2 Test #2: target_bsp_node1 ***Failed\n[FAIL] leak probe\n", 8)
        self.assertIn("target_bsp_node1", msg)
        self.assertIn("[FAIL] leak probe", msg)
        self.assertNotIn("test_a", msg)

    def test_build_errors_and_empty_test_selections_remain_visible(self):
        log = "[1/2] Building widgets\n" * 100 + "foo.c:17: error: broken\n" + "more output\n" * 300
        msg = self.invoke(["cmake", "--build", "build-native"], log, 1)
        self.assertIn("foo.c:17: error: broken", msg)
        self.assertLess(len(msg.splitlines()), 40)
        self.assertIn("No tests were found", self.invoke(["ctest"], "No tests were found!!!\n", 8))

    def test_compact_retains_diagnostics_buried_in_long_logs(self):
        noisy = "unrelated build details\n" * 50
        for cmd, report in (
            (["ctest"], "test.c:131:test_motion:FAIL: Expected 1503 Was 1500\nVirtual time 3010 ms"),
            (["ctest"], "Assertion failed: (value == 0), function test_stop"),
            (["ctest"], "driver.c:81: runtime error: signed integer overflow"),
            (["ctest"], "==53==ERROR: AddressSanitizer: stack-buffer-overflow"),
            (["cmake"], "driver.c:102:7: error: unknown type"),
            (["cmake"], "CMake Error at CMakeLists.txt:3 (message):\n  missing pack"),
            (["cmake"], "test.c(3): error C2065: undeclared identifier"),
        ):
            with self.subTest(report=report):
                out = self.invoke(cmd, noisy + report + "\n" + noisy, 8)
                self.assertIn(report, out)
                self.assertIn("lines omitted", out)
                self.assertLess(len(out.splitlines()), 40)

    def test_compact_keeps_late_errors_in_order_without_reprinting_the_tail(self):
        report = "CMake Error at foo.cmake:9 (message):\n  missing startup file"
        self.assertIn(report, self.invoke(["cmake"], "step\n" * 19 + report + "\n" + "info\n" * 30, 1))
        lines = [f"info {i}" for i in range(24)] + ["[FAIL] last detail", "end"]
        msg = self.invoke(["ctest"], "\n".join(lines), 8)
        self.assertEqual(msg.splitlines()[1:], lines)
        many = self.invoke(["ctest"], "".join(f"[FAIL] line {i}\n" for i in range(1000)), 8)
        self.assertIn("[FAIL] line 999", many)
        self.assertLess(len(many.splitlines()), 40)
