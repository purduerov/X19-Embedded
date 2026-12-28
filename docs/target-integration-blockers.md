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

## Missing generated startup and board configuration

`nodes/node1_pi_shield/Core/Src/main.c` and
`nodes/node3_power_slab/Core/Src/main.c` call `HAL_Init()`,
`SystemClock_Config()`, `MX_GPIO_Init()`, `MX_FDCAN1_Init()`, and `MX_I2C1_Init()`,
but none of those definitions are present in this checkout, and the corresponding
startup assembly and linker scripts are also absent. The root cross build
therefore does not build the STM32C542 images by default; set
`X19_BUILD_NODE1_ROOT` or `X19_BUILD_NODE3_ROOT` to `ON` once the generated files
land. Those files must be regenerated or supplied by the board owners before a
target image can be built or accepted.

The Node 1 and Node 3 BSPs also depend on generated pin macros that are absent
from their checked-in `main.h` files. This change does not guess those pin
assignments. The target readiness tests are expected to remain red until the
real CubeMX configuration is restored.

## CAN and FDCAN ownership

The G474 root and standalone builds share one FDCAN transport. Both are
configured for 1 Mbit/s arbitration and 5 Mbit/s data. The separate C542
CubeMX2 control-board project uses 4 Mbit/s data. Verify a common data rate,
transceiver settings and bus termination before connecting different boards.
The F446 has classic CAN only. It cannot carry the vehicle CAN FD payloads.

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

On observed bus-off, Node 2 immediately clears motion and requires a
fresh valid thrust command. The controller gets one second for automatic
recovery before firmware requests resynchronization, at most once per
second. The F446 uses bxCAN automatic recovery. Local leak and power
protection continue while offline, and the applications retry pending
alerts on reconnect. A queued emergency remains latched. Verify bus-off,
actual frame delivery and recovery timing on hardware.

The G474 and F4 bench targets lack a DShot transmitter. The normal Node 2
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
(after 250 ms) or a safety stop clears them. A fresh heartbeat alone does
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

The BME280, INA226, INA237, and TMP1075 drivers read the injected I2C bus
(`rov_i2c_bus_t`) and convert raw registers to engineering units per datasheet;
their host tests drive the real driver against a device model in the mock
register file, and no driver carries a value hook. INA226 validates its
manufacturer and die ID; TMP1075N and INA237 have no usable ID register and
validate arguments only. On target, each driver still needs a board
`bsp_i2c_bus()` implementation and, for INA237, a configured I2C peripheral.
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
board integration gap. A fake HAL cannot prove electrical behavior.
The C542 cross build also requires the vendor packs described in the
[CubeMX2 workflow](cubemx2_workflow.md).
