# Target Integration Blockers

This branch fixes host-testable application, protocol, driver, SIL, and tooling
failures. It does not claim that the custom STM32C542 node images are ready to
flash. The following target-only gaps remain intentionally unresolved because
the required generated hardware integration is not present in this checkout.

## Power Slab electrical limits

**Treat the 12 V rails as potentially live on power-up.** The primary enables
are strapped active. The board has no independent MCU cutoff and no logic
rail monitor. Its INA237 measures the 48 V tether. See the
[Power Slab wiring and datasheet review](board_findings.md#x19-power-slab-board-node-3).

The [Node 3 sequencer](../nodes/node3_power_slab/Core/Src/power_sequence.c)
checks shutdown conditions on every loop. After the 500 ms logic-rail
qualification it checks the supply again during diagnostics. Only a successful
20 Hz protection sample followed by a CAN stop check can advance the stagger
sequence. A bus-off indication defers new enable requests until a fresh sample
after recovery. Each request starts a new delay of at least 50 ms.

Run `python rov.py test -R "^test_node3_power_slab$" --compact` to exercise
the simulated sequence. The mock counts every enable request because the
final disabled state can hide a request canceled within the same step. These
checks cannot establish electrical cutoff or worst-case response time.

## Missing generated startup and board configuration

The root `arm-c542-*` presets build libraries by default. Leave
`X19_BUILD_NODE1_ROOT` and `X19_BUILD_NODE3_ROOT` off until the Pi Shield
and Power Slab have their own board integration. Both targets lack the
generated startup, linker script, HAL, clock, GPIO, FDCAN1 and I2C1 setup.
The handwritten headers lack the required pins and even the declarations
for `HAL_GetTick` and `HAL_Delay`. The separate CubeMX2 control board
project belongs to Node 2.

Restoring generated code alone will leave unresolved application dependencies.
An offline M33 diagnostic link supplied only the two missing time function
declarations and kept the production pin definitions unchanged. It exposed
the following additional work.

- Both targets need watchdog service and CAN transport, including bus-off
  recovery and emergency transmission. Node 3 also calls `can_poll`.
- The [shared I²C adapter](../shared/src/rov_bsp_i2c.c) needs four board
  operations. [Node 1](../nodes/node1_pi_shield/Core/Src/bsp.c) has conditional
  read, write and probe functions and needs `bsp_i2c_mem_read`.
  [Node 3](../nodes/node3_power_slab/Core/Src/bsp.c) needs all four.
- [Emergency shutdown](../services/src/safety_service.c) calls
  `actuators_stop_all` and pulls in DShot, PWM and valve writes on both
  targets. Node 3 also lacks the local brake implementation. Define a
  verifiable cutoff contract per board before linking a vehicle image.
  A bench stub or simulated pin assignment cannot provide that evidence.

## CAN and FDCAN ownership

Keep the G474 development board on its own bus. Run `python rov.py can timing`
to check the CubeMX and CubeMX2 projects, generated firmware and configured
transmitter delay compensation (TDC) offline. Add `--shared-bus` to require
matching C542 and G474 rates. This currently exits 1. Neither mode opens an
interface or measures the physical clock.

| Board | CAN clock | Nominal ticks per bit | Data ticks per bit | TDC offset | Pi interface settings |
| --- | --- | --- | --- | --- | --- |
| C542 Node 2 | 144 MHz | 144 | 36 | 27 | `bitrate 1000000 dbitrate 4000000 fd on` |
| G474 root and standalone | 170 MHz | 170 | 34 | 26 | `bitrate 1000000 dbitrate 5000000 fd on` |
| F446 root and R&D | 45 MHz | 45 | Classic CAN only | None | `bitrate 1000000` with FD disabled |

Ticks per bit equal the prescaler times `1 + segment 1 + segment 2`. The FD
profiles set the TDC offset to the data prescaler times `1 + segment 1`.
Both FD transports request bit rate switching. The F446 cannot carry the
vehicle FD payloads. Its scanner uses the CAN pins for software I²C instead.

On the Pi, compare `ip -details -statistics link show can0` with the selected
profile. Record the adapter model, oscillator, transceiver settings,
termination, measured timing and both endpoints' error counters before and
after two-way FD traffic with bit rate switching. Verify compensation on the
actual hardware. A mixed bus needs a common profile and a separate unloaded
bench test before any output evaluation.

Node 2 selects `CAN_RX_CONTROL_BOARD` at startup. Both FDCAN builds
reserve four dual-ID filters for stop and fault (`0x001`, `0x005`),
time sync (`0x010`, `0x011`), controls (`0x100`, `0x110`), and
the reserved boot protocol (`0x700`, `0x701`). The receiver checks
FIFO 1 (stop and fault only) before FIFO 0 (ordinary traffic). This
isolates stops from a full command queue. FIFO 1 can itself fill with
three safety-ID frames. Node 3 only accepts stop and fault IDs.
Receiving boot IDs does not implement the bootloader. G474 diagnostics
still use `CAN_RX_ALL_STANDARD`. On a bench, verify rejection of extended and
unrelated standard frames under load and check 100 Hz navigation output
with synchronized timestamps. SIL tests the identifier table and queues.

**Node 2 recovery is unresolved.** The C542 factory bootloader uses FDCAN2
on PB5/PB6. The recorded board routes these pins to sensor chip selects and
connects the vehicle transceiver to FDCAN1 on PB7/PB8. See the
[pin comparison and recovery decisions](c542-recovery.md) before planning an
update. No C542 update partition has been assigned.

On observed bus-off, Node 2 immediately clears motion and requires a
fresh valid thrust command. The controller gets one second for automatic
recovery before firmware requests resynchronization, at most once per
second. The F446 uses bxCAN automatic recovery. Local leak and power
protection continue while offline, and the applications retry pending
alerts on reconnect. A queued emergency remains latched. Verify bus-off,
actual frame delivery and recovery timing on hardware.

The default G474 sandbox releases PA8 and returns without sending frames.
The G474 board setup leaves both PWM timer outputs disabled, including for
CAN and I²C diagnostics. Only the legacy PWM fake-HAL test selects
`X19_G474_BENCH_PWM`. The separate spin examples require a verified operator
input. None is provided. Keep them off powered motor hardware.

The G474 and F4 bench node targets lack a DShot transmitter. The normal Node 2
application stays disarmed if DShot initialization fails. The C542 CubeMX2
build links DShot and HAL2 I2C1. The depth sensor uses PB10 for SCL and PA12
for SDA at 100 kHz, as specified in the [control board pinout](node2_control_board_pinout.md).
Verify the physical sensor, PROM CRC and depth on the bench. The link check
only confirms that the transfer functions are present. After a startup
failure the MS5837 driver retries reset and calibration every five seconds,
reading one PROM word per poll. Check the [navigation depth status](sil_simulation_guide.md#navigation-depth-status)
before using the depth value. Older firmware can report zero on failure.

The host tests compile each active platform against a separate fake HAL.
The G474 explicitly leaves LED and solenoid controls inactive. PA5 belongs
to SPI1. The C542 drives ten outputs, with the mask checked against the
generated map. Its software brake shuts down both DShot timers, but
the pin map has no TIM1_BKIN input. The separate Node 2 hardware readiness
check remains red pending an independent cutoff for both banks.

## Pneumatic timing

Node 2 treats CAN 0x110 as a level command. With the ESC gate open, the
selected coils stay on until the mask changes, the thrust heartbeat expires
(after 250 ms), a receive fault or backlog invalidates motion, or a safety
stop clears them. See the [receive queue and interlocks](sil_simulation_guide.md#node-2-receive-queue-and-valve-interlocks)
for the 32-poll limit. A fresh heartbeat alone does
not restore a cleared mask. Sending both coils of a pair clears the bank.
The C542 releases outgoing GPIOs before asserting new ones. This ordering
does not establish dead time at the coil or prove the valve has shifted.

Keep this behavior for #81 pending a bench check. The specified SY3400
family has an exhaust center, so ending a 100 ms pulse could vent the work
ports before travel finishes. Confirm the fitted valve, coil duty rating,
plumbing and safe position with pressure removed before testing powered
operation. See the [SMC ordering table](https://smc-static-resources-prd.s3.eu-central-1.amazonaws.com/products/catalogues/SY-3-position_leaflet_en.pdf#page=3)
and [valve diagrams](https://content2.smcetech.com/pdf/SY_3000.pdf#page=95).

## Sensor integration

The BME280, INA226, INA237 and TMP1075 drivers read the injected I²C bus
(`rov_i2c_bus_t`) and convert raw registers to engineering units. Host tests
exercise the drivers against device models. INA226 checks the manufacturer
and die ID. TMP1075 and INA237 initialization do not verify the device ID.
INA237 also writes the ADC configuration and shunt calibration. Each board
needs a configured peripheral and the adapter operations listed above.
The slab power service reads U4 at 0x48 every 50 ms for both telemetry
and the sequencer. A failed transfer invalidates that sample and trips the
sequencer. Physical bus setup, sampling latency and thermal response still
need measurement. The SIL MS5837 model answers commands with raw PROM/ADC data. PMBus
supplies simulated command words and the production converter driver decodes
them. The physical bus still needs board wiring and validation. The old five-address
map conflicts with the module specifications. Keep simulation addresses
out of hardware configurations. The standalone [TPS25990 eFuse](https://www.ti.com/lit/ds/symlink/tps25990.pdf)
uses PMBus DIRECT scaling (table 8-69 in SLVSGG4C). Its driver checks the
model and requires the fitted IMON resistance in ohms. It reports input
current. It is independent of the four LINEAR-format converters. No physical
eFuse was tested.

The target BMI270 and legacy LSM6DSOXTR entry points reject initialization
until an SPI implementation exists. Node 2 skips acquisition on failure and
sends IMU status zero. The host-only pose provider lives in
`tests/mocks/mock_imu.c`. Both interfaces share gyro integration, tested with
a one-second, 90-degree rotation. The legacy Madgwick function name remains
for source compatibility. There is no accelerometer correction or sensor
fusion. The separate hardware gate test links without the simulation objects.

## HIL watchdog observation

The vehicle CAN protocol currently has navigation, environment, and power
telemetry but no physical actuator readback. The HIL runner listens by default.
A zero exit status covers the supported checks requested in that invocation.
The watchdog always reports UNSUPPORTED. Use `--require-watchdog` for a release
gate. It fails before opening a bus until physical readback exists.

Only `--actuate` requests nonzero commands. It requires an isolated, secured
bench with live navigation telemetry and no competing thrust sender. The trial
lasts at most half a second and attempts neutral on exit. Submission to the
local CAN backend cannot prove delivery, motion or cutoff.

## Verification boundary

The [startup checks](sil_simulation_guide.md#78-startup-and-hardware-readiness)
run in the required host suite. Each `target_bsp_*` test still reports a
board integration gap. CI keeps the failing CTest output visible. A separate
[required check](../tests/hardware/check_readiness.py) reads the JUnit report
and rejects missing tests, crashes, skipped tests and unrecognized failures,
including new assertions in an already failing test. The check accepts
individual fixes and fully passing tests. A fake HAL cannot prove electrical behavior.
The C542 cross build also requires the vendor packs described in the
[CubeMX2 workflow](cubemx2_workflow.md).
