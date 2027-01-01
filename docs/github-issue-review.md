# X19 firmware issue review and handoff

**Updated 30 December 2026 · [PR #341](https://github.com/purduerov/X19-Embedded/pull/341) · Software review only. No hardware was flashed, powered or actuated during this review.**

## Where to resume

**Treat all four 12 V outputs as potentially live at power-up.** The three
[board acceptance gaps](#read-before-connecting-hardware) are still open.
G474 is a development board. Leave the motor examples disabled and keep
its CAN FD bus separate from C542.

From a clean clone of `purduerov/X19-Embedded`, run `gh pr checkout 341`.
Check `git status -sb` and `gh pr checks 341` before resuming. The branch is
`fix/issue-review-remaining`. Start with the [fresh PC commands](#fresh-pc)
and the [latest results](#30-december-software-verification). Use a fresh
build tree. Local logs, toolchains, generated images, vendor packs and
sibling checkouts do not travel with Git.

Run `./rov context 341` to find these sections offline. Use a number such
as `./rov context 174` for the archived finding and any indexed follow-up.
On Windows, use `.\rov.bat context 341`. Check GitHub for live issue status.

**Rebuild older images.** The [F411 and F446 bench targets](f4-bench.md)
previously used the same F446 image. Old G474 `_app.bin` files lack the
[node and length record](../bootloader/README.md). Offline verification
checks the linked image. A device updater and a verified
[C542 recovery path](c542-recovery.md) remain outstanding.

### Original review scope

The first 41 commits are [already on master](https://github.com/purduerov/X19-Embedded/compare/0278e62...23c2c44). GitHub accepted the direct push and reported a bypass of its PR and required-check rules. The [first run](https://github.com/purduerov/X19-Embedded/actions/runs/52256207029) failed on a stale generated API map. Commit `8722b79` regenerated it and the [next run passed](https://github.com/purduerov/X19-Embedded/actions/runs/52257010885). Commit `a5213ed` removes the duplicate Python APIs. This PR also contains this handoff. It is left open for transfer, with no automatic merge.

Use `git log --oneline 0278e62..HEAD` to see the work. Do not replay the first 41 commits.

**60 reports received software fixes** across the original review and follow-up investigation. This counts individual reports, including overlapping reports. No issue was closed or automatically marked verified. All 142 issue numbers were still open at the handoff snapshot. The PR number is separate.

| Disposition | Original 119 | New 23 |
| --- | ---: | ---: |
| Software defect addressed in this checkout | 43 | 17 |
| Already corrected or obsolete at baseline | 35 | 0 |
| Partial implementation or validation outstanding | 21 | 0 |
| Keep agreed behavior | 2 | 0 |
| Hardware, integration, broader milestones or unresolved risks | 18 | 6 |

### 30 December software verification

The [Linux and Windows jobs for the valve fix](https://github.com/purduerov/X19-Embedded/actions/runs/52833235623)
passed at `7c17dae`. The test groups below overlap. CI checks the known board
failures separately. Use `gh pr checks 341` for the current revision.

| Check | Evidence |
| --- | --- |
| Host firmware | All 50 required CTests passed in the default, Release and sanitizer builds. The separate target selection passed 5 of 8. All three failures were known board contracts. |
| Accelerated burn-in | `93a57df` exercises 2,520,000 drive ticks plus startup and shutdown. It checks all eight thrusters, ten valve coils, three telemetry streams and 25,200 watchdog stops. The final stop reaches Node 2 before Node 3 so a shared mock brake cannot conceal a missed stop. |
| Private loopback | 431 Python SIL and dashboard tests passed with AddressSanitizer and UndefinedBehaviorSanitizer. Windows passed its 157-test selection. All 119 isolated end-to-end checks passed without skips. |
| Companion | 13 tests passed with X19-Core `9bd1281` and X19-Surface `eff8388`. The two schemas were loaded independently. This group needs both sibling repositories and runs separately from CI. |
| Tooling | 264 tooling tests passed on each of Python 3.10 and 3.14. All 12 DBC checks, the repository map, layer and invariant checks and formatting passed. The CTest manifest now handles a symlink to the same source tree. |
| Cross builds | Rebuilt the M4 images, the standalone G474 and F446 projects and the C542 control board. The known direct call paths in the standalone G474 and C542 Node 2 Debug builds used 760 and 396 bytes respectively of 1,024 reserved. These estimates exclude unmeasured library, interrupt and indirect call paths. |

### Interrupted endurance checks

**None of the five long runs completed.** They used separate older builds
and private loopback connections. The host entered software-requested sleep
at 02:30:45 Pacific on 30 December, followed by repeated wake and sleep
events. The clients exited with errors between 02:34 and 02:39. The counts
below are partial observations. The executable and source files in each
recorded manifest still matched after the interruption.

| Revision | Requested | Seed | Snapshots | Watchdog cycles completed | First failure |
| --- | ---: | ---: | ---: | ---: | --- |
| `5290bc4` | 20 h | 341 | 5,256,558 | 79,901 | All eight PWM readings went neutral with mask `0x0002` still selected. |
| `1991267` | 17 h | 20261229 | 4,419,281 | 67,125 | Neutral before the command marker. |
| `07791cb` | 10 h | 20261230 | 1,814,752 | 26,695 | Neutral before the command marker. |
| `1d20806` | 8 h | 341305 | 972,782 | 14,317 | Neutral before the command marker. |
| `a84defb` | 7 h | 341306 | 724,771 | 10,639 | Neutral before the command marker. |

The first failure exposed a reproducible Node 2 problem. Replaying the
eight PWM values from cycle 79,902 and delivering a heartbeat plus mask
at 260 ms reproduced the selected coil. A sanitizer harness tried all
243 valid masks from ten starting coils with and without clock wrap.
Before `7c17dae`, 4,840 of 4,860 cases left a nonzero mask on the timeout
step. After the fix all 4,860 released, and a later request still worked.
The [permanent regression test](../tests/test_node2_control_board.c)
checks gaps of 250, 251, 260 and 500 ms.

Pausing a client for 400 ms reproduced the other failure signature. The
old logs cannot establish the exact delay for each run. A short sanitizer
control run with seed 341306 passed two watchdog cycles, the final brake
and zero-load checks. All 14 focused soak tests passed with the
[timing diagnostics](sil_simulation_guide.md#instrumented-simulation-and-endurance-tests)
in `b8fddd1`. The 431-test CI count above predates the new failure-report test.
There is no full-duration result for the corrected firmware. Use the
accelerated burn-in for routine reviews.

### Build and tooling changes

- **Arm build directories.** Reusing a C542 directory for an M4 preset
  produced a G474 ELF with M33 code. `bdde591` checks C, assembly and linker
  flags during configuration and verifies the linked core in the symbol
  checks. Rebuild images from mixed directories. Keep the M4 and M33
  directories separate. The root C542 presets build libraries. See the
  [missing board dependencies](target-integration-blockers.md#missing-generated-startup-and-board-configuration)
  before enabling either unfinished vehicle target.
- **CI setup.** `ef9d949` keeps the desktop C++ compiler and skips the
  optional Arm C++ runtime for C firmware. The measured Ubuntu package
  download fell from [607 MB](https://github.com/purduerov/X19-Embedded/actions/runs/52715575621)
  to [119 MB](https://github.com/purduerov/X19-Embedded/actions/runs/52722870272).
  The 24 M4 payloads matched byte for byte. `9c2785a` limits the Ubuntu
  install step to ten minutes.
- **Review tools.** `2d6637e` resolves all 142 archived reports offline.
  `f9e8c2d` processes telemetry incrementally. `8b8b650` validates the RTT
  buffer before advancing the reader in target RAM. See the
  [RTT limits](cubemx2_workflow.md) before attempting a live monitor.
  These tests used synthetic samples and fake probes.

### Behavior to preserve in review

- **Node 1.** The first leak latches the stop. Later leak causes still appear
  in `0x210`. A healthy sample cannot erase an earlier cause.
- **Node 2.** A valid thrust frame has 16 bytes. A valve frame has two.
  Oversized thrust cannot renew the heartbeat. Conflicting coils or an
  invalid length release the valve bank. On heartbeat expiry a queued
  heartbeat can start the next ramp. All coils stay off for that step
  and need a later valve request. A nonzero mask waits for the last
  request in the batch and successful DShot service. The mock records even
  transient coil selections. See [the queue rules](sil_simulation_guide.md#node-2-receive-queue-and-valve-interlocks)
  and `12b6265`.
- **Node 3.** Check incoming stops both before sampling and before a converter
  enable. An unhealthy sample or a protection violation latches a fault.
  Each converter has a 300 W software limit and the logic rail has a 50 W
  limit, in addition to current and aggregate limits. The physical enable
  and sensing gaps still apply.
- **Power telemetry (#133, #220, #256, #180, #179, #219).** The logic voltage service returns 32-bit millivolts. Node 3 checks the range before sending. Both logic and tether voltage use unsigned 16-bit millivolts on CAN.
  See the [service](../services/include/power_service.h), [Node 3](../nodes/node3_power_slab/Core/Src/app.c)
  and [DBC](../shared/can/x19_rov.dbc).
- **Clock and field decoding.** Keep the heartbeat expired across a repeating
  millisecond tick. Downward synchronization corrections must preserve
  monotonic navigation time while synchronized. Signed sensor fields and
  DShot packet arithmetic now use explicit widths. Keep the boundary cases
  in the sanitizer suite.
- **Host control.** The dashboard and companion bridge require fresh output
  feedback on a new connection. The Pi gateway checks for queued stops before
  sending a sample but can start without a snapshot. A faster monitor rate
  keeps command refreshes capped at 50 Hz.
  [Companion telemetry](sil_simulation_guide.md) needs valid depth, usable IMU
  data and an enclosure temperature received within 2.5 s on that connection.
  A missing reading cannot be replaced with a plausible zero.

## Follow-up after the transfer

The [documentation check on ceb5dd8](https://github.com/purduerov/X19-Embedded/actions/runs/52258589869) passed. The issue counts, issue tables and original verification below describe that snapshot. [Commit 6f4101a](https://github.com/purduerov/X19-Embedded/commit/6f4101af800dea1ef85b5d255de3f1bce3db59db) contains the initial firmware and simulator fixes. [CI passed on 93428b4](https://github.com/purduerov/X19-Embedded/actions/runs/52287826043). The 29 December follow-up covers the board, throttle and tooling changes below. Use a fresh build tree and discard old sandbox binaries. Checking out new sources does not update previously built firmware.

- **G474 is a development board only.** At `ceb5dd8` the default [sandbox](../sandbox/sandbox.c) repeatedly swept DShot codes 48–350 without operator input. The new default releases PA8 as an input. The G474 BSP also used to start eight PWM channels even for diagnostics. Both timer banks now keep their output gates off by default. Only the host fault-injection test opts into the old startup path. The default VS Code build task builds host SIL.
- **G474 development examples (#339, #342, #343).** Both examples now bypass vehicle PWM startup and use only PA8. The default builds leave PA8 as an input and transmit nothing. No button pin or polarity is assumed. A missing `spin_operator_input` hook disables the example. Any future adapter must read a verified local hold control without blocking and return `SPIN_UNAVAILABLE` if it cannot establish the input state.
- The [guard](../sandbox/spin_guard.h) requires 50 ms of observed release, then a continuous hold through 2 s of zero commands. It limits the signed request to +50 on a scale of 1,000 for at most 250 ms. These are development limits, with no assurance of safe thrust or direction. Release, invalid input, a sample gap over 5 ms or expiry sends a zero stop command and requires another release. A transfer fault disables output until reset. Loss of signal cannot guarantee physical cutoff.
- The timer example uses the [BDShot reply rate](https://betaflight.com/docs/development/API/Dshot) of 375 kbit/s for DShot300 and the shared inverted-checksum decoder. Inspect `last_reply`, `valid_replies` and `invalid_replies` in the debugger. The example sends no automatic beep or extended-telemetry configuration commands.
- **CAN timing (#322).** Run `python rov.py can timing` offline to compare the Cube project clocks and phase settings against generated code. The optional `--shared-bus` check correctly exits 1 for the C542 and G474 combination. No board timing changed. The host CLI takes signed throttle in the range −1000 to +1000, with zero for stop. Put transport flags before the action. See the [Node 2 guide](node2_thruster_bringup.md).
- **Simulator evidence.** The [stimulus checks](sil_simulation_guide.md) retain intermediate output frames in TCP bursts, use signed throttle units to budget ramp time and require a measured hold longer than the 250 ms heartbeat timeout. The brake check requires continued readback with the brake asserted and all outputs released. Failed probes request release. The power monitor reports insufficient simulated time if its wall budget expires before one full repeat period. It still requires at least two frames.
- **Stop handling.** The dashboard and companion bridge block thrust and solenoids after a recognized emergency request, eFuse alert or brake readback. The dashboard stops its 20 Hz worker. The sniffer distinguishes a request from an observed brake and reads eFuse fault flags from byte 2. The end-to-end tests now use the production transport and current wire formats for throttle, emergency stop, time sync and telemetry.
- **Firmware linkage.** The shared library no longer supplies weak board defaults. The [F446 and G474 source lists](../boards/bench/platform.cmake) explicitly include the [unwired capabilities](../boards/bench/platform/unsupported.c). The [C542 build](cubemx2_workflow.md#build-the-checked-in-c542-firmware-without-regenerating-it) supplies its own board support. The [symbol check](../cmake/check_firmware_symbols.cmake) requires a strong application entry point and the board functions used by each vehicle or bench image. The F446 research project rejects missing or multiple application selections.
- **Companion bridge.** Core and Surface use separate Protobuf descriptor pools in the test. All 11 companion tests passed with the messaging and generated Protobuf files from [Core 9bd1281](https://github.com/purduerov/X19-Core/commit/9bd1281fb45b7adb63f90a23abeb9607536ec126) and [Surface eff8388](https://github.com/purduerov/X19-Surface/commit/eff8388fbc0ce1a39480878e50672d2f99cf74e2). The bridge now closes its optional IMU publisher.

| Board image | Remaining development behavior |
| --- | --- |
| C542 Node 2 | Strong DShot, watchdog, brake, I²C and CAN implementations. The hardware break remains unverified. |
| F4 and G474 Node 2 | DShot initialization and service return false. Frame submission does nothing. The application stays disarmed. |
| F4 Node 1 and Node 3 | The F4 bench reports dry probes, a fixed 5.2 V and a healthy diode. Converter commands have no effect. The converter address and logic current are unavailable. |
| G474 and zz_can Node 1 and Node 3 | Missing leak inputs report wet. Power defaults return an invalid address, unavailable current, zero voltage and unhealthy diode status. Enable calls do nothing. |

### 29 December software cleanup

- `0cb33a5` removes the 11 weak shared defaults and the unused F4 selector header. The development boards explicitly link unavailable capabilities. Only the research image uses [bench_config.h](../nodes/testing_and_rnd/Inc/bench_config.h). The CLI skips support directories when discovering boards.
- `23b5cc2` moves Node 2 to [rov_throttle_ramp.h](../shared/include/rov_throttle_ramp.h). The signed ramp matched the prior function for every pair of in-range commands plus both signed 16-bit extremes at 13 step budgets. The PWM header preserves the existing declarations. External builds listing individual sources must add `shared/src/rov_throttle_ramp.c` to use the signed API.
- `112e764`, `38a2ee9` and `f2e8f0f` add offline task context, batch format checks and preserve failed assertions in compact test runs. Use `python rov.py test -k heartbeat --compact` for the Unity case or `-R '^test_safety$'` for the full executable. An empty case selection fails. The unused `x19_mocks` CMake alias was removed. Use `rov_mocks`.
- `6fb34fc` limits temporary board cleanup to the directory the test created. An existing board or Ninja lock belongs to the original build.

[GitHub CI on cb75eb2](https://github.com/purduerov/X19-Embedded/actions/runs/52577604815) passed the required checks and reported all three hardware gaps separately. A follow-up verified both this Mac's existing Makefiles tree and a fresh Ninja tree. The host test command preserves the configured generator. The formatter also searches Homebrew's LLVM directories.

### 29 December local verification

| Check on macOS | Result |
| --- | --- |
| Native Debug and Release | 49/49 required CTests in each build. The same three separate electrical checks failed in both builds. |
| SIL and dashboard | 315 passed with zero skips. An injected eFuse alert during simulated thrust and valve operation cleared the board outputs and stopped the dashboard worker. |
| Host and integration | 67 tooling and board-boundary tests, 28 end-to-end transport and protocol tests, 11 companion tests and DBC fidelity passed. |
| Repository | Formatting, layer checks, invariants and the API map passed. |

The Mac's compiler could not find `<algorithm>` when building the Pi gateway. The [gateway target](../tools/pi_gateway/CMakeLists.txt) now checks for the header on native Apple Clang builds and uses the selected SDK's libc++ include directory if needed. The gateway mixing test passed without setting `CPLUS_INCLUDE_PATH`.

Both G474 examples built in Debug and Release. A clean Arm GNU 14.3 build linked the C542 ELF with the four pinned ST packs and no weak board functions. Symbol checks passed on 14 M4 Debug images and 10 M4 Release images. The checker rejected 18 ELF copies with one required symbol weakened in each. All four F446 research selections linked individually. Selecting zero or two applications failed compilation.

The live dashboard test originally saw 29 frames in two seconds against a minimum of 32. On this Mac, four of 33 injected waits for 4 or 20 ms exceeded the 50 ms period. The same check also failed on the untouched PR snapshot. After switching short waits on macOS to a [cancelable timer](../tools/rov_can/pacing.py), four consecutive live runs passed with the original thresholds. This measures host scheduling and simulated output only.

## Read before connecting hardware

1. **Treat all four 12 V outputs as potentially live at power-up.** At KiCad revision `2c4c000` the four Delta E48SC12030NRFH ON/OFF inputs are tied to VIN negative. The [Delta N option uses negative logic](https://www.mouser.com/datasheet/2/632/DS_E48SC12030-3106325.pdf). The MCU cannot independently switch these pins. A simulated disable, brake latch or successful CAN transmission cannot establish physical cutoff. Review [the schematic and manufacturer evidence](board_findings.md#x19-power-slab-board-node-3) with the board owner before power-up.
2. **Keep the old default sandbox and both G474 spin examples off powered motor hardware.** All three images at `ceb5dd8` can repeat motor commands without an operator stop. The new guard still needs a verified input, independent cutoff and validation of the actual ESC mode. Check PA8 timing, other output pins, stop behavior and loss of control with motors disconnected before any powered evaluation.
3. **Three board-readiness tests still fail.** Node 1 lacks confirmed leak inputs and cutoff wiring. Node 2 lacks an independent break route covering both DShot banks. Node 3 lacks a separate logic monitor, converter enables and a verified diode input. The Node 1 and 3 CubeMX startup, pin, peripheral and linker files are incomplete. Never copy the guessed pins from `tests/hardware/fakes/main.h` onto a board. See [target blockers](target-integration-blockers.md) and the [C542 control-board pinout](node2_control_board_pinout.md).
4. **Keep the CAN FD buses separate.** Both G474 builds use 1 Mbit/s arbitration and 5 Mbit/s data. The C542 uses 1 Mbit/s arbitration and 4 Mbit/s data. SocketCAN uses the operating system's interface settings. The CLI checks source files only. Confirm transceiver limits, oscillator settings, termination and a common tested rate before sharing a bus. The F446 supports classic CAN only.

## Engineering decisions to keep

- **Heartbeat and brake.** Keep the three-second arming gate. After more than 250 ms without valid thrust, return to neutral and clear the coils. After bus-off, a failed read or 32 consecutive nonempty polls, wait for an empty online queue and then a fresh command. The old solenoid mask stays cleared. Emergency stops remain latched. Do not restore queued motion after bus-off.
- **Pneumatics.** Keep `0x110` as a ten-bit level mask while the thrust heartbeat remains valid. Reject opposing coils and clear outgoing pins before setting new pins. A fixed 100 ms pulse could vent the work ports of the specified exhaust-center SY3400 before travel finishes. Verify the fitted suffix, continuous-duty rating, valves, plumbing, safe position and coil turn-off timing. See the [SMC ordering table](https://smc-static-resources-prd.s3.eu-central-1.amazonaws.com/products/catalogues/SY-3-position_leaflet_en.pdf#page=3) and [valve diagrams](https://content2.smcetech.com/pdf/SY_3000.pdf#page=95).
- **Vacuum test.** `services/src/enclosure.c` uses the first valid sample as ambient. A drop over 100 hPa begins the pump phase. Fifteen stable one-second windows below 10 Pa/s lead into sixty ten-second checks. A rise above 170 Pa/min, telemetry gap during a hold or a leak fails it. Monitoring continues after ten good minutes. A humidity rise over 15 percentage points within 60 seconds can trigger leak handling. Bench validation remains open.
- **Unsupported hardware stays visible.** The slab's INA237 at `0x40` measures the 48 V tether through a 1 mΩ shunt. The Flex logic converter has no PMBus interface at `0x44`. The proposed Delta addresses exceed the module selector range. The TMP1075 at `0x48` is separate. Keep the address map unset until the actual straps and reserved addresses are resolved. See the [component-by-component review](board_findings.md#x19-power-slab-board-node-3).

## Architecture and migration notes

| Area | What changed and where to look |
| --- | --- |
| Firmware ownership | Services initialize explicitly. The BSP owns outputs and readback. The leak interrupt asserts cutoff immediately and defers sending CAN alerts. Safety reset rechecks probes and verifies brake release. See `428a361`, `3cb7a22` and `f9ae4d0`. |
| Board implementations | Root and standalone G474 now link the same platform. The F4 bench and research images share their applicable platform sources. Removed the unused one-channel Node 2 BSP. Check the strong symbols that each ELF actually links. See `5fed3d7`, `97c8a41` and `7d29c5c`. |
| Drivers and simulation | Inject `rov_i2c_bus_t` for raw transfers and command reads. PMBus and MS5837 tests now go through the driver. Use the shared scanner and sensor examples. Avoid maintaining separate mock formulas in the application. See `3baa6ca`, `08dca10`, `f54e296` and `6bb2ef3`. |
| CAN | Call `can_init(can_rx_mode_t mode)` with the board’s receive policy. Platform ports must now implement `can_poll()`. Handle `CAN_POLL_EMPTY`, `CAN_POLL_FRAME`, `CAN_POLL_IGNORED` and `CAN_POLL_ERROR` separately. `can_receive()` is a Boolean convenience for observers. See [can_interface.h](../shared/include/can_interface.h) and `6c32192`. |
| C migration | `23c2c44` removes unused `x19_*` functions, types and forwarding headers, plus `x19_shared` and `x19_drivers` aliases. Use `rov_*` symbols and targets and `ROV_UNIT_TEST`. For example, call `rov_can_pack_env_telemetry` directly. The old wrapper's only caller in this checkout was a compatibility test. External callers must migrate. Use the [generated API map](REPO_MAP.md). |
| Python migration | Use `tools/can_stimulus.py` and its `--node2-*` flags. The old `node2_stimulus.py`, package-wide re-exports and `tests/sil_companion_bridge/sil_protocol.py` have been removed. Import codecs and conflict checks from `tools.rov_can.protocol`, discovery and reads from `tools.rov_can.sil`, and checks from `tools.can_stimulus_pkg.tester`. See the [CLI migration table](sil_simulation_guide.md#migrating-node-2-commands). |
| Telemetry contracts | The 20-byte `0x210` payload retains rail offsets 13 and 15 and adds vacuum state at byte 17. The 48-byte `0x200` payload uses byte 41 for depth status, with 0 for legacy, 1 valid, 2 pending and 3 unavailable. The companion bridge suppresses a combined sensor update when depth is invalid and the sibling schema cannot express validity. Coordinate an explicit validity field before changing that boundary. |
| Updating firmware | [Host protocol v2 and offline checks](../bootloader/README.md) use a 16-byte alignment, up to 48 data bytes and a matching response per write. Rebuild old G474 `_app` files to include the node and unpadded length. SWD vectors start at `0x08000000` and G474 offset applications at `0x08004000`. The [C542 ROM boot pins](c542-recovery.md) do not reach the recorded vehicle transceiver. The device updater, vehicle partition and recovery path remain open. |
| HIL | Listen-only is the default. Physical actuation requires explicit opt-in. Software-only tests cannot establish watchdog reset or physical emergency cutoff. |

### Remaining design work, in priority order

1. Resolve the vehicle electrical blockers with the board owners. Keep the logic rail distinct from the tether supply. Use the [board-specific blockers](target-integration-blockers.md) when assessing IMU acquisition, the independent brake and firmware recovery.
2. Keep the G474 isolated and its motor examples disabled. Only revisit matching CAN FD data rates if a shared bus is needed. Confirm the actual board revision and input wiring before selecting any operator input. The [Nucleo C05 schematic](https://www.st.com/resource/en/schematic_pack/mb1367-g474re-c05_schematic.pdf#page=3) applies only to matching hardware. The host tests and cross-builds cannot establish electrical behavior.
3. Review the remaining development defaults above before promoting any bench build. Add a dedicated symbol check when Node 1 or Node 3 gains a complete vehicle image.
4. The signed `rov_throttle_step_ramp` is active. `rov_pwm_step_ramp` and `rov_pwm_apply_expo` have only test callers in this checkout. Confirm intended PWM support before retiring those functions. The TPS25990 driver has tests but no confirmed application consumer. Remove it if the final bill of materials excludes it. Keep unsupported IMU acquisition disabled until the SPI bus and hardware are real. Gyro integration alone does not provide fused attitude.
5. When changing protocol fields, update the C packers, DBC, shared Python codecs and sibling bridge together. Keep the remaining legacy wire reads separate from the retired source aliases. Confirm sibling consumers before retiring an on-wire format.

## Verification and reproduction

These results are from the original handoff at `ceb5dd8`. See [the follow-up](#follow-up-after-the-transfer) for the local results.

| Check | Result at handoff |
| --- | --- |
| Native Clang Debug and Release | 45/45 required CTests passed in each configuration. Full Debug run was 45/48. The three failures are `target_bsp_node1`, `target_bsp_node2` and `target_bsp_node3`, detailed above. |
| Host Python | 29 harness, build, flash and sniffer tests passed. DBC fidelity and the regenerated API map passed. |
| SIL and dashboard | 298 passed after removal of the wrapper-only suite and addition of direct entry-point checks. The preceding suite had 353 tests. The CI floor remains 250 with zero skips. |
| Companion | 6 passed using local X19-Core and X19-Surface checkouts. CI for this repository only syntax-checks that bridge. |
| ARM | Root M4 Debug and Release, M33 libraries, standalone G474, F4 research and separate C542 CubeMX2 Debug built. G474 SWD and offset vectors were checked. The two spin examples are outside this matrix. The timer example failed its separate build on the duplicate neutral definition. |
| CI | The [workflow on the final code change](https://github.com/purduerov/X19-Embedded/actions/runs/52257575022) passed. The [documentation run](https://github.com/purduerov/X19-Embedded/actions/runs/52258589869) also passed. Green CI excludes the three electrical acceptance tests from the required group. |

### Fresh PC

Use a clean checkout and an active virtual environment. CI exercises
Python 3.14 and checks the CLI on 3.10. Install Ninja, a native C/C++
compiler, CMake and the project formatter. Use the
[CI workflow](../.github/workflows/build_and_lint.yml) for tool versions.
Run these commands at the repository root.

~~~powershell
python -m pip install -e ".[can]" "streamlit>=1.40,<2" cantools
python rov.py check --host-only --compact
python rov.py context check
python rov.py map --check
python rov.py lint --format-check --compact
python tools/check_layers.py --self-test
python tools/check_invariants.py --self-test
python rov.py can timing
python rov.py test --tools --compact
python tests/test_dbc_fidelity.py
python rov.py test --list --suite driver
python rov.py test --python-sil gateway --list --compact
python rov.py test --preset sil-debug --compact
python rov.py test --python-sil --preset sil-debug --compact
python rov.py test --suite burnin --preset sil-release --compact
python rov.py test --target --compact
~~~

The last command exposes the three known failures. Inspect any new failure.
For Clang with sanitizer runtimes, use `--preset sil-sanitize` on the host
and Python SIL runs. The [burn-in](sil_simulation_guide.md#5-headless-fast-forward-mode)
uses virtual time and runs without sockets. Reserve a timed
[loopback soak](sil_simulation_guide.md#instrumented-simulation-and-endurance-tests)
for checking scheduling and reconnects.

For [companion tests](sil_simulation_guide.md#76-running-the-python-sil-suites),
set `X19_CORE_DIR` and `X19_SURFACE_DIR` to the respective checkouts with
generated Protobuf modules. Install `pyzmq` and `protobuf`, then run
`python rov.py test --python-sil companion --compact`.

Install Arm GNU tools for the cross builds. The following PowerShell steps
only build and inspect binaries. Restoring the pinned C542 packs needs a
network connection or a populated pack cache.

~~~powershell
python rov.py check --build-only --compact
cmake --preset arm-c542-debug
cmake --build --preset arm-c542-debug
cmake --preset arm-m4-debug -DX19_BUILD_NODE2_ROOT=ON
cmake --build --preset arm-m4-debug
cmake --build --preset arm-m4-debug --target g474_node2_control_board_app
$app = "build/arm-m4-debug/boards/g474_nucleo/g474_node2_control_board_app"
python bootloader/tools/firmware_image.py --profile g474-app --target control_board "$app.elf"
python bootloader/tools/can_flash.py --check-only --json --target control_board --bin "$app.bin"
Push-Location nodes/node2_control_board
cmake --preset Debug
cmake --build --preset Debug
Pop-Location
cmake -S nodes/testing_and_rnd/Projects --preset Debug
cmake --build nodes/testing_and_rnd/Projects/build/Debug
cmake -P cmake/restore_c542_packs.cmake
python rov.py build control_board -b stm32c5_mx2
$elf = "boards/stm32c5_mx2/build/debug_GCC_STM32C542CCT6/stm32c5_mx2.elf"
python bootloader/tools/firmware_image.py --profile c542 --target control_board "$elf"
python rov.py stack "$elf"
python tests/e2e/run_all.py --strict
~~~

The end-to-end runner copies the source into a temporary directory.
It uses mock probes and a private loopback simulator. Strict mode rejects
skipped checks, including a missing C542 toolchain or vendor packs. See
the [CubeMX2 workflow](cubemx2_workflow.md) for setup. Keep the production
board implementations linked when changing library order. Check the ELF
for `can_init`, `can_poll`, `bsp_i2c_read`, `bsp_i2c_write`,
`bsp_dshot_service` and `HAL_TIM_ErrorCallback`.

## Original reports

### Software fixes

| Reports | Finding |
| --- | --- |
| [#213](https://github.com/purduerov/X19-Embedded/issues/213), [#185](https://github.com/purduerov/X19-Embedded/issues/185) | Node 1 asserts the cutoff in the leak interrupt. The main loop consumes the saved cause and retries failed CAN alerts. |
| [#215](https://github.com/purduerov/X19-Embedded/issues/215), [#255](https://github.com/purduerov/X19-Embedded/issues/255) | Node 2 gates solenoids on arming and current thrust heartbeat. It rejects impossible depth readings and distinguishes pending and unavailable depth. |
| [#133](https://github.com/purduerov/X19-Embedded/issues/133), [#220](https://github.com/purduerov/X19-Embedded/issues/220), [#256](https://github.com/purduerov/X19-Embedded/issues/256), [#180](https://github.com/purduerov/X19-Embedded/issues/180), [#179](https://github.com/purduerov/X19-Embedded/issues/179), [#219](https://github.com/purduerov/X19-Embedded/issues/219) | Separated logic power from four 12 V channels. Power telemetry retains 32-bit millivolts, retries one failed PMBus read and trips on invalid readings. The bench models a separate logic supply. Real slab limitations are below. |
| [#225](https://github.com/purduerov/X19-Embedded/issues/225), [#184](https://github.com/purduerov/X19-Embedded/issues/184), [#173](https://github.com/purduerov/X19-Embedded/issues/173) | Services initialize explicitly and use BSP actuator readback. Reset rechecks both probes and the brake latch, including a stuck cutoff. |
| [#280](https://github.com/purduerov/X19-Embedded/issues/280) | Failed BME280 and INA237 initialization uses a five-second retry interval. |
| [#253](https://github.com/purduerov/X19-Embedded/issues/253), [#205](https://github.com/purduerov/X19-Embedded/issues/205), [#140](https://github.com/purduerov/X19-Embedded/issues/140), [#187](https://github.com/purduerov/X19-Embedded/issues/187) | Read a consistent SysTick snapshot for sub-millisecond timestamps. Missing clocks now fail to link. The diode stub already returned a fault. |
| [#245](https://github.com/purduerov/X19-Embedded/issues/245), [#217](https://github.com/purduerov/X19-Embedded/issues/217), [#247](https://github.com/purduerov/X19-Embedded/issues/247), [#261](https://github.com/purduerov/X19-Embedded/issues/261), [#167](https://github.com/purduerov/X19-Embedded/issues/167) | Use the BSP for scans and release SDA before recovery. Protect CAN pins from bit-bang I²C and SPI SCK from LED writes. Transmit the requested UART byte and honor explicit firmware selection. |
| [#222](https://github.com/purduerov/X19-Embedded/issues/222), [#216](https://github.com/purduerov/X19-Embedded/issues/216), [#190](https://github.com/purduerov/X19-Embedded/issues/190), [#246](https://github.com/purduerov/X19-Embedded/issues/246), [#169](https://github.com/purduerov/X19-Embedded/issues/169) | Share G474 and F4 platform sources across builds. Link the intended HAL, services and CAN transport. Separate M4 and M33 flags and scope vendor warning suppression to vendor code. |
| [#218](https://github.com/purduerov/X19-Embedded/issues/218), [#172](https://github.com/purduerov/X19-Embedded/issues/172), [#252](https://github.com/purduerov/X19-Embedded/issues/252) | Both G474 builds use CAN FD, BRS, correct lengths and retransmission. SocketCAN requests BRS. SIL port 8765 was already correct. |
| [#251](https://github.com/purduerov/X19-Embedded/issues/251) | The CLI matches the selected probe and exact artifact, rejects unsupported boards and refuses arbitrary ELF fallbacks. |
| [#260](https://github.com/purduerov/X19-Embedded/issues/260), [#226](https://github.com/purduerov/X19-Embedded/issues/226) | Host protocol v2 associates writes and replies with a node, transfer and chunk. G474 application images have a reserved offset. Scope ends at the host and image boundary. There is no MCU bootloader yet. |
| [#259](https://github.com/purduerov/X19-Embedded/issues/259) | Environment samples use aligned fields in memory and preserve the existing wire offsets. |
| [#281](https://github.com/purduerov/X19-Embedded/issues/281), [#200](https://github.com/purduerov/X19-Embedded/issues/200) | Sniffer setup failures return nonzero. CI installs the CAN dependencies and checks sniffer, flasher and DBC behavior. |
| [#230](https://github.com/purduerov/X19-Embedded/issues/230), [#166](https://github.com/purduerov/X19-Embedded/issues/166), [#136](https://github.com/purduerov/X19-Embedded/issues/136) | The plant honors enabled rails and separates logic power. A bounded shared reader resynchronizes the Python clients and test receivers. |
| [#192](https://github.com/purduerov/X19-Embedded/issues/192) | Listen-only HIL can pass supported checks. Physical watchdog proof is explicitly unsupported. Requiring it fails before transmission. |
| [#189](https://github.com/purduerov/X19-Embedded/issues/189) | Removed the one-channel implementation. C542 checks all ten solenoid pins and clears every output on a brake. The G474 bench reports no routed solenoids. |
| [#191](https://github.com/purduerov/X19-Embedded/issues/191) | Use the real INA and TMP drivers with the injected bus. Implement TPS25990 DIRECT reads, reject unavailable IMU acquisition at initialization, and preserve gyro integration state. SPI acquisition and orientation fusion are still outstanding. |

### Already addressed or obsolete

| Reports | Finding |
| --- | --- |
| [#284](https://github.com/purduerov/X19-Embedded/issues/284), [#257](https://github.com/purduerov/X19-Embedded/issues/257), [#249](https://github.com/purduerov/X19-Embedded/issues/249), [#181](https://github.com/purduerov/X19-Embedded/issues/181) | TCAN standby already fails without hardware. The BME280 sentinel, reserved DShot command range and production decoder checksum polarity have guards. The timer example has a separate defect below. |
| [#254](https://github.com/purduerov/X19-Embedded/issues/254), [#186](https://github.com/purduerov/X19-Embedded/issues/186) | Time synchronization already checks master validity and handles restart. |
| [#250](https://github.com/purduerov/X19-Embedded/issues/250) | The bridge already defaulted to real time and tolerated socket backpressure. The additional deadline fix addresses timer drift. |
| [#248](https://github.com/purduerov/X19-Embedded/issues/248), [#175](https://github.com/purduerov/X19-Embedded/issues/175), [#224](https://github.com/purduerov/X19-Embedded/issues/224), [#223](https://github.com/purduerov/X19-Embedded/issues/223) | Node 1 already checked CAN success before latching and preserved startup faults. Production paths no longer include the reported blocking loops or unconditional scan. Entry points call app_main. |
| [#244](https://github.com/purduerov/X19-Embedded/issues/244), [#243](https://github.com/purduerov/X19-Embedded/issues/243) | The named legacy STM32C5 transport and conflicting pin definitions are absent. |
| [#242](https://github.com/purduerov/X19-Embedded/issues/242), [#178](https://github.com/purduerov/X19-Embedded/issues/178), [#177](https://github.com/purduerov/X19-Embedded/issues/177), [#196](https://github.com/purduerov/X19-Embedded/issues/196) | The checked-in DLC mapping, padded payload lengths, neutral rejection and size comments had been corrected. The sniffer gained additional coverage. |
| [#231](https://github.com/purduerov/X19-Embedded/issues/231), [#183](https://github.com/purduerov/X19-Embedded/issues/183), [#221](https://github.com/purduerov/X19-Embedded/issues/221), [#197](https://github.com/purduerov/X19-Embedded/issues/197) | Manifest and test commands already use the selected build. Debug settings and include paths had been corrected. |
| [#212](https://github.com/purduerov/X19-Embedded/issues/212), [#204](https://github.com/purduerov/X19-Embedded/issues/204) | Valid depth was already retained on busy ticks. The timeout constant was already 250 ms. Stale help and documentation have been updated. |
| [#203](https://github.com/purduerov/X19-Embedded/issues/203), [#202](https://github.com/purduerov/X19-Embedded/issues/202), [#201](https://github.com/purduerov/X19-Embedded/issues/201), [#199](https://github.com/purduerov/X19-Embedded/issues/199), [#198](https://github.com/purduerov/X19-Embedded/issues/198) | The reserved address filter, companion port selection, flasher send path, prerequisite list and nonnumeric prompt handling had prior fixes. |
| [#195](https://github.com/purduerov/X19-Embedded/issues/195), [#194](https://github.com/purduerov/X19-Embedded/issues/194), [#182](https://github.com/purduerov/X19-Embedded/issues/182) | Zero PWM already selected neutral, the unused environment cache was removed and the reset test already checked the resulting trip state. |
| [#283](https://github.com/purduerov/X19-Embedded/issues/283), [#135](https://github.com/purduerov/X19-Embedded/issues/135) | The wider formatting gate and strict required status check were already configured. An account with bypass privileges can still push directly. |
| [#137](https://github.com/purduerov/X19-Embedded/issues/137), [#134](https://github.com/purduerov/X19-Embedded/issues/134) | The HIL harness is tracked and Node 2 already enters the application through app_main. |

### Partial work

| Reports | Finding |
| --- | --- |
| [#229](https://github.com/purduerov/X19-Embedded/issues/229), [#18](https://github.com/purduerov/X19-Embedded/issues/18), [#16](https://github.com/purduerov/X19-Embedded/issues/16) | SIL exercises real PMBus, MS5837, INA, TMP1075 and BME280 drivers. IMU poses remain synthetic. Verify parts, shunts and calibration, wire SPI, implement acquisition and select the required orientation estimator. |
| [#188](https://github.com/purduerov/X19-Embedded/issues/188), [#88](https://github.com/purduerov/X19-Embedded/issues/88) | Restore the Pi Shield CubeMX project, pin definitions and independent cutoff circuit. Verify EXTI and both leak probes on the current board. |
| [#92](https://github.com/purduerov/X19-Embedded/issues/92), [#90](https://github.com/purduerov/X19-Embedded/issues/90) | The 10 Hz enclosure logic and hold state are implemented. Validate the pressure and humidity thresholds on an enclosure and integrate the remote update receiver. |
| [#89](https://github.com/purduerov/X19-Embedded/issues/89) | Rail measurements exist. Verify the Pi Shield monitor, shunt and INA237 register map against the fitted part. The requested low-voltage warning and critical response still need a defined signal and tests. |
| [#153](https://github.com/purduerov/X19-Embedded/issues/153), [#82](https://github.com/purduerov/X19-Embedded/issues/82) | Hardware CAN filters, navigation frames and the C542 DShot transmit path exist. Validate 100 Hz cadence, sensor validity, synchronization and bidirectional telemetry on hardware. |
| [#81](https://github.com/purduerov/X19-Embedded/issues/81) | Ten C542 solenoid outputs use a level command. Confirm the fitted valve, duty rating and pneumatic safe state before bench validation. |
| [#80](https://github.com/purduerov/X19-Embedded/issues/80), [#79](https://github.com/purduerov/X19-Embedded/issues/79) | Software heartbeat and slew limiting exist. The ramp runs in the application loop. There is no demonstrated independent break across both timer banks or 1 kHz TIM6 mailbox implementation. |
| [#174](https://github.com/purduerov/X19-Embedded/issues/174), [#87](https://github.com/purduerov/X19-Embedded/issues/87) | Node 3 consumes stop traffic and attempts pending alerts before regular telemetry. Independently verify shutoff, fault-to-frame latency and telemetry cadence on the actual hardware. |
| [#86](https://github.com/purduerov/X19-Embedded/issues/86), [#85](https://github.com/purduerov/X19-Embedded/issues/85), [#84](https://github.com/purduerov/X19-Embedded/issues/84), [#83](https://github.com/purduerov/X19-Embedded/issues/83) | Node 3 needs corrected converter wiring, valid PMBus addresses, a logic monitor, actual fault inputs, generated startup and a tested cutoff path. The schematic disagrees with several premises of these tickets. |
| [#15](https://github.com/purduerov/X19-Embedded/issues/15), [#14](https://github.com/purduerov/X19-Embedded/issues/14) | CI checks all three G474 node applications and the separate C542 build. The MCU receiver, vehicle partition and physical update procedure remain open. See [recovery constraints](c542-recovery.md) before choosing a design. |

### Intentional behavior

| Reports | Finding |
| --- | --- |
| [#165](https://github.com/purduerov/X19-Embedded/issues/165), [#227](https://github.com/purduerov/X19-Embedded/issues/227) | Keep documented automatic recovery. After arming, a gap over 250 ms forces neutral and clears solenoids. A fresh valid thrust command resumes the ramp. A new mask is required for solenoids. Emergency stops remain latched. |

### Hardware, integration and epics

| Reports | Finding |
| --- | --- |
| [#193](https://github.com/purduerov/X19-Embedded/issues/193), [#139](https://github.com/purduerov/X19-Embedded/issues/139), [#138](https://github.com/purduerov/X19-Embedded/issues/138), [#132](https://github.com/purduerov/X19-Embedded/issues/132), [#131](https://github.com/purduerov/X19-Embedded/issues/131) | Use the newer C542 Node 2 pin map. Reconcile hardware revisions, restore missing Node 1 and 3 projects and validate the remaining electrical findings. Never copy test GPIO assignments onto hardware. |
| [#123](https://github.com/purduerov/X19-Embedded/issues/123), [#122](https://github.com/purduerov/X19-Embedded/issues/122), [#30](https://github.com/purduerov/X19-Embedded/issues/30), [#29](https://github.com/purduerov/X19-Embedded/issues/29), [#21](https://github.com/purduerov/X19-Embedded/issues/21), [#20](https://github.com/purduerov/X19-Embedded/issues/20) | Oscilloscope, motor, depth, CAN FD, physical cutoff and complete vehicle validation require a bench. |
| [#10](https://github.com/purduerov/X19-Embedded/issues/10), [#9](https://github.com/purduerov/X19-Embedded/issues/9), [#8](https://github.com/purduerov/X19-Embedded/issues/8), [#7](https://github.com/purduerov/X19-Embedded/issues/7), [#4](https://github.com/purduerov/X19-Embedded/issues/4), [#3](https://github.com/purduerov/X19-Embedded/issues/3), [#2](https://github.com/purduerov/X19-Embedded/issues/2) | These epics cover multiple boards, drivers, safety checks and deployment milestones. Their individual defects are tracked above. |

## New issues filed during the review

The middle column gives the main corrective commit or the unresolved status. Every item remains on GitHub for verification.

| Report | Commit or state | Finding and follow-up |
| --- | --- | --- |
| [#320](https://github.com/purduerov/X19-Embedded/issues/320) | `635d242` | C542 links the I²C1 adapter for the depth sensor. Verify the physical bus and pull-ups. |
| [#321](https://github.com/purduerov/X19-Embedded/issues/321) | `97c8a41` | Removed a second, unused Node 2 BSP. Test the G474 and C542 implementations selected by their builds. |
| [#322](https://github.com/purduerov/X19-Embedded/issues/322) | **Open** | G474 uses 5 Mbit/s data, C542 uses 4 Mbit/s and arbitration is 1 Mbit/s. Verify the actual SocketCAN interface settings. F446 only supports classic CAN. |
| [#323](https://github.com/purduerov/X19-Embedded/issues/323) | `b2f4bd1` | On C542 DShot DMA failure stop both banks, latch the fault and check the GPIO map. |
| [#324](https://github.com/purduerov/X19-Embedded/issues/324) | `00c1917` | A partial G474 PWM start disables both timers and prevents clearing the fault until reinitialization succeeds. |
| [#325](https://github.com/purduerov/X19-Embedded/issues/325) | `08dca10` | Read VOUT_MODE as a byte using a repeated START. Exercise the same transfer in SIL. |
| [#326](https://github.com/purduerov/X19-Embedded/issues/326) | **Open** | Corrected the active-low interpretation in ab3564d. The converter enables still require a hardware fix. |
| [#327](https://github.com/purduerov/X19-Embedded/issues/327) | **Open** | Separated logic and converter measurements in c5174be. Require a verified device map, corrected straps and a 5.2 V monitor. |
| [#328](https://github.com/purduerov/X19-Embedded/issues/328) | `f2a1fb4` | Retry MS5837 initialization after five seconds. Report depth validity through the bridge and dashboard. |
| [#329](https://github.com/purduerov/X19-Embedded/issues/329) | `f2a1fb4` | Skip malformed short frames in the companion bridge without terminating the process. |
| [#330](https://github.com/purduerov/X19-Embedded/issues/330) | `7d29c5c` | Check the real C542 startup path and both G474 entry points independently of the electrical readiness tests. |
| [#331](https://github.com/purduerov/X19-Embedded/issues/331) | `c75a698` | Reject empty test selections and combine target and node filters correctly. |
| [#332](https://github.com/purduerov/X19-Embedded/issues/332) | `d4ca77d` | Reserve FIFO 1 for emergency and eFuse traffic and drain it before the normal command queue. |
| [#333](https://github.com/purduerov/X19-Embedded/issues/333) | `024b0e9` | Drive bus-off recovery in firmware and SIL. Discard pre-disconnect motion commands and require fresh input. |
| [#334](https://github.com/purduerov/X19-Embedded/issues/334) | `f9ae4d0` | Clear outgoing C542 coils before setting the opposing outputs. Physical dead time remains unmeasured. |
| [#335](https://github.com/purduerov/X19-Embedded/issues/335) | `32ddf26` | Report missing BME280 data separately from a healthy dry enclosure. |
| [#336](https://github.com/purduerov/X19-Embedded/issues/336) | `32ddf26` | Only successfully decoded dashboard samples refresh the corresponding timestamps. |
| [#337](https://github.com/purduerov/X19-Embedded/issues/337) | `f54e296` | Use one mock I²C transfer path that rejects register access to absent devices. |
| [#338](https://github.com/purduerov/X19-Embedded/issues/338) | `6bb2ef3` | Consolidated five scanner implementations. Sensor examples use driver code and service the watchdog in 66e62eb. Motor examples are separate. |
| [#339](https://github.com/purduerov/X19-Embedded/issues/339) | **Open** | Motor examples can reset under the watchdog or run an unattended high-power cycle. No operator gate is implemented. |
| [#340](https://github.com/purduerov/X19-Embedded/issues/340) | `66e62eb` | The multi-node CAN diagnostic uses production telemetry layouts and correctly identifies signed thrust. |
| [#342](https://github.com/purduerov/X19-Embedded/issues/342) | **Open** | The PA8-only bit-bang example transmits the same throttle to PA8–PA11. Initialization also touches PC6 and PC7. |
| [#343](https://github.com/purduerov/X19-Embedded/issues/343) | **Open** | The timer example assumes the wrong nominal reply interval and accepts multiple bit orders and checksum polarities. |
