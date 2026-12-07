---
name: cube-agentic-ai-cli-doctor
description: Check and repair what STM32Cube Agentic AI contexts (cube-agentic-ai-* bundles) need to work in a project - missing bundles or tools, VS Code extensions, Python packages, host prerequisites. Use when a context command fails because something is missing, when a service reports itself blocked, or when the user asks to check the installation or why a context does not work.
license: LICENSE.md
---
# STM32Cube Agentic AI Installation Doctor

Use this skill when a context cannot do its job because of its environment, not because of the request. Do not use it to add or remove contexts; use `cube-agentic-ai-cli-project-housekeeping` for that.

Answer briefly. This skill only reads the installation unless the user approves a repair with `--fix`.

## When to use

- A command of a context fails because a bundle, tool, VS Code extension, or Python package is missing.
- A service reports itself as blocked (for example the debug service cannot flash).
- The user asks to check the installation, or asks why a context does not work.

## Check

1. Run `cube agentic-ai doctor <project_top_folder> --bundles <bundle>` for the context concerned. Omit `--bundles` to check every deployed context. `<project_top_folder>` is the open workspace root. When the project is opened in VS Code and you do not know its profile, ask the user for the exact name of the VS Code profile before the run, and add `--vscode-profile "<name>"`, including for the Default profile (pass its confirmed name, for example `Default`). Omit the option only when the user chooses a manual extension check. Never guess the name.
2. Read `data.readiness`, `data.blockedServices`, `data.contexts`, `data.skipped`, `data.nextSteps`, `data.vscodeCheck` when present, and `data.fixes`.
3. Reply with one list that merges the unmet requirements, the blocked services and the skipped contexts: item, what it blocks, what to do. Leave out the requirements that are met.

`data.readiness` counts a skipped context as `ACTION_REQUIRED`, but it covers only the contexts that were checked. A context in `data.skipped` was not checked: `NOT_INSTALLED` (not on the machine), `NOT_DEPLOYED` (not in this project), `BUNDLE_VERSION_NOT_PRESENT_ON_MACHINE` (an error: the version deployed here was removed from the machine, so its scripts and catalog may be missing; its line in `data.nextSteps` offers `cube bundle install <bundle>@<deployed version>` to restore it, or the `project-remove` then `project-add ... --services all` commands to move to the latest installed version; ask once before running either) or `AI_METADATA_INVALID` (reinstall the bundle). A checked context with the warning `NOT_LATEST_MACHINE_VERSION` works, but a newer version is installed on the machine: offer the replacement commands of its line in `data.nextSteps`, and do not insist. Give the matching line of `data.nextSteps`, which names the command. Do not run `cube agentic-ai setup` for these: setup never moves a deployed context.

## Repair

Handle each unmet requirement according to its kind:

- **Dependency the installer can resolve** (a bundle, a tool): tell the user what will be installed and ask once. When the user agrees, run the same command with `--fix`, then retry the action that failed. Never run `--fix` without that agreement.
- **Prerequisite** (a program or setting the installer cannot provide): give the remediation text and its URL as reported. Do not try to install it.
- **VS Code extension**: after the user approves repair and supplies the exact profile name, run the same doctor command with `--fix --vscode-profile "<name>"`. Doctor verifies the profile and installs missing declared extension dependencies; never add `--force`. Read `data.vscodeInstall` and `data.fixes`. A missing profile or unavailable `code` makes extension state unknown, not missing: do not create or try another profile automatically. Ask the user to run Developer: Reload Window after installation. Without an explicit profile, `--fix` leaves extensions manual; use the returned commands only when the user chooses manual installation. Run `openCommand` only when the user asks to open the project in that profile.
- **Python packages of the Embedded Software context**: `--fix` installs them into the Python chosen for this project, which is saved under `.cube-ai/esw-python/`; a new ESW version reuses the project's earlier choice. When the fix fails, relay its message: a certificate or timeout failure means pip needs the user's network settings (certificate authority, package mirror, timeout). The Python of a project is chosen when `setup` creates the project; `setup` refuses a deployed project, so do not offer it to change that choice.

After a repair, report its checked state in one line. A read-only rerun with the same explicit profile checks installation again. Without an explicit profile, extensions remain manual; that does not undo a successful repair.

## Rules

- Never edit the project state (lock files, deployed artifacts, VS Code settings) from this skill.
- Report a blocked service as blocked, with the reason the doctor gives; do not suggest a workaround that the doctor does not list.
- `data.readiness` is `READY`, `CHECK_MANUALLY` or `ACTION_REQUIRED`. Say the declared requirements passed only when `data.readiness` is `READY`, `data.skipped` is empty, and `data.contexts` is non-empty. Do not equate this with operational build/debug or AI-tool readiness. If there are no contexts, report that and follow `data.nextSteps` instead of saying the project is ready.
- With an explicit profile, read-only doctor lists installed extensions: `satisfied` means installed, `unmet` means absent from a complete inventory, and `unknown` means the inventory could not be read reliably. `data.vscodeCheck.status: PROCESSED` means the inventory was read, not that every extension is installed. `scope: "installation-only"` and `runtimeChecked: false` explicitly exclude extension enablement, activation, project setup completion and AI/MCP tool availability. Keep the owning build/debug skills' runtime, completion, trust and approval gates. Do not request installation or a reload just because this audit ran.
- Without an explicit profile, extension checks stay manual. Never infer the profile from the active window or switch profiles automatically. With `--fix` and a named profile, use the returned extension repair outcomes as installation evidence only.
