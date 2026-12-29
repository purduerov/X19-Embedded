---
name: x19-firmware-workflow
description: >-
  Build, flash, and debug X19-Embedded firmware across Host SIL, STM32C542 vehicle nodes,
  and Nucleo bench boards (F411RE, F446RE, G474RE). Use when configuring CMake presets,
  checking offline images, reviewing ST-Link or USB DFU tasks, or using VS Code debug tasks.
---

# X19 Firmware Build, Flash & Debug Workflow

## 1. Host Software-in-the-Loop (SIL)

- Start with `python rov.py context <topic>` and `python rov.py check --host-only --compact`.
- Use `python rov.py test --compact`, `python rov.py test --suite safety --compact` or `python rov.py test -k heartbeat --compact`.
- Run `python rov.py test --python-sil --compact` for the Python suite or add `--preset sil-sanitize` for Clang sanitizers. Report `python rov.py test --target --compact` separately.
- **VS Code**: `Ctrl+Shift+B` -> `Build: Host SIL (Debug)` / `Test: Host SIL (Debug)`.

## 2. STM32C542 Vehicle Nodes Cross-Compilation

- The root `arm-c542-debug` preset builds Cortex-M33 libraries. For the Node 2 image, restore the ST packs as described in `docs/cubemx2_workflow.md` and use `python rov.py build control_board -b stm32c5_mx2`.
- Nodes 1 and 3 lack complete board configurations. Check `docs/target-integration-blockers.md` before enabling `X19_BUILD_NODE1_ROOT` or `X19_BUILD_NODE3_ROOT`.

## 3. Node 2 Nucleo Bench Target (STM32G474)

- **CLI (standalone)**: Run `cmake --preset Debug && cmake --build --preset Debug` inside `nodes/node2_control_board/`.
- Use `python rov.py build control_board -b g474` to compile. The G474 is development-only. Leave motor examples disabled and keep its bus separate from the C542 bus. Check timings offline with `python rov.py can timing`.

## 4. Flashing & Debugging

- Treat all four 12 V outputs as potentially live at power-up. Both `run` and `flash` can program hardware. The [VS Code guide](../../../docs/vscode-embedded-workflow.md) explains SWD selection and the limits of the USB DFU tasks.
- The CAN updater has no device implementation in this checkout. Validate a tagged G474 image offline with `python bootloader/tools/can_flash.py --check-only --json --target control_board --bin build/arm-m4-debug/boards/g474_nucleo/g474_node2_control_board_app.bin`. See `bootloader/README.md` for the build command.
- **Debugging**: Use `.vscode/launch.json` (`marus25.cortex-debug` for ST-Link hardware, `cppdbg` for `sil_bridge_server.exe`). Never install `stmicroelectronics.stm32-vscode-extension`.
