# VS Code embedded development workflow

This workflow coordinates host Software-in-the-Loop (SIL) simulation, ST-Link development bench hardware bring-up, and target vehicle flashing across the X19 embedded monorepo. CMake and `rov.toml` remain the source of truth for all builds. Bench hardware development is prioritized around ST-Link dev boards (Nucleo G474, F411), with USB DFU and SWD provided for custom vehicle PCB bring-up.

## Install once (Prerequisites & Toolchain Setup)

Use CMake 3.22 or newer and Ninja for host and M4 development. The C542 project requires CMake 3.30 or newer and [ST packs](cubemx2_workflow.md). The host presets use Clang and clang++. On macOS, install the Xcode Command Line Tools for these drivers. Cross-builds use Arm GNU. Programming requires STM32CubeProgrammer.

- **macOS (Apple Silicon & Intel)**:
  ```bash
  brew install cmake ninja
  brew install --cask gcc-arm-embedded
  pip3 install -r requirements.txt
  # Install STM32CubeProgrammer from ST: https://www.st.com/en/development-tools/stm32cubeprog.html
  ```
- **Windows (PowerShell)**:
  ```powershell
  choco install cmake ninja llvm gcc-arm-embedded
  pip install -r requirements.txt
  # Install STM32CubeProgrammer from ST (default path: C:\Program Files\STMicroelectronics\...)
  ```
- **Linux (Ubuntu / Debian / WSL2)**:
  ```bash
  sudo apt update
  sudo apt install -y cmake ninja-build clang clang-format build-essential python3 python3-venv
  sudo apt-get install -y --no-install-recommends gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi
  python3 -m venv .venv
  source .venv/bin/activate
  python -m pip install -r requirements.txt
  sudo usermod -a -G dialout $USER
  ```

Use the [prerequisite checks](../README.md#7-rov-check---development-environment) for the environment you plan to use.
```bash
python rov.py check --host-only --compact
python rov.py check --build-only --json
python rov.py check
```

Use the [workspace recommendations](../.vscode/extensions.json). Install
**CMake Tools** and **C/C++** for development and **Cortex-Debug** for
ST-Link debugging. The repository uses root presets and named tasks.
STM32Cube's project discovery can treat `add_subdirectory` fragments
as standalone projects, so the workspace omits that extension.
The flash tasks and `rov` CLI search standard paths for `STM32_Programmer_CLI`.

Open `X19-Embedded.code-workspace`, not an individual `Core` folder. The workspace keeps all nodes and shared libraries visible together.

## Development bench workflow (ST-Link & Nucleo dev boards - Recommended active workflow)

**Treat all four 12 V outputs as potentially live at power-up.** Review the
[board findings](board_findings.md#x19-power-slab-board-node-3) and
[target blockers](target-integration-blockers.md) before connecting hardware.

### Build and inspect without programming hardware

Run these commands from the repository root. The G474 is a development
board. Its CAN FD data rate differs from the C542 vehicle project.

```sh
python rov.py can timing
python rov.py build sandbox/multinode_can.c -b g474
python rov.py build control_board -b g474
python rov.py build rnd -b f446
python rov.py build control_board -b stm32c5_mx2
python rov.py test
```

The C542 command needs the [CubeMX2 packs](cubemx2_workflow.md). The
default G474 sandbox leaves PA8 as an input. The general G474 board setup
does not start PWM. Keep the separate spin examples off powered motor
hardware until a verified operator input and independent stop are available.

Use a private SIL bridge with no other client attached. A connection
replaces the current client. Put the transport before the action.

```sh
python rov.py can --sil localhost:8765 sniff -t 2
python rov.py can --sil localhost:8765 pwm 100 0 0 0 0 0 0 0 -t 1
python rov.py can --sil localhost:8765 estop
```

The `pwm` command accepts signed throttle from −1000 to +1000 with zero
for stop. A simulated emergency stop stays latched until reset.

### Monorepo Node & Board Target Mapping

See the [firmware target table](../README.md#understanding-node--board-file-compilation) and [rov.toml](../rov.toml) for the active board and image combinations.

### VS Code bench tasks

The only default build task is **Build: Host SIL (Debug)**. The separate
**ROV: Run (Build, Flash, & Monitor)** task programs the attached board when
selected explicitly. Cortex-Debug launch configurations can also flash hardware.

| Build task | Project |
| --- | --- |
| Build: Node 2 Nucleo G474 (Debug) | `nodes/node2_control_board` |
| Build: Testing & R&D F446 Dev Board | `nodes/testing_and_rnd/Projects` |
| Build: ARM Nodes (C542) | Root Cortex-M33 libraries only |
| Build: Node 2 Vehicle Control Board (C542) | `boards/stm32c5_mx2` |

---

## Host SIL: build and run tests

Use **Terminal > Run Task > Build: Host SIL (Debug)** or press `Ctrl+Shift+B`. This configures and builds the host simulation without an STM32 or debug probe. Run native CTest with **Test: Host SIL (Debug)**.

Equivalent commands from this directory:

```powershell
cmake --preset sil-debug
cmake --build --preset sil-debug
ctest --preset sil-debug
```

`sil-release` provides the corresponding release configuration in a separate build directory.

`ctest --preset sil-debug` runs the host and startup checks. Run
`python rov.py test --python-sil --preset sil-debug --compact` for the
Python suites against the same build. Report the separate
`python rov.py test --target --compact` results against the
[target integration blockers](target-integration-blockers.md).

---

## Vehicle programming limits

Only Node 2 has a buildable C542 project here. Nodes 1 and 3 still need
generated startup files and verified pin assignments. The corresponding
editor tasks ask for an externally built image. For the F411, select a
fresh [F411 executable](f4-bench.md) from the root project. Older F4
images shared F446 device files.

The SWD and USB DFU tasks call `tools/flash_firmware.py`. For SWD the
editor, CLI and RTT monitor share one probe selector. With several probes
attached, select a serial number when prompted or use `--serial-number`
on the command line. A missing or duplicate serial stops selection.
The tool passes the selected serial to [CubeProgrammer](https://dev.st.com/stm32cube-docs/prog/2.23.0/en/docs/markup/CubeProg_Command_Lines.html).

The serial monitor requires a unique port at the best matching priority.
Use `--port` to name the serial device when detection is ambiguous. Empty
selectors and invalid monitor timeouts fail before a build or flash.
The [C542 RTT monitor](cubemx2_workflow.md#live-rtt-behavior) is separate
and advances a read offset in target memory.

Named SWD tasks compare the reported chip, package and flash capacity,
when present, with the configured MCU. The three vehicle tasks share
the C542CCT6 model check. It cannot distinguish nodes or verify a file's
contents. External probes may identify only the debugger. Confirm the
actual board and image independently. The generic file task has no
expected model. USB DFU has no ST-Link identity check.

The presence of these tasks does not establish that a board can boot or
accept USB DFU. See the
[control board pinout](node2_control_board_pinout.md) and
[hardware review](board_findings.md) for connector and wiring limits.

## Why this workflow

CMake and `rov.toml` remain the single source of truth for all builds across host SIL simulation and cross-compiled ARM hardware targets. Desktop STM32CubeIDE remains an optional fallback.

References:

- [ST VS Code extension commands and project discovery](https://dev.st.com/stm32cube-docs/stm32cubeide-vscode/latest/en/docs/markup/workspace_and_extension_workflow/extension_commands.html)
- [ST multi-project workspaces](https://dev.st.com/stm32cube-docs/stm32cubeide-vscode/latest/en/docs/markup/workspace_and_extension_workflow/multi_project_workspaces.html)
- [STM32CubeProgrammer GUI programming workflow](https://dev.st.com/stm32cube-docs/prog/2.23.0/en/docs/markup/CubeProg_UserManual/Memory_programming_and_erasing.html)
- [STM32CubeProgrammer CLI and USB DFU connection](https://dev.st.com/stm32cube-docs/prog/2.23.0/en/docs/markup/CubeProg_Command_Lines.html)
- [STM32C5 reference manual](https://www.st.com/resource/en/reference_manual/rm0522-stm32c5-series-armbased-32bit-mcus-stmicroelectronics.pdf)
- [AN2606: STM32 system-memory boot mode, including STM32C531/532/542](https://www.st.com/resource/en/application_note/an2606-stm32-microcontroller-system-memory-boot-mode-stmicroelectronics.pdf)
