---
name: cube-agentic-ai-cli-project-housekeeping
description: List, install, deploy, add, update, or remove STM32Cube Agentic AI contexts (cube-agentic-ai-* bundles such as Sidekick, ST Docs, MX2, Programmer) and their services in a project, and find a relevant missing context when installed services cannot answer. Use instead of generic cube commands or skills for any cube-agentic-ai-* bundle request.
license: LICENSE.md
---
# STM32Cube Agentic AI Context Housekeeping

Use `cube-agentic-ai-routing` to select technical capabilities; use this skill to manage which Agentic AI contexts and services are available to this project. For any `cube-agentic-ai-*` bundle, this skill takes precedence over the generic STM32CubeCLI (`cube bundle ...`) skill.

Answer briefly. Do not explain why this skill or another was selected unless the user asks.

**Project = workspace.** Users may say "workspace" or "project"; both mean the project top folder passed as `<project_top_folder>` (usually the open workspace root) and its project-scoped locks and deployed artifacts. Neither term means machine state. This skill uses "project".

## List available services (fast path)

For "which services/contexts are installed, available, or deployed" and "what can they do", read the deployed `cube-agentic-ai-routing` skill once; it is generated from the project lock. Reply with one compact table (`context@version | service | purpose in a few words`) and no command output. Run `project-lock-show` only when the user asks to verify or the routing skill is missing. Add machine inventory (`machine-discovery --ai-only`) only when the user asks about the machine.

## Install is not deploy

- `cube bundle install <bundle>` only installs a bundle on the machine. Its skills, agents, and MCP servers are **not** available to the agent in this project.
- `cube agentic-ai setup --contexts <bundle>[,<bundle>...] --project-folder <project_top_folder>` creates a new project: it installs the bundles on the machine, resolves their declared dependencies, deploys all their services into the project, and reports readiness. It rejects a project that already has `.cube-ai/services-lock.json` (`SETUP_PROJECT_ALREADY_DEPLOYED`), so never propose it for a project that this skill manages, which is already deployed. Add `--dry-run` only when the user wants a preview. Relay `data.nextSteps`, the licenses, and the notices from its result.
- `cube agentic-ai project-add <bundle>[@version] <project_top_folder>` installs the bundle if needed, deploys it into the project, and regenerates routing. Use it for every request to install, deploy, add, or enable a `cube-agentic-ai-*` bundle in an existing project, with or without a pinned version, and to select services with `--services` or change the version of a deployed context. Follow it with `doctor --fix` (next bullet). Never propose `cube bundle install` for `cube-agentic-ai-*` bundles.
- Only `setup` and `doctor` resolve the requirements that a context declares (Python packages, tool bundles such as the STM32CubeMX2 application, VS Code extensions). `project-add`, `project-deploy` and `project-deploy-installed` never do: follow them with `cube agentic-ai doctor <project_top_folder> --bundles <bundle> --fix`, then relay its `data.nextSteps`.
- Give the user the `project-add` or `doctor --fix` command to run, because a machine installation may require license acceptance. Run it yourself only when the user asks you to. Always state in one sentence that installing on the machine is not deploying to the project.
- If an installed context fails because of its environment (a missing tool, extension, or Python package) or a service reports itself blocked, use `cube-agentic-ai-cli-doctor`.
- If the routing skill shows the context already deployed at another version, this is an upgrade or downgrade. Run three commands per context: `cube agentic-ai project-remove <bundle> <project_top_folder>` so no artifacts of the old version remain; `project-add <bundle>@<version> <project_top_folder>` with the services deployed before (`--services all` for a project created with `setup`, otherwise the service IDs that `project-lock-show` lists); then `cube agentic-ai doctor <project_top_folder> --bundles <bundle> --fix`, which installs what the new version needs (for ESW, its Python environment follows the project's earlier choice). The `data.nextSteps` of `doctor` give these commands ready to paste.
- Verify afterwards with `project-lock-show <project_top_folder>`.

Example for "install or deploy Sidekick 0.4.0 and ST Docs 0.5.0" when Sidekick 0.3.1 and ST Docs 0.3.0 are deployed in a project created with `setup`:

```text
cube agentic-ai project-remove cube-agentic-ai-sidekick-kb <project_top_folder>
cube agentic-ai project-add cube-agentic-ai-sidekick-kb@0.4.0 <project_top_folder> --services all
cube agentic-ai project-remove cube-agentic-ai-st-docs <project_top_folder>
cube agentic-ai project-add cube-agentic-ai-st-docs@0.5.0 <project_top_folder> --services all
cube agentic-ai doctor <project_top_folder> --bundles cube-agentic-ai-sidekick-kb,cube-agentic-ai-st-docs --fix
```

## Agentic AI context state

- **Catalog:** `cube agentic-ai show-catalog --short false` lists supported contexts with full descriptions and version constraints. The default short output omits those details.
- **Machine:** `cube agentic-ai machine-discovery --ai-only` lists installed AI-related bundles and excludes `OUT_OF_SCOPE` bundles.
- **Project:** `cube agentic-ai project-lock-show <project_top_folder>` shows the contexts and services deployed here.

Do not infer project deployment from machine installation, or the reverse.

## Installer bundle and the Cube project lock

`cube-agentic-ai-installer` is deployed like a context but is never recorded in the Cube project lock (`.settings/bundles.store.json`); it is tracked only in `.cube-ai/services-lock.json`. A bundle recorded in that lock pins the version `cube` runs inside the project, so a recorded installer would keep running an old `cube agentic-ai`.

- `project-add` reports `cubeProjectLockStatus`: `RECORDED` or `EXCLUDED`. `project-lock-show` lists the installer as a `connector` with its services-lock version; this is not drift.

## Connector upgrades and tool dependencies

Machine upgrades and project locks are independent. `machine-bootstrap` upgrades catalog
connectors but does not refresh tool versions pinned by an existing project; a fresh project
can resolve a newer installed version while the existing project stays stable.

Deployment JSON reports each tool dependency with `lockStatus` (`ADDED`, `UPDATED`, `UNCHANGED`,
or `REMOVED`) and `machineStatus` (`INSTALLED` or `REUSED`). When `newerInstalledVersion` is
present, a newer compatible machine version is not used because of the project lock. Explain
that lock stability is intentional and propose `cube bundle update --project` from the project top folder
when the user wants to refresh tool dependencies; ask before changing that project lock unless
the user already requested the update.

## Consult the installer manual

Consult the manual only when command behavior, lifecycle boundaries, lock semantics, target placement, or recovery steps are unclear; do not fetch it for every workflow. When needed, use `cube agentic-ai get-user-manual --format markdown` to get the Markdown folder path, then read only the relevant page. Use `--format tldr` for concise JSON guidance. Avoid `--format html` in agent workflows because it opens a browser.

- `index.md`: manual overview and page navigation.
- `concepts.md`: machine versus project state, bundle types, and ownership boundaries.
- `commands.md`: exact command syntax, options, outputs, and side effects.
- `project-housekeeping.md`: add, update, remove, and preset workflow choices.
- `lock-files.md`: project bundle lock and deployed-service lock state.
- `target-selection.md`: target names and where artifacts are placed.
- `troubleshooting.md`: error-code meanings and recovery actions.
- `usage.md`: end-to-end command examples.

## Add a missing context

1. Use `cube-agentic-ai-routing` to identify services for the user's intent. If it identifies applicable services, use them; do not search for an additional context just because alternatives may exist.
2. If no relevant service is identified, or the applicable services cannot answer, check for a missing context. Run `cube agentic-ai show-catalog --short false` and compare its full entries with `machine-discovery --ai-only` and `project-lock-show <project_top_folder>`. Find a relevant catalog service not deployed here; do not recommend unrelated contexts.
3. If a relevant context is absent or its version constraints appear stale, explain that the catalog is bundled with the installed installer release. Ask for explicit consent before running `cube bundle update cube-agentic-ai-installer`, which changes the machine-wide installer. After updating, start a fresh command invocation and rerun `show-catalog --short false`.
4. To check for a newer eligible context version, run `cube agentic-ai machine-bootstrap --dry-run --upgrade-installed-in-range true` and inspect for `WOULD_UPDATE`. The catalog's `versionSpec` is a constraint, not proof of a live newer release.
5. Before a service-scoped change, use `cube <bundle_name> --list-ai-services` when the installed bundle supports it to inspect its exact service IDs, names, and descriptions. For removal, only select IDs that `project-lock-show` confirms are deployed here. Never guess service IDs.
6. Explain why the context or update may help and whether it changes machine and project state. Get confirmation before installation, upgrade, or deployment unless the user already explicitly requested it; for a machine installation, follow **Install is not deploy**.
7. Select only relevant services with `--services <service-id,...>`. Pin `bundle@version` when reproducibility matters.
8. After applying the change, run `cube agentic-ai doctor <project_top_folder> --bundles <bundle> --fix` so the context gets what it needs, verify the deployment with `project-lock-show`, and recheck the routing catalog.

## Remove a project context

Use `cube agentic-ai project-remove <bundle_name> <project_top_folder>` to remove an Agentic AI context from this project. Use `--services` only for an explicitly requested partial removal, selecting only deployed service IDs shown by `project-lock-show`.

Never remove `cube-agentic-ai-installer` or its `cli.project-housekeeping` service during ordinary context cleanup. Remove it only when the user clearly asks to remove the installer housekeeping context itself; explain that this removes the project's housekeeping guidance.

`project-remove` removes project artifacts and updates the project lock. It does **not** uninstall the bundle from the machine. Never substitute machine-scope removal for a project-scoped request. If the user explicitly asks to uninstall a machine bundle, confirm that scope and check other projects first.

After removal, verify `project-lock-show` and the regenerated routing catalog. Do not claim that machine inventory changed.

If removal fails, do not assume it rolled back. Inspect the JSON `error.code`, warnings, and path details. `PROJECT_REMOVE_IO_FAILED` can mean some files were already deleted; inspect `failedPath`, `deletedPaths`, and `pendingPaths`. `SERVICES_LOCK_UNRELIABLE` means the lock is marked `integrity.state: UNRELIABLE`; `SERVICES_LOCK_UNRELIABLE_WRITE_FAILED` means partial deletion occurred but the stale-state marker could not be written. Stop further mutations, compare the actual project files with `services-lock.json`, and consult `troubleshooting.md` and `lock-files.md` from the installer manual before repairing state.
