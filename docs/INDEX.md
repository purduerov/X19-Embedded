# X19-Embedded Documentation Index

Use this index to locate authoritative documentation on demand instead of loading full docs into context.

- [GitHub issue review and handoff](github-issue-review.md) covers the December 2026 audit, unresolved hardware hazards, migration notes and verification commands.

## Hardware & Silicon Ground Truth

- [board_findings.md](board_findings.md) covers the September schematic audit and the Power Slab wiring risks. For the revised Node 2 board use the pin map below.
- [node2_control_board_pinout.md](node2_control_board_pinout.md) — **Source of truth** for Node 2 Control Board (STM32C542CCT6, KiCad commit `22fabc2`) full 48-pin map, peripheral summary, and hardware verification checklist.
- [node2_thruster_bringup.md](node2_thruster_bringup.md) — **1-page bench bring-up runbook** for Node 2 STM32C542 DShot300 + FDCAN1 end-to-end thruster testing.
- [datasheets/DS_stm32c542cc.pdf](datasheets/DS_stm32c542cc.pdf) — Official STMicroelectronics STM32C542xx datasheet (`DS15135 - Rev 2`: 256 KB Flash, 64 KB SRAM, LQFP-48 pinout and AF tables).
- [Target integration blockers](target-integration-blockers.md) covers missing Node 1 and 3 CubeMX projects, CAN timing, physical cutoff and sensor integration.
- [Node 2 recovery constraints](c542-recovery.md) compares ST's ROM boot pins with the vehicle transceiver and lists the open recovery decisions.
- [dshot_hardware_architecture.md](dshot_hardware_architecture.md) — DShot thruster timer/DMA hardware architecture.
- [pinout_mappings.md](pinout_mappings.md) — Legacy STM32G431CB pinout table (check `board_findings.md` before assuming STM32C542 pin assignments).

## Simulation & Developer Workflows

- [F4 bench images](f4-bench.md) covers F411 and F446 selection, offline device checks and CubeMX ownership.

- [Offline end-to-end tests](../TEST_INFRA.md) covers isolated builds, loopback tests and strict JSON reports.
- [G474 application images and host protocol](../bootloader/README.md) covers the development layout, preflight checks and proposed CAN transfer.

- [cubemx2_workflow.md](cubemx2_workflow.md) — STM32CubeMX2 (`1.2.0`) + HAL2 teammate workflow (`rov.py generate stm32c5_mx2`, build, flash, and `--rtt` monitor).
- [sil_simulation_guide.md](sil_simulation_guide.md) — Host SIL simulation architecture, Python dashboard/stimulus, and Streamlit version contract (`streamlit>=1.40,<2`).
- [vscode-embedded-workflow.md](vscode-embedded-workflow.md) — VS Code tasks, launch configs, and STM32 debugging setup.

## Design Specs & Plans

- `docs/superpowers/specs/` — Architecture & design specifications (SIL dashboard, board-agnostic `.ioc` architecture, injected I2C bus drivers, Node 1 rail telemetry).
- `docs/superpowers/plans/` — Step-by-step implementation plans corresponding to the specs above.

## Institutional Memory

- [lessons.md](lessons.md) — Structured Episodic & Semantic log of hardware errata, build traps, dead ends, and verified fixes (`python rov.py memory search <query>`).
- [REPO_MAP.md](REPO_MAP.md) — Auto-generated compact index of public header types and function signatures (`python rov.py map`).
- [harness_evals.md](harness_evals.md) — 5-case regression rubric for validating harness, skill, and hook changes.
