# X19 Embedded Subsystem Guidelines

This repository contains the X19 vehicle firmware, shared protocols, drivers
and software-in-the-loop (SIL) tests. **Treat all four 12 V outputs as
potentially live at power-up.** Read [the hardware blockers](docs/target-integration-blockers.md)
before planning bench work. No host check establishes physical cutoff.

## Architecture & Documentation Index

- **One-Way Dependency Graph**: `app (nodes/*/Core/Src/app.c)` -> `services` -> `drivers` -> `shared`. Platform code (`boards/*/platform`, `bsp.c`, `can_f4.c`) may include `shared` and vendor HAL, never `drivers`/`services`/`app`.
- **Hardware, MCU & Node Specs**:
  - [README.md](README.md) — Node overview, MCU standardization, and bus architecture.
  - [docs/board_findings.md](docs/board_findings.md) — Ground-truth STM32C542CCT6 silicon specs and schematic pinout audit.
  - [docs/INDEX.md](docs/INDEX.md) — Full documentation index (hardware errata, SIL guide, VS Code workflow, design specs/plans).
  - [docs/REPO_MAP.md](docs/REPO_MAP.md) — Auto-generated public header symbol map (`python rov.py map`).
  - [docs/lessons.md](docs/lessons.md) — Institutional memory and decision log (`python rov.py memory search <topic>`).

## Core Developer Commands (`python rov.py ...`)

| Need | Command |
| --- | --- |
| Branch, edits, source locations and a focused check | `python rov.py context <topic>` |
| Native prerequisites or cross-build dependencies | `python rov.py check --host-only --compact` or `python rov.py check --build-only --json` |
| Boundaries, firmware invariants and formatting | `python rov.py lint --format-check --compact` |
| Native tests or one Unity case | `python rov.py test --compact` or `python rov.py test -k heartbeat --compact` |
| Python checks with a fresh simulator | `python rov.py test --python-sil --compact` or `python rov.py test --python-sil dashboard -k reconnect --compact` |
| Startup and board readiness, reported separately | `python rov.py test --target --compact` |
| C542 Node 2 build with restored ST packs | `python rov.py build control_board -b stm32c5_mx2` |
| Offline CAN timing | `python rov.py can timing` |
| Prior decisions | `python rov.py memory search <topic>` |

Use `--preset sil-sanitize` for native Clang sanitizer builds. The Python
SIL suite rejects skipped checks. See the [simulation guide](docs/sil_simulation_guide.md)
for dependencies. For machine-readable lint output use `--json`.

`build` compiles. `run` can flash hardware. The G474 is development-only.
Keep its motor examples disabled and its bus separate from the C542.
The [CAN updater](bootloader/README.md) has an offline `--check-only`
mode for tagged G474 application images. There is no device updater here.

For an isolated simulator you already own, the transport goes before
the action, as in `python rov.py can --sil :8765 sniff -t 2`. Omission
of `--sil` selects SocketCAN. Even a new SIL observer displaces the current
TCP client.

## Critical Safety, Assumptions & Architectural Rules

- **Always State Assumptions Explicitly**: Before acting or alongside every answer, explicitly state any assumptions made (target board/MCU, pinout, build preset, protocol/unit semantics, or ambiguous requirements). Never silently guess hardware or pin assignments; check `docs/board_findings.md` and `docs/lessons.md` first.
- **Zero ST HAL in Application Code**: Never call `HAL_*` / `__HAL_*` / `LL_*` outside platform code; use `shared/include/bsp.h` and `shared/include/can_interface.h`. (Mechanically enforced by `rov.py lint`.)
- **CubeMX Trampoline**: Generated `nodes/*/Core/Src/main.c` must ONLY call `app_main()` inside `/* USER CODE BEGIN 2 */`.
- The `pwm` CLI and CAN ID `0x100` use signed throttle from −1000 to +1000 with zero for stop. Only the legacy PWM view uses 1500 µs for neutral. After more than 250 ms without a valid thrust command, Node 2 requests neutral and clears solenoid commands. A stop request, simulated brake readback and physical power cutoff are different observations.
- **No Dynamic Allocation or Blocking Delays**: Never use `malloc`/`calloc`/`realloc`/`free` or `HAL_Delay()` in non-platform firmware.
- **Formatting & Hygiene**: Format C/C++ with `.clang-format`; never use emojis in code, comments, or docs; never leave root `.ioc` or `*(1)*` duplicate files.
- **Compact Tool Output**: Always pass `--compact` to `rov.py test`/`lint`, and filter large CLI outputs (`cube --list*`, `gh pr diff`, `gh issue list`, `cmake`) with `--stat`/`--jq` or `Select-Object -First 25` / `Select-String`.

## On-Demand Repo Skills (`.agents/skills/`)

- `x19-firmware-workflow`: CMake presets, flashing (ST-Link / DFU / CAN bootloader), and VS Code debugging.
- `x19-cubemx-and-layers`: Safe `.ioc` regeneration (`rov.py generate`), trampoline, and layer boundaries.
- `x19-sil-and-i2c-drivers`: Injected `rov_i2c_bus_t` drivers, SIL bridge stimulus, and CTest filtering.
- `x19-knowledge-capture`: End-of-task reflection, `rov.py memory add/distill/prune`, and invariant promotion.
