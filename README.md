# ROV-Embedded Firmware Repository

Firmware, simulation and development tools for Purdue ROV's X19 subsea vehicle.

> [!WARNING]
> **Treat all four 12 V outputs as potentially live at power-up.** The power slab lacks independent MCU control of the converter enables. A software stop cannot establish physical cutoff. Read the [board findings](docs/board_findings.md#x19-power-slab-board-node-3) and [three unresolved board checks](docs/target-integration-blockers.md) before connecting hardware.

Node 2 has a [buildable C542 image](docs/cubemx2_workflow.md). Nodes 1 and 3 still need board-specific startup and pin definitions. The G474 is a development board on a separate CAN FD bus. Run `python rov.py can timing` to check the configured rates offline.

For the recommended VS Code build, host SIL, ST-Link dev-bench bring-up, and vehicle target workflow, see [VS Code embedded development](docs/vscode-embedded-workflow.md).

---

## 1. Subsystem Architecture Overview

| Node Name | Directory | Target MCU | Primary Responsibilities |
| :--- | :--- | :--- | :--- |
| **Node 1: Pi Shield** | `nodes/node1_pi_shield/` | STM32C542CCT6 | Leak and vacuum monitoring, 5 V rail telemetry, environment frames (`0x210`) and emergency stop requests (`0x001`). Leak inputs and cutoff wiring remain unverified. |
| **Node 2: Control Board** | `nodes/node2_control_board/` | STM32C542CCT6 | Eight DShot outputs on TIM1 and TIM2, signed throttle ramping, ten solenoid outputs, MS5837 depth and navigation telemetry (`0x200`). IMU acquisition and independent hardware break remain unresolved. |
| **Node 3: Power Slab** | `nodes/node3_power_slab/` | STM32C542CCT6 (48-Pin) | Four 12 V converter channels and an independent logic rail. Power telemetry (`0x300`) and faults (`0x005`). [Physical control and sensing gaps](docs/board_findings.md#x19-power-slab-board-node-3) remain. |
| **PCIe USB Camera Hub** | N/A (Hardware Only) | Renesas UPD720201 + 4x USB2512 | Pure hardware PCIe-to-USB 3.0/2.0 hub powering 8x ExploreHD cameras. No standalone microcontroller or CAN interface. |
| **CAN update tools** | [`bootloader/`](bootloader/README.md) | Host and G474 development images | The host implements a proposed transfer protocol. The device bootloader is missing. |
| **Testing & R&D Sandbox** | [`nodes/testing_and_rnd/`](nodes/testing_and_rnd/README.md) | STM32F446RE | The default I²C scanner disables classic CAN on the shared pins. The separate G474 bench supports CAN FD. |

---

## 2. Prerequisites & Toolchain Setup

For host SIL tests, use Python 3.10 or newer, CMake, Ninja and Clang including
`clang++`. Python 3.10 needs `tomli` from `requirements.txt`. Check the
active environment with `./rov check --host-only --compact`. On macOS
the Xcode Command Line Tools provide Clang. Firmware builds also use the
[Arm GNU Toolchain](https://formulae.brew.sh/cask/gcc-arm-embedded)
with Newlib. Install STM32CubeProgrammer only for hardware workflows.

### macOS (Apple Silicon M1/M2/M3/M4 & Intel)

```bash
# 1. Install CMake, Ninja, and ARM GCC cross-compiler via Homebrew:
brew install cmake ninja
brew install --cask gcc-arm-embedded

# 2. Use Python 3.10 or newer for this checkout
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

# 3. Flashing Tool (STM32CubeProgrammer):
# Download the macOS installer from ST:
#   https://www.st.com/en/development-tools/stm32cubeprog.html
# The 'rov' CLI auto-detects STM32_Programmer_CLI inside the application bundle.
```

### Windows (PowerShell / Command Prompt)

```powershell
# 1. Install CMake, Ninja, and ARM GCC (via Chocolatey or winget):
choco install cmake ninja llvm gcc-arm-embedded
# Or install STM32CubeCLT (Command Line Toolchain):
#   https://www.st.com/en/development-tools/stm32cubeclt.html

# 2. Install STM32CubeProgrammer:
#   https://www.st.com/en/development-tools/stm32cubeprog.html

# 3. In PowerShell, use Python 3.10 or newer for this checkout
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

### Linux (Ubuntu / Debian / Raspberry Pi OS)

```bash
# 1. Install build tools, native compiler, and ARM cross-compiler:
sudo apt update
sudo apt install -y cmake ninja-build clang clang-format build-essential python3 python3-venv
sudo apt-get install -y --no-install-recommends gcc-arm-none-eabi binutils-arm-none-eabi libnewlib-arm-none-eabi

# 2. Use Python 3.10 or newer for this checkout
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt

# 3. Flashing Tool:
# Download STM32CubeProgrammer Linux package from ST (.tar.xz), extract, and execute SetupSTM32CubeProgrammer-*.linux

# 4. Serial Port & USB Permissions:
# Add your user to the 'dialout' group to access USB CDC devices (/dev/ttyACM*):
sudo usermod -a -G dialout $USER
# (Note: In WSL2, USB devices must be forwarded from the Windows host using 'usbipd-win')
```

### Automated Prerequisite Verification

Run the built-in diagnostic doctor to verify that your compiler, CMake, Ninja, STM32CubeProgrammer, and Python dependencies are properly detected:

```bash
# Via declarative rov CLI:
python rov.py check
# (Or: ./rov check | .\rov check)

# Or directly run the standalone checker script:
python tools/check_prereqs.py
```

---

## 3. Declarative Developer CLI (`rov.toml` & `rov`)

The embedded workspace includes a unified declarative CLI implemented in pure Python ([`tools/rov.py`](tools/rov.py), backed by [`rov.toml`](rov.toml)). Inspired by PlatformIO and Cargo, it abstracts away complex CMake configuration commands, toolchain selection, ST-Link probe serial enumeration, flash programmer parameters, and serial COM port detection into simple, single-word commands.

### Invocation Styles

The CLI works natively on Windows, Linux, and macOS:

```bash
# Direct Python invocation (available immediately in any terminal):
python rov.py <command> [options]

# PowerShell / Windows CMD (convenience wrapper):
.\rov <command> [options]

# Linux / macOS Bash (convenience wrapper):
./rov <command> [options]

# Optional, from the repo root in the active virtual environment
python -m pip install -e .
rov <command> [options]
```

The installed `rov` command uses the checkout where you installed it, even
when launched from another directory. Use a separate environment for each
worktree. To include `python-can` for the tooling suite, run
`python -m pip install -e ".[can]"`. Keep the install editable so the command
can read the checkout's `rov.toml`, headers, tests and build presets.

---

### Command Reference

#### 1. `rov run` - Direct Target Execution, Flashing & Live Serial Monitor
Builds the specified target, programs it to the connected MCU via ST-Link SWD, and opens the live serial terminal (or executes natively on the host workstation if targeting `-b host`).

`rov run` supports positional target dispatch for single-file prototypes, standard nodes, and zero-argument runs:

```bash
# Use the host sandbox without an ST-Link probe.
python rov.py run sandbox/sandbox.c -b host

# Review the board, probe and serial options before a hardware run.
python rov.py run --help
```

> [!NOTE]
> For `run` and `flash`, omitting `--board` uses the chosen ST-Link's board label. A conflicting model, package or capacity stops programming even with an explicit board. Some probes report only the debugger or no name. Confirm the actual target separately. Use `--serial-number` to select a probe and `--port` if the USB serial port does not report a unique matching serial number. The [VS Code SWD tasks](docs/vscode-embedded-workflow.md) use the same probe selector.

#### 2. `rov build` - Standalone Firmware Compilation
Compiles the target ELF binary using CMake and Ninja without connecting to or programming hardware. Supports both positional `.c` files and named nodes:

```bash
# Build active node and board configured in rov.toml:
python rov.py build

# Compile scratch C files directly:
python rov.py build sandbox/multinode_can.c -b g474
python rov.py build rnd -b f446

# Cross-compile specific node for bench dev board:
python rov.py build control_board -b g474
python rov.py build pi_shield -b f411
python rov.py build control_board -b stm32c5_mx2

# Build in Release mode (-O2 optimizations, assertions disabled):
python rov.py build control_board -b g474 -p release
```

Without `--board`, `build` uses the workspace defaults in `rov.toml` even if a
probe is attached. A native build in `build/` can coexist with the per-preset
directories. Keep separate directories for `arm-m4-*` and `arm-c542-*`.
Reusing a directory with `cmake -B` can leave the old CPU and floating-point
flags in the cache. The root Arm configure step checks C, assembly and
linker flags, including on repeat `rov build` calls. If the cache conflicts,
let other builds finish, move only the directory named in the error aside
and retry. Rebuild any images from a mixed directory.

> [!TIP]
> **Compiler Caching (`ccache`)**: If `ccache` is installed on your PATH, `rov build` and CMake automatically route compilation through `ccache` to provide instantaneous incremental rebuilds across ARM cross-compiles and host SIL targets.

#### 3. `rov flash` - Direct Hardware Flashing
Compiles (if outdated) and flashes the ELF image to the target MCU using `STM32_Programmer_CLI` over SWD without launching the serial monitor:

```bash
python rov.py flash --help
```

#### 4. `rov monitor` - Serial Terminal
Auto-correlates the connected ST-Link debug probe serial number to its CDC Virtual COM Port (or macOS `/dev/cu.usbmodem*`) and opens a 115200 baud serial stream:

```bash
# Auto-detect connected ST-Link COM port:
python rov.py monitor

# Explicit port override, custom baud rate, or monitor timeout:
python rov.py monitor --port COM4 --baud 115200
python rov.py monitor --port /dev/cu.usbmodem1103 --baud 115200 -t 5.0
```

#### 5. `rov devices` - Hardware Diagnostic Inspection
Scans USB buses for connected ST-Link debug probes and serial COM ports:

```bash
python rov.py devices
```
Example output:
```text
=== Connected ST-Link Probes ===
  [0] SN: 0673FF525655857067103637 | Board: NUCLEO-F411RE

=== Available Serial COM Ports ===
  COM4: STMicroelectronics STLink Virtual COM Port (COM4) VID:0x483
```

#### 6. `rov test` - Native Host SIL Verification
For a quick start, run `./rov context` on macOS and Linux or `.\rov.bat context`
on Windows. Add an optional topic such as
`G474`, `CAN`, `C542`, `bootloader` or `bsp_dshot_init`. It reads local Git status, lists matching
source and test locations, and suggests a host check. For example,
`./rov context dshot` finds the matching driver test, while
`./rov context decode_signed_field` finds the private register header and
suggests the driver suite. Use a test name for a narrower check.
`./rov context test_burnin_drive_and_stop` suggests the Unity case.
`./rov context test_rov_build` selects that module in the tooling suite.
Use `./rov context 341` for the [handoff](docs/github-issue-review.md)
and `./rov context 174` for a reviewed issue. Issue numbers and repository
links show the archived finding and any indexed follow-up notes.
Use GitHub to check current status.
Lookup works offline and leaves hardware and files alone.
Run the full host suite before handing off a firmware change.

To check a linked image, see [offline firmware checks](bootloader/README.md).
Use `python rov.py size` to list section totals across root and standalone
firmware builds. To focus on the vehicle build, run
`python rov.py size --build-dir boards/stm32c5_mx2/build --top 5 --json`.
The root `arm-c542-debug` preset builds libraries. Run
`python rov.py build control_board -b stm32c5_mx2` for the vehicle ELF.

The flash and RAM columns report GNU size section sums (`text + data` and
`data + bss`) in bytes. Alignment gaps can change the binary length. GCC
`.su` entries describe individual function frames in compiled objects,
including code the linker may discard. A call path also needs its callers,
any library functions and interrupt overhead. Use `--top 0` to skip stack
files. Missing ELFs, unavailable binutils or malformed results return a
nonzero exit code. With `--json` these failures have an `error` field.

For a linked Debug build, `python rov.py stack path/to/image.elf` follows
direct calls from `main` and compares the largest sum of known frames with
the stack reservation in the linker script. Use `--entry node2_app_step`
to start at a different function or `--json` for an automated report.
The check reads the ELF, debug source locations and the matching GCC `.su`
files from the same build tree. Rebuild after changing compilers or flags.
It fails if the known sum exceeds the reservation or the entry frame cannot
be identified. It lists gaps in the estimate, including indirect calls,
recursive calls and missing library frames. Interrupt overhead and targets
reached through function pointers need separate analysis. A passing check
leaves the worst-case stack requirement open.

`python rov.py test --suite bsp --compact` prints the CTest summary on success
and a bounded diagnostic on failure. Set `ROV_COMPACT=1` for compact test and
lint output throughout a session. Unset it and omit `--compact` for full logs.

Use `python rov.py test --tools --compact` for the offline Python tooling
suite used in CI. It needs the Python setup above, `python-can` and
`clang-format`. It checks the CLI, hooks and offline workflows without
building a simulator or connecting to a device. Run
`python rov.py test --tools -k test_rov_lint --compact` to focus on lint.
Use `--dry-run` to list the modules. Skips and empty selections fail.
The DBC check runs separately with `python tests/test_dbc_fidelity.py`
and needs `cantools`.

Use `--list` to find Python test IDs before running a focused check.
For example, `python rov.py test --python-sil gateway --list -k receive`
and `python rov.py test --tools --list -k context` use the same literal
filter as a run. Discovery imports the selected test modules without a
CMake build, a simulator or test fixtures. Import errors and empty
selections fail. Add `--compact` for one ID per line, or `--dry-run` to
preview the selection without importing the tests.

Use `-R` to select CTest executables by regular expression. Use `-k` for a
literal, case-sensitive substring of a Unity case registered with `ROV_RUN_TEST`.
Preview the matching CTest entries and cases with `python rov.py test --list`.
This configures the chosen host tree without building or running its tests.
Add `--dry-run` to print the commands without configuring anything.
Node, suite, executable and case filters all apply together. A filtered run
asks CTest which targets to build, so a first run of `-k heartbeat` needs
only the safety executable and its dependencies. An empty selection fails.
Use `python rov.py test` for a full native build and all required host tests.

The following commands compile and run host tests through CTest.

```bash
# Run the full host SIL suite:
python rov.py test

# Preview the two Unity heartbeat cases and find the standalone DShot test.
python rov.py test --list -k heartbeat
python rov.py test --list -R dshot

# Filter tests by regex pattern:
python rov.py test -R "safety"
python rov.py test -R "pwm|watchdog"

# Filter by node or suite category:
python rov.py test --node control_board
python rov.py test --suite safety

# Check the native suites for memory errors and undefined arithmetic with Clang.
python rov.py test --preset sil-sanitize --compact

# Check seven hours of simulated motion and stops at host speed, without TCP.
python rov.py test --suite burnin --preset sil-release --compact

# Exercise watchdog expiry and reconnects for ten minutes on a private simulator.
python rov.py test --soak 600 --seed 341 --preset sil-sanitize

# Filter by Unity test case name substring:
python rov.py test -k "test_heartbeat"

# Run target startup and board-I/O readiness checks:
python rov.py test --target
python rov.py test --target --node control_board

# Combine labels with an anchored CTest expression. Empty selections fail.
python rov.py test --target --node control_board -R "^target_startup_node2$"

# Inspect resolved CMake and CTest commands without running:
python rov.py test --dry-run
```

For CLI integration and cross-builds, follow the [offline end-to-end
guide](TEST_INFRA.md). The launcher runs all four tiers in a temporary copy
and replaces hardware access with test doubles.
The [SIL guide](docs/sil_simulation_guide.md#instrumented-simulation-and-endurance-tests)
shows how to run longer command, watchdog and reconnect checks.

#### 7. `rov check` - Development environment

| Command | Checks |
| --- | --- |
| `./rov check --host-only` | Python, CMake, CTest, Ninja and the Clang C and C++ drivers for native SIL |
| `./rov check --build-only` | Host tools plus the Arm compilers, binary tools and the specs and Newlib files for each root Arm preset |
| `./rov check` | All of the above plus STM32CubeProgrammer and pyserial installation |

These commands leave devices alone. Run `./rov context check` for source
locations and the two offline checks. The [C542 project](docs/cubemx2_workflow.md)
also requires CMake 3.30 or newer and its vendor packs. Check its build separately.

Use `--compact` or `ROV_COMPACT=1` for a summary with any required failures.
Use `--json` for tool paths, versions and the required and optional failures.
Both `rov` and `python tools/check_prereqs.py` accept these options. They
return 1 when a required check fails. The report lists Streamlit,
`python-can` and `cantools` as optional for native SIL. `rov test` uses
the Python interpreter that launched it for CTest scripts, even after
switching virtual environments in an existing build tree.

```sh
./rov check --host-only --compact
./rov check --build-only --json
```

#### 8. `rov can` - Unified CAN Bus Tooling (Real & SIL Bridge)
The [offline checker](tools/rov_can/timing.py) compares CubeMX settings, generated code and transmit settings with the expected rates in [rov_parameters.h](shared/include/rov_parameters.h). It opens no bus. The Pi's SocketCAN interface must match the connected board. The CLI does not configure the interface.

| Separate bus | Arbitration | Data with bit rate switching | Pi interface settings in bit/s |
| --- | --- | --- | --- |
| C542 Node 2 | 1 Mbit/s | 4 Mbit/s | `bitrate 1000000 dbitrate 4000000 fd on` |
| G474 development only | 1 Mbit/s | 5 Mbit/s | `bitrate 1000000 dbitrate 5000000 fd on` |
| F446 classic CAN | 1 Mbit/s | Unavailable | `bitrate 1000000` with FD disabled |

Keep the buses separate. The F411 lacks a CAN controller. Clock arithmetic alone cannot verify the adapter, transceiver delays, wiring or error counters. See [the bench checks](docs/target-integration-blockers.md#can-and-fdcan-ownership).

```bash
# Check each profile. The shared-bus check currently exits 1 because the FD rates differ.
python rov.py can timing
python rov.py can timing --shared-bus

# Inspect a previously configured Linux CAN FD interface.
ip -details -statistics link show can0
python rov.py can -i can0 sniff -t 2

# Use only your own running SIL bridge for these commands.
python rov.py can --sil localhost:8765 sniff -t 2
python rov.py can --sil localhost:8765 pwm 100 0 0 0 0 0 0 0 --hz 50 -t 1
python rov.py can --sil localhost:8765 estop
```

**Omitting `--sil` selects SocketCAN, normally `can0`.** Supply a simulator
host or `:PORT` for loopback. An empty `--sil` value is an error. Choose
either `--sil` or `--interface`. Physical raw writes require an
[exact CAN FD length](docs/sil_simulation_guide.md#exact-can-fd-lengths).
The sniffer displays error, remote and extended frames separately. Only
standard data frames count toward the `rov can sniff` result.

The `pwm` command sends signed throttle in the range −1000 to +1000. One value applies to all eight channels. Zero requests stop. The CLI attempts a final zero frame, which also refreshes the thrust heartbeat. This does not immediately clear a solenoid mask or prove that a motor has stopped.

#### 9. `rov format` - Automated Code Formatting
Formats project C and C++ source code with `clang-format` according to the repository's `.clang-format` style specification:

```bash
# Format all repository C/C++ source trees:
python rov.py format

# Format specific directories or source files:
python rov.py format shared/ nodes/node2_control_board/
python rov.py format sandbox/multinode_can.c

# Run in check-only mode for CI/pre-commit verification (exits 1 if unformatted):
python rov.py format --check
```

Use `lint` to check firmware rules and formatting together. Directory arguments
expand to individual files. Missing paths and empty selections fail the check.

```bash
./rov lint --format-check --compact
./rov lint --json --format-check --files drivers/src
./rov lint --json --tidy --files drivers/src/ms5837.c
./rov lint --tidy --build-dir build/arm-m4-debug --files shared/src/rov_can_protocol.c
```

`--json` writes one report with `passed`, `errorCount`, `warningCount` and
`violations`. Each violation includes a file, line, rule, severity and message.
`--strict` also fails on warnings. `--compact` only limits human-readable
output. For `--tidy`, install clang-tidy and configure the matching CMake
build first. For example, `./rov test --compact` prepares the native database
for host-tested drivers. The CLI searches native builds first, then Arm and
standalone board builds. Each source uses the first matching compile command
database. The `tidyBuilds` field in JSON groups the files by build directory.
Use `--build-dir` to check a shared file with one specific build's compiler
flags. Missing commands, skipped sources and fallback flags fail the check.

#### 10. `rov generate` - STM32CubeMX Code Generation & Board Discovery
Regenerates peripheral HAL drivers from STM32CubeMX `.ioc` files and auto-scaffolds build configurations for custom development boards:

```bash
# Regenerate all peripheral drivers across the repository:
python rov.py generate

# Regenerate a specific board, node, or .ioc file:
python rov.py generate zz_can
python rov.py generate nodes/node2_control_board/node2_control_board.ioc
```

---

### Understanding Node & Board File Compilation

The monorepo organizes builds by hardware target. [`rov.toml`](rov.toml) acts as the central router that maps nodes and dev boards to their exact CMake target and generated binary:

Debug builds from the root CLI use these paths. The board name selects the firmware and the probe serial number selects the programmer.

| Command after `rov.py build` | Output |
| --- | --- |
| `pi_shield -b f411` | `build/arm-m4-debug/boards/f411_nucleo/f411_node1_pi_shield.elf` |
| `control_board -b g474` | `build/arm-m4-debug/boards/g474_nucleo/g474_node2_control_board.elf` |
| `power_slab -b f446` | `build/arm-m4-debug/boards/f411_nucleo/f446_node3_power_slab.elf` |
| `control_board -b stm32c5_mx2` | `boards/stm32c5_mx2/build/debug_GCC_STM32C542CCT6/stm32c5_mx2.elf` |
| `rnd -b f446` | `build/arm-m4-debug/boards/f411_nucleo/f446_i2c_scanner.elf` |
| `rnd -b g474` | `build/arm-m4-debug/boards/g474_nucleo/g474_i2c_scanner.elf` |
| `sandbox -b g474` | `build/arm-m4-debug/boards/g474_nucleo/g474_sandbox.elf` |
| `sandbox -b host` | `build/sil-debug/tests/sil_sandbox` (with `.exe` on Windows) |

- [Rebuild old F4 images](docs/f4-bench.md). The two profiles now link separate device startup files. The shared directory contains an F446 CubeMX project. The F411 lacks CAN.
- The F446 CAN1 and software I²C buses share PB8 and PB9. Use `rnd` to scan with CAN disabled. The [F446 sensor examples](nodes/testing_and_rnd/README.md#build-without-programming-a-board) also leave these pins to I²C.
- Only the control board has a C542 CubeMX2 build. F401 and G431 probes are recognizable but have no matching firmware in this checkout.
- Use `-p release` on M4 and host builds to select the release tree. Use `-f path/to/file.c` for a custom sandbox source. A missing output stops the command before programming.
- The separate `nodes/testing_and_rnd/Projects` project and the root F4 targets use `boards/f411_nucleo/platform/`. Both G474 builds use `boards/g474_nucleo/platform/`. See [target limitations](docs/target-integration-blockers.md) before connecting hardware.

---

## 4. Software-in-the-Loop (SIL) Host Testing (Zero-Hardware Simulation)

Developers can compile and execute the shared application logic, protocol code, and host-testable drivers natively on Linux, Windows, or macOS. SIL substitutes mock CAN, BSP, and sensor interfaces for the target peripherals. It does not build or validate STM32 startup code, vendor HAL integration, peripheral timing, or electrical behavior; use the cross-compile and hardware bench checks for those layers.

### Running the Test Suite Locally

Run `python rov.py test --compact` to configure, build, and test the host
project. It uses Ninja for a new `build-native` directory and keeps the CMake
generator of an existing build. If you run the steps below manually, omit
`-G Ninja` when the directory already uses another generator.

```powershell
# Configure host build tree
cmake -B build-native -G Ninja

# Build all mock libraries, drivers, node applications, and unit tests
cmake --build build-native

# Run the host-side logic, protocol, and driver regression suite
ctest --test-dir build-native -E "^target_bsp_" --no-tests=error --output-on-failure

# Check remaining board-I/O requirements separately
ctest --test-dir build-native -R "^target_bsp_" --no-tests=error --output-on-failure
```

The required suite includes startup checks for all three nodes and both G474 entry points. Three `target_bsp_*` checks remain red. Node 1 lacks verified leak and cutoff pins. Node 2 needs an independent physical stop for both timer banks. Node 3 lacks logic-rail sensing, independent enables and diode status.

The host SIL now rejects solenoid commands that energize both coils of a double-acting valve and verifies that an E-stop clears pneumatics and prevents later commands from re-energizing them. The deterministic frame fuzzer also checks that oversized frames are rejected and records accepted input volume.

### SIL Limits and Next Coverage

- The CAN mock models bounded receive FIFOs, broadcast, bus-off, TX failure, and frame drops. It does not model bit timing, arbitration latency, ACK errors, retransmission, or hardware error confinement; add these before using SIL to make bus timing claims.
- Mock physics and sensor injection check application responses to chosen values. They do not model hull leakage, real pressure transients, electrical brownouts, EMI, or analog sensor noise. Add calibrated plant scenarios as hardware data becomes available.
- Fake-HAL target checks verify that firmware requests expected startup and I/O operations. They do not emulate STM32 registers, Cube HAL state, interrupts, or pin electrical behavior; bench tests remain necessary.
- [Node 2 tests](tests/test_node2_control_board.c) cover a full command queue, heartbeat expiry with active valves and timer wraparound. The [bus fault tests](tests/test_sil_fuzz.c) check that a failed read preserves a queued stop. A full three-entry safety queue can still drop another frame. Measure the real bus load and verify the independent cutoff before relying on physical stop behavior.
- Extend sequence tests for sensor disconnects, stale readings and recovery from brownouts as the board owners define the expected responses.

Test the Pi Core bridge with the local simulator. The second command also
exercises the real X19-Core and X19-Surface messaging modules and needs
both sibling checkouts plus `pyzmq` and `protobuf`.

```powershell
python rov.py test --python-sil bridge --compact
python rov.py test --python-sil companion --compact
```

The companion test searches the worktree and its main checkout for siblings.
Use `X19_WORKSPACE_ROOT` to select a workspace or set `X19_CORE_DIR` and
`X19_SURFACE_DIR` for individual repositories. An invalid explicit path
fails the check so you can tell which sources were tested.

### Python SIL checks

The same command builds the simulator and runs the Python checks locally
and in Linux CI. Install the [test dependencies](docs/sil_simulation_guide.md#76-running-the-python-sil-suites)
first. For an ordinary desktop build omit `--preset sil-sanitize`.

```sh
python rov.py test --python-sil --preset sil-sanitize --compact
python rov.py test --python-sil dashboard -k reconnect --compact
python rov.py test --python-sil protocol --compact
python rov.py test --python-sil gateway --compact
```

The runner selects the executable from that build, ignores stale shell
filters and reports the Python test results directly. The full suite
requires at least 250 tests and results from every required module.
Every group fails on skipped tests, empty
selections or errors. Use `-k` for a literal substring of the test ID.
See the [simulation guide](docs/sil_simulation_guide.md) for the available
groups and separate X19-Core and X19-Surface bridge checks.

Run `python rov.py test --python-sil loopback --preset sil-debug --compact`
to repeat the Windows socket checks with just the Python standard library
and the native build tools. The Windows job also runs the mixer self-test. These
software checks leave the [hardware blockers](docs/target-integration-blockers.md) open.

### Simulation Architecture (`tests/mocks/`)

1. **Virtual Multi-Node CAN FD Bus (`mock_can.h` / `mock_can.c`)**:
   - In-memory CAN FD broadcast matrix connecting Node 1, Node 2, Node 3, and Pi Core simultaneously.
   - Per-node hardware RX FIFO queues with priority arbitration.
   - Fault injection: supports simulating Bus-Off states, mailbox exhaustion, dropped frames, and packet corruption.
2. **Virtual Board Support Package (`mock_bsp.h` / `mock_bsp.c`)**:
   - Discrete virtual time clock (`mock_bsp_advance_time_ms`) for deterministic stepping without sleep delays.
   - Eight DShot frames and a legacy pulse-width view of the signed throttle ramp.
   - 10-channel pneumatic solenoid bitmask monitoring (`mock_bsp_get_solenoid_mask`).
   - Floor leak probe contact injection (`mock_bsp_set_leak_probe`).
   - Hardware Emergency Brake trip tracking (`mock_bsp_is_emergency_brake_tripped`).
3. **Synthetic Sensor & Driver Injection (`mock_sensors.h` / `mock_sensors.c`)**:
   - Simulated depth, IMU and converter readings exercise the host firmware. The PMBus converter model is separate from the TPS25990 driver tests.
   - Verifies driver conversions (hydrostatic depth formula, power calculations, quaternion normalization) against exact mathematical baselines.

### Test coverage

The [SIL guide](docs/sil_simulation_guide.md#6-ctest-suite) lists the registered
host suites. A CTest manifest check keeps that table in sync. Run
`python rov.py test --python-sil companion --compact` from the
multi-repository workspace to exercise the X19-Core and X19-Surface
ZeroMQ/Protobuf path.

---

## 5. Communication, Safety & Hardware Abstraction Contracts

- **Master Parameters**: All physical bounds, vehicle power caps (1200W tether, 12.5A thruster cap), timing intervals, and CAN bitrates are strictly defined in [`shared/include/rov_parameters.h`](shared/include/rov_parameters.h).
- **Packet Serialization**: Standard packet packing and unpacking routines are in [`shared/include/rov_can_protocol.h`](shared/include/rov_can_protocol.h).
- **Safety State Machine**: Watchdog tracking and emergency break routines are in [`shared/include/rov_safety.h`](shared/include/rov_safety.h).
- **Unified Hardware Abstraction Layer (HAL Wrapper / BSP)**:
  - Application code (`app.c`, control loops, state machines) **must NOT** invoke low-level vendor HAL functions (`HAL_CAN_...`, `HAL_FDCAN_...`, `HAL_GPIO_...`) directly.
  - Use the [shared CAN interface](shared/include/can_interface.h). Board ports implement `can_poll()`. Control loops distinguish a delivered frame, a rejected entry, a failed read and an empty queue. Only `CAN_POLL_EMPTY` confirms the queue drained. The inline `can_receive()` helper remains available to observers that only need to know whether they received a frame.
  - All board-level utilities must use [`shared/include/bsp.h`](shared/include/bsp.h) (`time_get_ms()`, `delay_ms()`, `bsp_pwm_set_us()`, `bsp_solenoid_set()`, `bsp_leak_probe_read()`, `bsp_emergency_brake_trip()`).
- **Layer Boundaries are Enforced in CI**: `python tools/check_layers.py` fails when a lower layer includes a higher one, when vendor HAL headers or `HAL_*`/`LL_*` calls appear outside `boards/*/platform` and the node BSP/CAN transport files, or when application code includes board/CubeMX headers. Run it before opening a PR; `--self-test` verifies the checker itself.
  - STM32CubeMX generated `main.c` must ONLY contain a call to `app_main()` placed strictly inside `/* USER CODE BEGIN 2 */` / `/* USER CODE END 2 */`.

---

## 6. Contributing & Pull Request Rules

- **Zero-Vendor-HAL in Application Code**: PRs introducing direct `HAL_CAN_...` / `HAL_FDCAN_...` / `HAL_GPIO_...` calls inside node application code will be rejected during code review; use `can_interface.h` and `bsp.h`.
- **CI/CD Enforced**: All Pull Requests to `master` must pass automated cross-compilation with zero warnings (`-Wall -Wextra -Werror -Wpedantic`) and formatting checks.
- **Code Style**: Format code before submitting via `clang-format -i` (`.clang-format`).
- **Review Requirement**: All PRs must follow the [PR Template](.github/pull_request_template.md) and receive sign-off from Lead Engineer (Aman).
