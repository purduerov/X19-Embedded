# STM32CubeMX2 Workflow (`STM32C542CCT6` / HAL2)

The Node 2 Control Board (`STM32C542CCT6`) uses **STM32CubeMX2 (`1.2.0`)** and **STM32 HAL2** with a native CMake + GCC workflow.

## Prerequisites

- **STM32CubeMX2 (`1.2.0`)** (provides `cube` CLI and `stm32cubemx-application@1.2.0`)
- **STM32CubeCLT (`1.22.0`)** (`arm-none-eabi-gcc`, `ninja`, `STM32_Programmer_CLI`)

## What Is Committed vs. `.gitignore`d

- **Committed to Git:**
  - `boards/stm32c5_mx2/stm32c5_mx2.ioc2` (pin, clock, and peripheral source of truth)
  - `boards/stm32c5_mx2/main.c`, `main.h`, `user_modifiable/` (application & startup entry points)
  - `boards/stm32c5_mx2/CMakeLists.txt`, `CMakePresets.json`, `cmake/`, `generated/`
  - `.github/skills/`, `.github/instructions/`, `.cube-ai/` (ST CubeMX2 agentic skills)
- **Ignored by `.gitignore` (restored locally by `rov.py generate`):**
  - `stm32c5xx_dfp/`, `stm32c5xx_drivers/`, `arch/`, `utilities/` (~32 MB unmodified ST vendor packs)
  - `build/`, `.settings/`, `*_bckp`

**Rule:** Never hand-edit files inside `generated/`, `stm32c5xx_drivers/`, or `stm32c5xx_dfp/`. Make peripheral/pin changes via `STM32CubeMX2` (or `cube --with 1.2.0 mx ...`) and keep application code in `main.c` or user sources.

## Build the checked-in C542 firmware without regenerating it

For a clean checkout, use CMake 3.30 or newer, Ninja and Arm GNU with
`arm-none-eabi-gcc`, `arm-none-eabi-g++` and `arm-none-eabi-nm` on PATH.
From the repository root run

```sh
cmake -P cmake/restore_c542_packs.cmake
python rov.py build control_board -b stm32c5_mx2
```

The CLI uses `cube cmake` when available and otherwise runs `cmake --preset
debug_GCC_STM32C542CCT6` followed by `cmake --build --preset
debug_GCC_STM32C542CCT6` inside `boards/stm32c5_mx2`. Both paths use the
same Debug preset. There is no release preset for this project.

The [restore script](../cmake/restore_c542_packs.cmake) checks the project
versions and verifies SHA-256 for CMSIS 6.4.0, DFP 2.2.0, HAL drivers 2.2.0
and syscalls 2.0.2 from ST. It refuses to overwrite existing vendor folders.
Skip restore when the packs are already installed. This path uses the
checked-in generated HAL and the standalone syscalls and sysmem sources
from ST. Regenerate with CubeMX2 for pin, peripheral or component changes.

The final link runs [the symbol check](../cmake/check_firmware_symbols.cmake)
on `stm32c5_mx2.elf`, including both DMA interrupts and the TIM error callback.
The root M33 library preset does not produce this image. A successful link
cannot verify the physical cutoff, CAN timing, GPIO levels or watchdog behavior.

## After a pull

Build the checked-in project with the commands above. Regenerate with
`python rov.py generate stm32c5_mx2` only when changing the CubeMX2 project.
Inspect the generated diff and rebuild before reviewing the change.

**Treat all four 12 V outputs as potentially live at power-up.** Programming,
resetting and live debugging are separate bench operations. See the
[board blockers](target-integration-blockers.md) and
[C542 recovery limits](c542-recovery.md) before connecting a board.
The [editor and SWD guide](vscode-embedded-workflow.md#vehicle-programming-limits)
explains probe selection and its limits.

## Check RTT support offline

Compiling [platform_rtt.c](../boards/stm32c5_mx2/platform/platform_rtt.c) alone
does not guarantee a live terminal. The linker discards the unused RTT
control block in the current C542 Debug image. Check the final ELF for a
defined data symbol named `_SEGGER_RTT`. For example, in a POSIX shell run

```sh
arm-none-eabi-nm -n boards/stm32c5_mx2/build/debug_GCC_STM32C542CCT6/stm32c5_mx2.elf | grep ' [Dd] _SEGGER_RTT$'
python -m unittest tests.test_rov_monitor
```

No matching symbol means this image offers no terminal through that port.
The offline tests use simulated memory and serial ports.

## Live RTT behavior

**`monitor --rtt` writes to target RAM.** After displaying a batch it advances
the read offset of the C542 terminal ring over SWD. A second reader, reset
or reflash can race those operations. Stop monitoring before changing the
image. Serial monitoring uses a separate transport.

An explicit `--elf` must resolve one initialized `_SEGGER_RTT` symbol.
Without it the monitor checks the default Debug ELF, then scans the C542's
64 KiB SRAM if the symbol is unavailable. It rejects ambiguous matches,
known board model conflicts, invalid buffer addresses and incomplete reads.
It checks the live control block before and after reading the ring. These
checks cannot establish that the target is running the intended image.
