---
name: cube-agentic-ai-mx2-generate-export
description: "Use when generating or exporting an STM32CubeMX2 project from an existing .ioc2: CMake and GCC by default, IAR (EWARM) or AC6 (Open-CMSIS) on request."
license: LICENSE.md
---
# Generate or export

Generate only when the user asks. Before the first MX2 call, read the Rules of the `cube-agentic-ai-mx2-create-or-configure-project` skill: they apply here. Reference: [command lines](https://dev.st.com/stm32cube-docs/stm32cubemx2/1.2.0/en/docs/markup/STM32CubeMX2_Command_Lines.html).

## Format and toolchain

Export one format with one toolchain. The default is the `CMake` format with GCC: use it without asking. `CMake` supports GCC only, so another toolchain needs another format:

- GCC (default): `<format>` `CMake`, target `.debug_GCC+<board>`; output `CMakeLists.txt`, `CMakePresets.json`, `cmake/`.
- IAR: `<format>` `EWARM` (native IAR project), target `.debug_IAR+<board>`; output `<name>.eww`, `project/<name>.ewp`.
- AC6: `<format>` `Open-CMSIS`, target `.debug_AC6+<board>`; output `<name>.csolution.yml`, `project/<name>.cproject.yml`.

Take the build target from `buildTargets`; use `.release_` only on request. For any other format or toolchain, run `ide-project list-available-toolchains-by-format` once, report the supported pairs and let the user choose. For several formats, warn that exports to the same folder overwrite each other's generated files, propose keeping `CMake` in the folder of the `.ioc2` and one subfolder per other format, and let the user decide; then run the generation once per format, each with its own `<dest>`.

## Check

First run `cube cube-agentic-ai-mx2-skill --check-generate -p "<ioc2>"`, also on a new project: the generation needs its `buildTargets`. If the last configuration call ended with this check, use its result. It returns `ready`, `problems`, `outputPath`, `format`, `buildTarget`, `halCore`, `systemInit` and `buildTargets`.

- `service-unavailable:<id>` or `no-build-target`: stop and report.
- `service-warning:<id>`: MX2 reports validation issues in that service. With FreeRTOS, `HALCore` warns until the HAL timebase is a timer: set it with the `cube-agentic-ai-mx2-create-or-configure-project` skill (FreeRTOS timebase in its `middleware-utilities-parts.md`). Otherwise report the warning and ask whether to generate anyway.
- `component-fixes-pending`: a utility or middleware lacks a component; complete it with the `cube-agentic-ai-mx2-create-or-configure-project` skill before generating.
- `service-disabled:<id>`: ask the user whether to enable it and continue, or to abort. To enable it: `cube --with 1.2.0 mx global-services enable <id> -p "<ioc2>" && cube --with 1.2.0 mx project save -p "<ioc2>"`.
- `export-not-configured`, `output-path-empty`, or a stored `format` or `outputPath` other than the chosen ones: nothing to do, the generation call sets them (`ready` stays false until then).

## Generation

Take `<target>` from `buildTargets` for the chosen toolchain. `<dest>` is the folder of the `.ioc2`, unless the user explicitly asks for another one; never infer another folder. Write the folder of the `.ioc2` as an absolute path, the `-p` path without its file name; never pass a relative path or a folder that you name, such as `generated_cmake`, even for a first generation: the build and debug connectors expect the CMake project next to the `.ioc2`. For IAR or AC6, replace `--format CMake` with `--format <format>`.

```bash
cube --with 1.2.0 mx ide-project generate -p "<ioc2>" --format CMake --destination "<dest>" --force --diff overwrite_with_backup --source include-packs-from-local --build-target "<target>" && cube --with 1.2.0 mx project save -p "<ioc2>"
```

The generation call also stores these export settings, except `--diff`, which MX2 never stores. Always pass every option: without `--build-target` generation can fail with `No toolchain defined`, and without `--force` it fails with `destination is not empty`, even on a first generation, as the folder of the `.ioc2` is never empty. `--force` is not an overwrite: it only allows a non-empty `<dest>`, and `--diff` alone decides which existing files change. Without `--diff overwrite_with_backup`, MX2 uses `keep_user`, which rewrites no existing file yet reports success: a configuration change never reaches the code, and later generations can skip the kept files too. With it, MX2 rewrites only the files whose generated content changes, `main.c` included, and keeps each file that it replaces or removes as `<file>_bckp`, replacing an earlier copy: report these copies. A file edited by hand stays as it is, without a copy, while its generated content does not change: do not ask about it, and do not delete, rename or edit it unless the user asks. If a generation fails, rule 8 applies, but each retry keeps every option: never drop `--diff` or pass another mode. Existing files in `<dest>` are not a conflict: do not ask, and do not delete other files or replace the project root.

## Validation

- Check the exit status and JSON. Run `ide-project status` only when the response reports a status issue.
- In `<dest>`, list each output folder once, not recursively (middleware trees are large), and confirm the output files of the format (see Format and toolchain) and the generated sources, and that `<ioc2>` still exists. MX2 generates an MX2/HAL2 tree, not the STM32CubeMX/HAL1 one: there is no `Core/Src`, `Core/Inc`, `Drivers/`, `*_hal_msp.c` or `*_it.c`. Example of a C5 CMake export: `main.c`, `generated/hal/mx_<peripheral>.c`, `generated/utilities/`, `user_modifiable/`, `stm32c5xx_drivers/`, `stm32c5xx_dfp/`, `utilities/`. When the project uses board part drivers, `generated/parts` must hold one `mx_<part>.h` header per part; a missing header means an unbound part, which MX2 does not report: bind it with the `cube-agentic-ai-mx2-create-or-configure-project` skill and generate again.
- In the same call, search the generated sources: `grep -rl --include="*.c" "information missing in CubeMX2 interface" "<dest>"`. MX2 writes this where a setting is missing and comments the code out, for example an ADC channel without a sequencer rank. If the request covers that setting, complete it with the `cube-agentic-ai-mx2-create-or-configure-project` skill and generate again; otherwise report it.
- For `CMake`, before a build, compare `cube cmake --version` (ST's CMake; never another `cmake`) with the generated `cmake_minimum_required`: the output can require CMake 3.30 or newer.
- Report the commands, format, toolchain, destination, success marker and artifact paths.
