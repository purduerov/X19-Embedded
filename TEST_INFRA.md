# Offline end-to-end tests

Use the launcher from the repository root. It copies the current source files,
including local edits and installed C542 packs, to a temporary directory. Each
run starts with empty build trees. Temporary boards, generated scaffolds,
scratch programs and CMake caches stay in that copy. Running the individual
modules with unittest bypasses that workspace isolation.

## Setup

Use Python 3.11 or later, or Python 3.10 with tomli. Put native C and C++
compilers, Ninja, CMake 3.30 or newer and the Arm GNU toolchain on PATH. Allow
local TCP connections to 127.0.0.1. CI uses Python 3.14.

```sh
python rov.py check --build-only
python -m unittest tests/test_e2e_runner.py
```

The first command checks for the build tools without requiring a programmer
or pyserial. The second checks the isolation and reporting rules. For a clean
checkout, restore the pinned C542 packs once before running the full suite.
This download is the only step here that needs internet access.

```sh
cmake -P cmake/restore_c542_packs.cmake
```

See the [CubeMX2 guide](docs/cubemx2_workflow.md) for the pack cache and
existing installations. The runner leaves the checkout's packs alone.

## Run the suite

```sh
python tests/e2e/run_all.py --strict
python tests/e2e/run_all.py --tier 2 -v
python tests/e2e/run_all.py -k can_sil_bridge --strict --json
```

Use `-k` for a case-insensitive literal substring of the full test ID.
Verbose output goes to stderr. With `--json`, stdout contains a single
report with overall totals, per-tier results and individual records including
failure tracebacks and skip reasons. Check the process exit code as well.

An empty selection, all tests skipped, import error or failure returns a
nonzero exit code. An unfiltered run also fails if any selected tier is empty.
Without the packs, the C542 cross-build reports a skip. CI uses `--strict`
to make **every** skip a failure. To reproduce a CI failure, rerun its test ID
with `-k`, `--strict` and `-v`.

## Coverage and boundaries

| Tier | What it exercises |
| --- | --- |
| 1 | CLI dispatch, scratch builds, board discovery, native CTest, F411, F446, G474 and C542 cross-builds, CAN framing |
| 2 | Invalid inputs, compile and link errors, timeouts, port collisions and missing board files |
| 3 | Flag combinations, custom boards and CAN transport over TCP |
| 4 | Multi-step scratch and board workflows, time sync, telemetry and emergency-stop scenarios |

The subprocess helper permits builds, host tests, the build prerequisite check
and specific help requests. Device selection, programmer arguments, serial
monitoring, CubeMX discovery and Linux SocketCAN use test doubles. The CAN CLI
uses the real codec and a private loopback peer. Tests pass no commands to a
probe, physical CAN interface or remote peer. Keep new hardware-facing cases
inside those fixtures and add a guard test when extending the allowlist.

The separate [SIL checks](docs/sil_simulation_guide.md) drive the native
vehicle model. Track electrical gaps with the
[target readiness checks](docs/target-integration-blockers.md). Treat all four
12 V outputs as potentially live at power-up.
