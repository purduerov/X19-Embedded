# Hardware Reality Check — 2026-09-28

> **Updated 2026-12-28.** Treat the four 12 V outputs as potentially live.
> See the [Power Slab wiring review](#x19-power-slab-board-node-3).
> For Node 2 use the [newer control-board map](node2_control_board_pinout.md).
> The September findings below refer to the earlier schematic revision.

Audit of the three KiCad boards in `KiCad/Boards/` against the pin assignments
the firmware assumes. This document exists because the answer is not what the
issue tracker implies, and because getting it wrong produces firmware that
compiles, passes its tests, and drives nothing.

## Summary

**At the time of the September review, no board had a layout.** All three `.kicad_pcb` files are
empty stubs with zero footprints placed. Every board is schematic-only.

The pin assignments that firmware and the `target_bsp_*` acceptance tests rely
on do not match any board. Three mutually contradictory sources exist:

| Source | MCU | Says leak probes are | Says emergency cutoff is |
|---|---|---|---|
| `docs/pinout_mappings.md` (was "authoritative") | STM32G431CB | PA4, PA5 | PA6 |
| `tests/hardware/fakes/main.h` (drives the tests) | unspecified | PA4, PA5 | **PC10** |
| `X19-Pi-Shield-Board.kicad_sch` (ground truth) | STM32C542CCT6 | **no such net** | **no such net** |

The schematics are the only ground truth, and they say the functions are not
present.

## The MCU

All three boards use an **STM32C542CCT6** (Cortex-M33, 144 MHz, LQFP-48, dual FDCAN, **256 KB dual-bank Flash with ECC**, **64 KB user data flash**, **64 KB SRAM (32 KB with ECC)** — per [DS_stm32c542cc.pdf](datasheets/DS_stm32c542cc.pdf) `DS15135 - Rev 2`; verified on Node 2 Control Board silicon via STM32CubeProgrammer v2.23.0: Device ID `0x44F`, Rev Z, Bootloader `0x100`).

Relevant to the fake header: this part has **no PC0–PC12 pins** and **no
PF0/PF1**. `PC13` is its only PC pin. Therefore `GPIOC PIN_10`, which the
legacy Node 1 test uses, refers to a pin
that cannot be bonded out. No amount of firmware work can satisfy it on real
silicon.

## Per-board findings

### X19-Pi-Shield-Board (Node 1)

- MCU `IC1`, STM32C542CCT6, SamacSys symbol, `QFP50P900X900X160-48N` footprint.
- **No leak-probe net exists.** PA4 and PA5 are unconnected.
- **No emergency-cutoff net exists.**
- I2C is on **PA8 / PA12**, which are not I2C1 pins on this part. (The doc
  claims BME280 I2C is on PB0/PB1.)
- CAN is not FDCAN here; it is an external MCP2518 over UART on PB12/PB13,
  plus TCAN1044 transceivers.
- `SWCLK` is wired to `VSS_2` (pin 35), a ground pin. `PA14`, the real SWCLK
  pin, has no wire.
- `GPIO_ALERT` is wired to `VREF+` (pin 9).
- `.kicad_pcb` holds 6 footprints: 3 mounting holes, 2 Molex, 1 Pi header. No
  MCU placed.

### X19-Control-Board (Node 2, September revision)

See the [revised control board pinout](node2_control_board_pinout.md) before using these historical findings.

> **Updated (KiCad commit `22fabc2`):** The Control Board was revised and fabricated; see [node2_control_board_pinout.md](node2_control_board_pinout.md) for the current 48-pin `STM32C542CCT6` (`U2`) pin map, peripheral summary, and hardware verification checklist (superseding the 2026-09-28 schematic-only notes below).

- MCU `U1`, STM32C542CCT6, `board_control_manual_lib:STM32C542CCT6`.
- **No `SOL_0..SOL_9` nets.** The ten solenoid low-side N-MOSFETs `Q1..Q10` have
  gates netted **`GATE1`..`GATE10`**, on PA0-PA3, PA7, PB0-PB2, PB10, and VCAP.
  Zero overlap with the fake header's `PB0..PB9`.
- **`GATE10` lands on `VCAP` (pin 22).** `VCAP` is the internal LDO output that
  requires a ~4.7 uF decoupling capacitor to ground. It is instead wired to a
  solenoid gate, and has no decoupling capacitor anywhere. Board-damage class.
- **`PWM_B1` lands on `PH2-BOOT0` (pin 44)**, a boot strap pin, with no strap
  resistor.
- The board's own annotation reads "PWM (Bitbang GPIO)" and "why do gpio
  bitbang for PWM? Cant we just use the STM's timer channels?" So the hardware
  was deliberately drawn for bit-banged PWM, which contradicts the HAL
  `TIM1`/`TIM8` BSP the contract tests require.
- MCU CAN TX/RX are **crossed** relative to the TCAN1044 transceiver. The
  transceiver `STB` pin is floating; the schematic's own note reads
  "<-Tie to Ground".
- `VSS` pin 23 is completely unconnected. `VREF+` / `VREF-` unconnected.
- **No status or heartbeat LED on any GPIO.** The three LEDs are 12 V / 5.2 V /
  3.3 V rail indicators.
- `.kicad_pcb` has zero footprints, duplicate UUIDs, and zero-value UUIDs, so
  it will likely not open cleanly.

### X19-Power-Slab-Board (Node 3)

- MCU `U5`, STM32C542CCT6, DigiKey snapshot symbol.
- **The only board with clean, correct signal assignments:**
  - **I2C1 on PB6 (SCL) / PB7 (SDA)** — correct for this part.
  - **FDCAN1 on PA11 (RX) / PA12 (TX)** — correct for this part.
  - SWD on PA13 / PA14 — correct.

#### Power and telemetry review, 2026-12-28

Checked a KiCad 10 XML netlist exported from the Power Slab project
(`power.kicad_sch` at `2c4c000`). These are schematic findings.
No voltages, timing or fitted parts were verified on a live board.

**Treat the 12 V outputs as potentially live whenever the input is powered.**
PS1 through PS4 tie pin 2 (ON/OFF) to pin 3 (VIN negative). The N option on
[Delta E48SC12030NRFH](https://www.mouser.com/datasheet/2/632/DS_E48SC12030-3106325.pdf)
selects negative logic, so a low primary enable requests ON. The MCU has
no independent enable nets. A software fault latch cannot prove isolation
or control inrush. The board also lacks the LM74700 status signal.
See [issue 326](https://github.com/purduerov/X19-Embedded/issues/326).

| Part | Netlist evidence | Consequence |
|---|---|---|
| PS1–PS4, Delta | ADDR1 is grounded on all four. ADDR0 goes to ground directly or through 10, 22 and 33 kΩ respectively. | The [module address formula and exclusions](https://www.mouser.com/datasheet/2/632/DS_E48SC12030-3106325.pdf) use two octal digits. The proposed 0x40 through 0x43 exceed that range. Review the straps and reserved addresses before assigning a device map. |
| U1, Flex | Only power, control and trim pins exist on the [PKU5511ESI](https://www.mouser.com/datasheet/2/138/FPM_TechSpec_PKU5500E_RevH_2023_06_07_124416_avtf-3104536.pdf). | The logic converter has no PMBus interface. There is no voltage or current reading at 0x44. |
| U3, TI | The [INA237](https://www.ti.com/lit/ds/symlink/ina237.pdf) has A0 and A1 grounded (0x40). VBUS connects to +48 V and R6 is a 1 mΩ input shunt. | This measures the tether. Feeding that voltage to the logic stability check would accept an unmeasured 5.2 V rail. A separate logic monitor is needed. |
| U4, TI | [TMP1075N](https://www.ti.com/lit/ds/symlink/tmp1075.pdf) has A0 grounded (0x48). | Read board temperature independently of the converter temperatures. |

The [address review](https://github.com/purduerov/X19-Embedded/issues/327)
is open pending a corrected board map. On the Delta modules `VOUT_MODE`
uses a one-byte reply and a LINEAR16 exponent of −12. Telemetry and
`STATUS_WORD` use low-byte-first words. A simulated transaction cannot
verify a physical address.

## Firmware verification

The applications own CAN initialization. Startup checks cover call ordering.
Separate G474 and C542 tests compile the platform output code against fake
HALs. The G474 development builds keep PWM startup disabled. The C542 uses DShot on TIM1/TIM2
and drives ten solenoid outputs. Its independent hardware cutoff is unverified.

The Node 1 and 3 test pins are hypothetical. Their hardware contracts stay
open until real pin assignments and generated board support exist.

## Remaining board work

1. Resolve independent hardware cutoff for both Node 2 timer banks.
2. Verify converter polarity, isolation, startup state and independent shutdown
   on the Power Slab. Resolve converter addressing and logic-rail sensing.
3. Route and verify the Pi Shield probes, cutoff and debug pins.
4. Verify each board revision against the routed PCB and generated pin map.
   Confirm all outputs on an isolated bench before vehicle use.

## How to keep the contracts honest

- `tests/hardware/fakes/main.h` now carries a header comment stating that its
  pins are guesses and that a green contract is a statement about logic, never
  about silicon.
- `docs/pinout_mappings.md` is marked SUPERSEDED with the specific errors
  listed.
- The `target_*` tests keep `continue-on-error: true`. A green suite is not
  evidence about hardware, and the `target_*` split exists to keep that
  distinction visible.

## Method and confidence

The original September netlists were derived by hand from the KiCad S-expression text, before the December Power Slab export. Connectivity is by
`(global_label ...)`; both designs are hierarchical with no sheet pins, so
sheet structure does not affect net names.

The Control Board derivation was validated by reproducing datasheet-correct pin
numbers for NRST (7), VREF-/VREF+ (8/9), VDD/VSS (24/23, 36/35, 48/47),
PA13/PA14 (34/37), and PH0/PH1 (5/6). Confidence is high on pin numbers for
that board, and high on the structural findings for all three: the missing
nets, the hard-tied brick `ON/OFF`, the absent LM74700, and the empty `.kicad_pcb`
files are absences and hard straps, not inferences from ambiguous geometry.

Residual uncertainty is in the two conflicting net lists, where a label may
have been missed. That does not affect any conclusion above, because each rests
on either an absence or an unambiguous strap.
