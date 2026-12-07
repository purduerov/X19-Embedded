# CLI syntax, verified with `--help` on MX2 1.2.0

Every command is `cube --with 1.2.0 mx <group> <command> ...`. `-p` is `--project-path <.ioc2>`. Quote file and parameter paths with `"..."` and JSON with `'...'`; for PowerShell, see Shell forms. A JSON result has `status`; an error payload also exits non-zero. This list covers about 50 commands; use them as written, without any `--help` call. For any other command or option, run `cube --with 1.2.0 mx <group> [<cmd>] --help` (no backend): it prevails over the [command-line reference](https://dev.st.com/stm32cube-docs/stm32cubemx2/1.2.0/en/docs/markup/STM32CubeMX2_Command_Lines.html), which can differ from this version. Do not guess.

## Any series and package

Peripherals, modes, middleware, utilities, parameters and clock multiplexers depend on the series, and pins on the package. Read an identifier from the project unless the identifiers reference covers its series:

- Peripherals and modes: `peripherals list -p <ioc2>`; `peripherals view -p <ioc2> --peripheral <id>` (`modes`), never before an enable.
- Middleware and utilities: `middleware get-available-middleware`, `utilities get-available-utilities`.
- Parameters: `sw-config list-configurations`, then `--list-parameters` (rule 15 of the skill).
- Clocks: `clock get-clocks -p <ioc2> --format "id,type"` (type `multiplexor`); `clock list-possible-values`.
- Pins: `--check-pins` for the package; `pinout pin -p <ioc2> --pin <PIN> --short` for its possible signals.

## Conventions

- Enable a peripheral once, never with `--id`. Batch parameters per resource (PowerShell: Shell forms); set a parent before its children.
- Read a peripheral's `sw-config` parameters only after enabling it: before, every read fails with `No configuration found for <token>`.
- Chain the writes of a phase with `&&`, so that a failed write stops the phase before its save. Join independent reads with `;`, so that a failed read does not skip the next ones, and check the `status` of each result.
- Never write `exit` in a terminal command, in any shell: it closes the terminal.
- Never pipe or capture (`$(...)`) an MX2 call, nor redirect one in PowerShell: if it starts MX2, it waits until MX2 stops (up to 1 hour). Filter a file instead: `cube ... > "<f>" 2>&1` in Bash, `cmd /c 'cube ... > "<f>"'` in PowerShell.
- Clocks: enable the source, set the value, then run the solver. Multiplexers take the labels of `clock list-possible-values`.
- Middleware and utilities are enabled by readable name, never by id (`middleware-utilities-parts.md`).

## Shell forms

The examples use Bash syntax; they also run in Zsh (macOS) and Git Bash. In Zsh, quote globs: `"*.c"`. PowerShell differs in five forms:

- Gate: `a && b` becomes `a; if ($LASTEXITCODE -ne 0) { return }; b`, and `a && ( b; c )` becomes `a; if ($LASTEXITCODE -ne 0) { return }; b; c`.
- JSON: before PowerShell 7.3 (`$PSVersionTable.PSVersion`), a `"` in an argument is lost: never run `set-multiple-parameters`, even where a reference uses it; run one `set-parameter-value` per item, in order, in the same phase. Write a `"` in a value as `\"`: `-v '[\"LD2\"]'`. Recommend PowerShell 7.3+ or Bash to the user once, for the best experience. From 7.3, as in Bash.
- Existence: `[[ -e "<path>" ]]` becomes `Test-Path "<path>"`.
- Filter: `grep -oE '<re>' "<f>"` becomes `Select-String -Path "<f>" -Pattern '<re>' -AllMatches | ForEach-Object { $_.Matches.Value }`.
- Search: `grep -rl --include="*.c" "<text>" "<dir>"` becomes `Get-ChildItem "<dir>" -Recurse -Filter *.c | Select-String -SimpleMatch "<text>" -List | ForEach-Object Path`.

Read JSON with a parser, not with a text filter: `cube node -e '<script>'` in Bash and Zsh (the Node of `cube`, always installed; never assume another `node`), `ConvertFrom-Json` in PowerShell, where a `cube node -e` script loses its quotes before 7.3. On Windows, write paths inside a Node script as `C:/...`: Node reads `/tmp/...` as another folder than Git Bash.

## Project

- `project create-from-board --cpn <BOARD> --project-location <dir> --project-name <name> [--pack-name <p>] [--pack-version <v>] [--empty-project]`; `create-from-mcu --cpn <CPN>` has the same options. The result `data.ioc2Path` is `<dir>/<name>.ioc2`. The option `--overwrite` replaces an existing `<name>.ioc2` at the destination.
- `project save -p <ioc2>`
- `finder device list [--series <series>]` or `finder device list [--line <line>]` (do not use both filters)
- `finder device info --cpn <cpn>`

## Pinout, parameters, peripherals

- `pinout assign-signal -p <ioc2> --pin <PIN> --signal <SIGNAL>`: the payload's `currentConfiguration` is the evidence.
- `pinout remove-from-group -p <ioc2> --pin <PIN>`: takes a pin out of the default GPIO group (identifiers reference).
- `pinout pin -p <ioc2> --pin <PIN> --short`, `pinout assigned-pins -p <ioc2> --short`, `pinout all-pins -p <ioc2>`
- `peripherals list -p <ioc2> [--enabled] [--search <text>]`; `peripherals enable -p <ioc2> --peripheral <token> [--mode <mode>]`
- `sw-config list-configurations -p <ioc2>`; `sw-config list-available-parameters -p <ioc2> -r <resource> -d full` (values and possible values included)
- `sw-config set-parameter-value -p <ioc2> -r <resource> --parameter-path "<path>" -v <value>`
- `sw-config set-multiple-parameters -p <ioc2> -r <resource> --parameters '[{"path":"<p>","value":"<v>"}]'`, never with `--force` (it skips validation) nor before PowerShell 7.3
- `sw-config get-parameter-value|get-parameter-possible-values -p <ioc2> -r <resource> --parameter-path <path>` (one leaf path)
- `sw-config add-array-element -p <ioc2> -r <resource> --parameter-path "<array>" -e '{}'` adds a last item; `sw-config remove-array-element -p <ioc2> -r <resource> --parameter-path "<array>" -i <index>` removes one (from 0)

## Clocks, interrupts, DMA

- `clock set-value -p <ioc2> --id <id> --value <value>`; `clock set-values -p <ioc2> --ids "<id1>, <id2>" --values "<v1>, <v2>"`
- `clock list-possible-values -p <ioc2> --id <id>`; `clock solver-on-demand -p <ioc2>`; `clock get-clock-status -p <ioc2>`
- `nvic set-priorities -p <ioc2> -i "<IRQ>,<priority>,<sub>;<IRQ>,<priority>,<sub>"`; `nvic list-interrupts -p <ioc2>`
- `dma bind-resource -p <ioc2> -c <channel>` binds a MemToMem configuration only. DMA of a peripheral is set with its `sw-config` parameters.

## Middleware, utilities, components

- `middleware get-available-middleware -p <ioc2>`; `middleware enable-middleware -p <ioc2> -n <name>`
- `utilities get-available-utilities -p <ioc2>`; `utilities enable-utility -p <ioc2> -n <name>`
- `composer resolve-dependencies -p <ioc2> [-r optimistic|conservative]` matches the GUI's dependency resolution (default `optimistic`); run after configuration, then save.
- Do not use `add-component` for a dependency: `userAdded: true` keeps it after its parent is disabled.
- `composer list-project-fixes -p <ioc2>`; `composer add-component -p <ioc2> -c '<componentId>'` is only for user additions. MX2 resolves required `Device:` drivers at generation; if missing, enable the peripheral.
