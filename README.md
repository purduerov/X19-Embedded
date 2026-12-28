# ROV-Embedded Firmware Repository

> **Purdue ROV — Modular Subsea Microcontroller Firmware Platform (Configured for X19 Subsea Vehicle)**  
> *Standardized across 100% of nodes on STM32C542CCT6 (Cortex-M33 @ 144 MHz with single-precision FPU, 2x FDCAN) running CAN FD @ 1 Mbps / 5 Mbps*

For the recommended VS Code build, host SIL, ST-Link dev-bench bring-up, and vehicle target workflow, see [VS Code embedded development](docs/vscode-embedded-workflow.md).

---

## 1. Subsystem Architecture Overview

| Node Name | Directory | Target MCU | Primary Responsibilities |
| :--- | :--- | :--- | :--- |
| **Node 1: Pi Shield** | `nodes/node1_pi_shield/` | STM32C542CCT6 (48-Pin) | BME280 leak & vacuum testing, INA237/226 5V monitor, GPIO leak traces, 10 Hz Leak stream (`0x210`), autonomous E-Stop (`0x001`). |
| **Node 2: Control Board** | `nodes/node2_control_board/` | STM32C542CCT6 (48-Pin) | 8x Thruster PWM (`TIM1`/`TIM8`), 1 kHz ramping (`TIM6`), 10-ch SMC solenoids, BMI270/LSM6DSOXTR IMU (SPI), MS5837 Depth (I2C), 100 Hz Nav stream (`0x200`). |
| **Node 3: Power Slab** | `nodes/node3_power_slab/` | STM32C542CCT6 (48-Pin) | Four 12 V converter channels and an independent logic rail. Power telemetry (`0x300`) and faults (`0x005`). [Physical control and sensing gaps](docs/board_findings.md#x19-power-slab-board-node-3) remain. |
| **PCIe USB Camera Hub** | N/A (Hardware Only) | Renesas UPD720201 + 4x USB2512 | Pure hardware PCIe-to-USB 3.0/2.0 hub powering 8x ExploreHD cameras. No standalone microcontroller or CAN interface. |
| **CAN Bootloader** | `bootloader/` | STM32C542CCT6 (Sector 0) | High-speed underwater firmware updating over CAN FD (5 Mbps data phase). |
| **Testing & R&D Sandbox** | `nodes/testing_and_rnd/` | STM32C542 (Dev/Nucleo) | Standalone STM32 + Raspberry Pi bench testing, bidirectional CAN FD ping-pong, and latency verification. |

---

## 2. Prerequisites & Toolchain Setup

Before running the `rov` CLI or compiling firmware, install the prerequisites for your host platform:

### macOS (Apple Silicon M1/M2/M3/M4 & Intel)

```bash
# 1. Install CMake, Ninja, and ARM GCC cross-compiler via Homebrew:
brew install cmake ninja arm-none-eabi-gcc

# 2. Install Python serial monitor dependency:
pip3 install -r requirements.txt
# (Optional: install CLI globally into environment: pip3 install -e .)

# 3. Flashing Tool (STM32CubeProgrammer):
# Download the macOS installer from ST:
#   https://www.st.com/en/development-tools/stm32cubeprog.html
# If macOS Gatekeeper blocks running SetupSTM32CubeProgrammer.app, strip the quarantine flag:
#   sudo xattr -cr ~/Downloads/SetupSTM32CubeProgrammer.app
# The 'rov' CLI auto-detects STM32_Programmer_CLI inside the application bundle.
```

### Windows (PowerShell / Command Prompt)

```powershell
# 1. Install CMake, Ninja, and ARM GCC (via Chocolatey or winget):
choco install cmake ninja gcc-arm-embedded
# Or install STM32CubeCLT (Command Line Toolchain):
#   https://www.st.com/en/development-tools/stm32cubeclt.html

# 2. Install STM32CubeProgrammer:
#   https://www.st.com/en/development-tools/stm32cubeprog.html

# 3. Install Python dependencies:
pip install -r requirements.txt
# (Optional: install CLI globally into environment: pip install -e .)
```

### Linux (Ubuntu / Debian / Raspberry Pi OS)

```bash
# 1. Install build tools, native compiler, and ARM cross-compiler:
sudo apt update && sudo apt install -y cmake ninja-build gcc-arm-none-eabi libnewlib-arm-none-eabi build-essential python3 python3-pip

# 2. Install Python dependencies:
pip3 install -r requirements.txt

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

# Optional: Install as an editable global/venv CLI tool (enables typing 'rov' anywhere):
pip install -e .
rov <command> [options]
```

---

### Command Reference

#### 1. `rov run` - Direct Target Execution, Flashing & Live Serial Monitor
Builds the specified target, programs it to the connected MCU via ST-Link SWD, and opens the live serial terminal (or executes natively on the host workstation if targeting `-b host`).

`rov run` supports positional target dispatch for single-file prototypes, standard nodes, and zero-argument runs:

```bash
# Rapid single-file testing (pass any .c file containing app_main() directly):
python rov.py run multinode_can.c
python rov.py run sandbox/multinode_can.c -b f411
python rov.py run sandbox/i2c_scanner.c -b g474

# Run standard vehicle node firmware:
python rov.py run control_board -b g474
python rov.py run pi_shield -b f411
python rov.py run power_slab -b f411

# Zero-argument invocation: auto-detects connected ST-Link dev board and runs its default node:
python rov.py run

# Execute scratch test code natively on the host PC (Host SIL simulation, no hardware needed):
python rov.py run multinode_can.c -b host

# Pass custom serial baud rate, explicit COM port, or auto-exit timeout:
python rov.py run multinode_can.c --baud 115200 --port COM4 -t 10.0
```

> [!NOTE]
> **Intelligent Board Auto-Detection**: When `-b / --board` is omitted, `rov` queries connected ST-Link debug probes to automatically identify the attached board (such as NUCLEO-F411RE or NUCLEO-G474RE) and matches its CDC Virtual COM Port.

#### 2. `rov build` - Standalone Firmware Compilation
Compiles the target ELF binary using CMake and Ninja without connecting to or programming hardware. Supports both positional `.c` files and named nodes:

```bash
# Build active node and board configured in rov.toml:
python rov.py build

# Compile scratch C files directly:
python rov.py build multinode_can.c -b f411
python rov.py build sandbox/i2c_scanner.c -b g474

# Cross-compile specific node for bench dev board:
python rov.py build control_board -b g474
python rov.py build pi_shield -b f411
python rov.py build control_board -b stm32c5_mx2

# Build in Release mode (-O2 optimizations, assertions disabled):
python rov.py build control_board -b g474 -p release
```

> [!TIP]
> **Compiler Caching (`ccache`)**: If `ccache` is installed on your PATH, `rov build` and CMake automatically route compilation through `ccache` to provide instantaneous incremental rebuilds across ARM cross-compiles and host SIL targets.

#### 3. `rov flash` - Direct Hardware Flashing
Compiles (if outdated) and flashes the ELF image to the target MCU using `STM32_Programmer_CLI` over SWD without launching the serial monitor:

```bash
# Flash scratch C file or node to connected hardware:
python rov.py flash multinode_can.c -b f411
python rov.py flash control_board -b g474
python rov.py flash pi_shield -b f411

# Program specific probe by hardware serial number:
python rov.py flash control_board -s 0673FF525655857067103637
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
Compiles and executes the host Software-in-the-Loop test suite via CTest:

```bash
# Run the full host SIL suite:
python rov.py test

# Filter tests by regex pattern:
python rov.py test -R "safety"
python rov.py test -R "pwm|watchdog"

# Filter by node or suite category:
python rov.py test --node control_board
python rov.py test --suite safety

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

#### 7. `rov check` - Environment & Toolchain Doctor
Verifies that all required host compilers, CMake, Ninja, STM32CubeProgrammer, clang-format, ccache, and Python dependencies are reachable and ready:

```bash
python rov.py check
```
Example output:
```text
X19 Embedded - build and flash prerequisites
=============================================
  [ ok ]   cmake                  cmake version 4.3.1
  [ ok ]   ninja                  1.13.2
  [ ok ]   arm-none-eabi-gcc      arm-none-eabi-gcc.EXE (GNU Tools for STM32 14.3...)
  [ ok ]   STM32_Programmer_CLI   C:\ST\STM32CubeCLT_1.22.0\STM32CubeProgrammer\...
  [ ok ]   python                 3.14.0
  [ ok ]   pyserial               3.5
  [ ok ]   streamlit              dashboard UI can be tested
  [ ok ]   clang-format           clang-format version 22.1.3
  [ ok ]   ccache                 compiler cache for fast rebuilds across targets

All required tools are present.
```

#### 8. `rov can` - Unified CAN Bus Tooling (Real & SIL Bridge)
Sniffs, monitors, and stimulates the vehicle CAN FD bus across physical hardware interfaces (`can0` via SocketCAN or python-can) and simulated virtual buses via the Host SIL bridge (`--sil`):

```bash
# Sniff and decode live vehicle CAN frames on physical interface:
python rov.py can sniff -i can0

# Sniff traffic on simulated Host SIL bridge server:
python rov.py can sniff --sil localhost:8765

# Broadcast emergency stop frame (CAN ID 0x001):
python rov.py can estop -i can0
python rov.py can estop --sil localhost:8765

# Command thruster PWM pulses (auto-reverts to 1500 us neutral on termination):
python rov.py can pwm 1550 -i can0
python rov.py can pwm 1500 1550 1600 1500 1500 1500 1500 1500 --sil localhost:8765

# Send arbitrary raw CAN frame (CAN ID + hexadecimal payload):
python rov.py can send 0x100 0102030405060708 -i can0
```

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

- The F446 CAN1 and software I2C buses share PB8 and PB9. Use `rnd` to scan with CAN disabled. The F411 lacks CAN.
- Only the control board has a C542 CubeMX2 build. F401 and G431 probes are recognizable but have no matching firmware in this checkout.
- Use `-p release` on M4 and host builds to select the release tree. Use `-f path/to/file.c` for a custom sandbox source. A missing output stops the command before programming.
- The separate `nodes/testing_and_rnd/Projects` project and the root F4 targets use `boards/f411_nucleo/platform/`. Both G474 builds use `boards/g474_nucleo/platform/`. See [target limitations](docs/target-integration-blockers.md) before connecting hardware.

---

## 4. Software-in-the-Loop (SIL) Host Testing (Zero-Hardware Simulation)

Developers can compile and execute the shared application logic, protocol code, and host-testable drivers natively on Linux, Windows, or macOS. SIL substitutes mock CAN, BSP, and sensor interfaces for the target peripherals. It does not build or validate STM32 startup code, vendor HAL integration, peripheral timing, or electrical behavior; use the cross-compile and hardware bench checks for those layers.

### Running the Test Suite Locally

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
- Add command sequence/property tests for heartbeat expiry while pneumatics are active, CAN RX FIFO saturation, sensor disconnect/stale samples, timer wraparound, and recovery after brownout. Record expected safety behavior for each scenario before treating it as a pass criterion.

The Python Pi Core bridge test is separate from CTest. Run it after building the host bridge server and installing the Core Python dependencies:

```powershell
python tests/sil_companion_bridge/test_full_system_sil.py
```

When the embedded repository is opened from a separate worktree, the bridge test locates the sibling repositories automatically. Set `X19_WORKSPACE_ROOT` to the multi-repository workspace root, or set `X19_CORE_DIR` and `X19_SURFACE_DIR` explicitly if the repositories use another layout.

### Python SIL Verification in CI

The `build_and_lint.yml` workflow runs the Python SIL surface as a **blocking** step. After the native build it points `X19_SIL_SERVER` at the freshly built `sil_bridge_server` and runs the dashboard, stimulus-CLI, protocol round-trip, and per-node integration suites under `tests/sil_stimulus/`, preceded by a syntax gate over the dashboard, companion-bridge, and stimulus sources. `streamlit` is the only third-party package those suites need. The companion-bridge test needs `pyzmq`, `protobuf`, and the sibling `X19-Core`/`X19-Surface` checkouts, so it is executed from the multi-repository workspace instead.

Every server-backed test skips cleanly when the native engine is missing, and `python -m unittest` still exits 0 on a skip, so the CI step does not trust the exit code alone: it counts the results and fails when fewer than 250 tests reported `ok` or when anything skipped at all.

[`docs/sil_simulation_guide.md`](docs/sil_simulation_guide.md) documents the working commands, the deadman and arming semantics, the exit-status contract, and how to tell a real pass from a silent skip.

Target-only startup, pin, FDCAN, and hardware sensor integration blockers are tracked in [`docs/target-integration-blockers.md`](docs/target-integration-blockers.md).

### Simulation Architecture (`tests/mocks/`)

1. **Virtual Multi-Node CAN FD Bus (`mock_can.h` / `mock_can.c`)**:
   - In-memory CAN FD broadcast matrix connecting Node 1, Node 2, Node 3, and Pi Core simultaneously.
   - Per-node hardware RX FIFO queues with priority arbitration.
   - Fault injection: supports simulating Bus-Off states, mailbox exhaustion, dropped frames, and packet corruption.
2. **Virtual Board Support Package (`mock_bsp.h` / `mock_bsp.c`)**:
   - Discrete virtual time clock (`mock_bsp_advance_time_ms`) for deterministic stepping without sleep delays.
   - 8-channel ESC PWM monitoring (`mock_bsp_get_pwm_us`) to verify 1 kHz slew-rate ramping and failsafe neutrality.
   - 10-channel pneumatic solenoid bitmask monitoring (`mock_bsp_get_solenoid_mask`).
   - Floor leak probe contact injection (`mock_bsp_set_leak_probe`).
   - Hardware Emergency Brake trip tracking (`mock_bsp_is_emergency_brake_tripped`).
3. **Synthetic Sensor & Driver Injection (`mock_sensors.h` / `mock_sensors.c`)**:
   - Inject synthetic physics into Bosch BME280, TE MS5837-30BA, TI INA226/237, ST/Bosch 6-axis IMUs, and TI TPS25990 PMBus bricks.
   - Verifies driver conversions (hydrostatic depth formula, power calculations, quaternion normalization) against exact mathematical baselines.

### Test coverage

The [SIL guide](docs/sil_simulation_guide.md#6-ctest-suite) lists the registered
host suites. A CTest manifest check keeps that table in sync. Run
`python tests/sil_companion_bridge/test_full_system_sil.py` from the
multi-repository workspace to exercise the X19-Core and X19-Surface
ZeroMQ/Protobuf path.

---

## 5. Communication, Safety & Hardware Abstraction Contracts

- **Master Parameters**: All physical bounds, vehicle power caps (1200W tether, 12.5A thruster cap), timing intervals, and CAN bitrates are strictly defined in [`shared/include/rov_parameters.h`](shared/include/rov_parameters.h).
- **Packet Serialization**: Standard packet packing and unpacking routines are in [`shared/include/rov_can_protocol.h`](shared/include/rov_can_protocol.h).
- **Safety State Machine**: Watchdog tracking and emergency break routines are in [`shared/include/rov_safety.h`](shared/include/rov_safety.h).
- **Unified Hardware Abstraction Layer (HAL Wrapper / BSP)**:
  - Application code (`app.c`, control loops, state machines) **must NOT** invoke low-level vendor HAL functions (`HAL_CAN_...`, `HAL_FDCAN_...`, `HAL_GPIO_...`) directly.
  - All communication must use the shared transport interface defined in [`shared/include/can_interface.h`](shared/include/can_interface.h) (`can_send()`, `can_receive()`, `can_init()`).
  - All board-level utilities must use [`shared/include/bsp.h`](shared/include/bsp.h) (`time_get_ms()`, `delay_ms()`, `bsp_pwm_set_us()`, `bsp_solenoid_set()`, `bsp_leak_probe_read()`, `bsp_emergency_brake_trip()`).
- **Layer Boundaries are Enforced in CI**: `python tools/check_layers.py` fails when a lower layer includes a higher one, when vendor HAL headers or `HAL_*`/`LL_*` calls appear outside `boards/*/platform` and the node BSP/CAN transport files, or when application code includes board/CubeMX headers. Run it before opening a PR; `--self-test` verifies the checker itself.
  - STM32CubeMX generated `main.c` must ONLY contain a call to `app_main()` placed strictly inside `/* USER CODE BEGIN 2 */` / `/* USER CODE END 2 */`.

---

## 6. Contributing & Pull Request Rules

- **Zero-Vendor-HAL in Application Code**: PRs introducing direct `HAL_CAN_...` / `HAL_FDCAN_...` / `HAL_GPIO_...` calls inside node application code will be rejected during code review; use `can_interface.h` and `bsp.h`.
- **CI/CD Enforced**: All Pull Requests to `master` must pass automated cross-compilation with zero warnings (`-Wall -Wextra -Werror -Wpedantic`) and formatting checks.
- **Code Style**: Format code before submitting via `clang-format -i` (`.clang-format`).
- **Review Requirement**: All PRs must follow the [PR Template](.github/pull_request_template.md) and receive sign-off from Lead Engineer (Aman).
