# Node 2 Control Board Pinout (`STM32C542CCT6`)

- **KiCad Source:** Commit `22fabc2` (`Update X19-Control-Board.zip`) — extracted from `X19-Control-Board.kicad_sch` and sub-sheets (`Sensors_Telemetry.kicad_sch`, `Voltage_conv_prot.kicad_sch`).
- **MCU:** `U2` — `STM32C542CCT6` (LQFP-48, Cortex-M33 @ 144 MHz with FPU/MPU/DSP, 8 KB ICACHE, **256 KB dual-bank Flash with ECC**, **64 KB user data flash**, **64 KB SRAM (32 KB with ECC)**, 2x FDCAN, 2x LPDMA).
- **Datasheet:** [DS_stm32c542cc.pdf](datasheets/DS_stm32c542cc.pdf) (`DS15135 - Rev 2`).
- **Silicon Verification (`STM32CubeProgrammer v2.23.0` over ST-Link SWD):** Device ID `0x44F`, Rev Z, NVM size `256 KBytes`, Bootloader `0x100`, Target Voltage `3.21V`.

---

## Debug LED and Power Indicator LEDs

- **Debug LED (`D2`):** `PB9` (Pin 46), net `DEBUG` -> `D2` (Orange LED, Anode pin 2 -> Cathode pin 1) -> `R7` (120 ohm) -> `GND` (**Active-HIGH**).
- **Power-Rail Indicators:** `D3` Blue (`12V`), `D4` Green (`5.2V`), `D5` Red (`3.3V`).

---

## Full `U2` (`STM32C542CCT6`) 48-Pin Map

| Pin | STM32 Pin | Net Name | Connected Component(s) / Function |
|---:|---|---|---|
| 1 | `PE2` | `RST_BN0` | `U4.9` (BNO085 Module Reset) |
| 2 | `PC13` | `INT_BN0` | `U4.6` (BNO085 Module Interrupt) |
| 3 | `PC14-OSC32_IN` | `5.2V_ALERT` | `U5.3` (INA237 5.2V Alert), `R31` (10 kOhm pull-up to `3.3V`) |
| 4 | `PC15-OSC32_OUT` | `12V_ALERT` | `U6.3` (INA237 12V Alert), `R32` (10 kOhm pull-up to `3.3V`) |
| 5 | `PH0-OSC_IN` | `OSC_IN` | `Y1.1` (24 MHz crystal `ECS-240-8-37B-CKY-TR`), `C7` (8 pF) |
| 6 | `PH1-OSC_OUT` | `OSC_OUT` | `R2` (0 ohm) -> `Y1.3` (24 MHz crystal), `C8` (8 pF) |
| 7 | `NRST` | `nRST` | `J17.1` (SWD/Debug header), `C2` (0.1 uF to GND) |
| 8 | `VREF-` | `GND` | Ground rail |
| 9 | `VREF+` | `GND` | Ground rail *(note: tied to `GND` in schematic)* |
| 10 | `PA0` | `PWM5` | `J12.3` (PWM5 3-pin header) |
| 11 | `PA1` | `PWM6` | `J13.3` (PWM6 3-pin header) |
| 12 | `PA2` | `PWM7` | `J14.3` (PWM7 3-pin header) |
| 13 | `PA3` | `PWM8` | `J15.3` (PWM8 3-pin header) |
| 14 | `PA4` | `MOSI` | `U3.14` (BMI270 SDX), `U4.8` (BNO085), `J19.1` (SPI header) |
| 15 | `PA5` | `SCLK` | `U3.13` (BMI270 SCX), `U4.4` (BNO085), `J19.3` (SPI header) |
| 16 | `PA6` | `MISO` | `U3.1` (BMI270 SDO), `U4.5` (BNO085), `J19.2` (SPI header) |
| 17 | `PA7` | `SOL1A` | `R15` (220 ohm) -> `Q1` gate (`AO3400A`), `R11` (10 kOhm pull-down) |
| 18 | `PB0` | `SOL1B` | `R16` (220 ohm) -> `Q2` gate (`AO3400A`), `R12` (10 kOhm pull-down) |
| 19 | `PB1` | `SOL2A` | `R17` (220 ohm) -> `Q3` gate (`AO3400A`), `R13` (10 kOhm pull-down) |
| 20 | `PB2` | `SOL2B` | `R18` (220 ohm) -> `Q4` gate (`AO3400A`), `R14` (10 kOhm pull-down) |
| 21 | `PB10` | `SCL` | `U5.5` (INA237 5.2V), `U6.5` (INA237 12V), `J7.2` (I2C JST-GH), `R1` (10 kOhm pull-up) |
| 22 | `VCAP` | `Net-(U2-VCAP)` | `C1` (2.2 uF to GND) |
| 23 | `VSS` | `GND` | Ground rail |
| 24 | `VDD` | `3.3V` | 3.3 V power rail |
| 25 | `PB12` | `SOL5B` | `R30` (220 ohm) -> `Q10` gate (`AO3400A`), `R28` (10 kOhm pull-down) |
| 26 | `PB13` | `SOL5A` | `R29` (220 ohm) -> `Q9` gate (`AO3400A`), `R27` (10 kOhm pull-down) |
| 27 | `PB14` | `SOL4B` | `R26` (220 ohm) -> `Q8` gate (`AO3400A`), `R22` (10 kOhm pull-down) |
| 28 | `PB15` | `SOL4A` | `R25` (220 ohm) -> `Q7` gate (`AO3400A`), `R21` (10 kOhm pull-down) |
| 29 | `PA8` | `PWM4` | `J11.3` (PWM4 3-pin header) |
| 30 | `PA9` | `PWM3` | `J10.3` (PWM3 3-pin header) |
| 31 | `PA10` | `PWM2` | `J9.3` (PWM2 3-pin header) |
| 32 | `PA11` | `PWM1` | `J8.3` (PWM1 3-pin header) |
| 33 | `PA12` | `SDA` | `U5.4` (INA237 5.2V), `U6.4` (INA237 12V), `J7.3` (I2C JST-GH), `R6` (10 kOhm pull-up) |
| 34 | `PA13` | `SWDIO` | `J17.3` (SWD/Debug header) |
| 35 | `VSS` | `GND` | Ground rail |
| 36 | `VDD` | `3.3V` | 3.3 V power rail |
| 37 | `PA14` | `SWCLK` | `J17.2` (SWD/Debug header) |
| 38 | `PA15` | `SOL3B` | `R24` (220 ohm) -> `Q6` gate (`AO3400A`), `R20` (4.7 kOhm pull-down) |
| 39 | `PB3` | `SOL3A` | `R23` (220 ohm) -> `Q5` gate (`AO3400A`), `R19` (10 kOhm pull-down) |
| 40 | `PB4` | `INT_BMI` | `U3.4` (BMI270 INT1) |
| 41 | `PB5` | `CS_BMI` | `U3.12` (BMI270 CSB) |
| 42 | `PB6` | `CS_BN0` | `U4.7` (BNO085 Module CS) |
| 43 | `PB7` | `CAN_TX` | `U1.1` (TCAN1044AEVDRQ1 TXD) |
| 44 | `PH2-BOOT0` | `Net-(U2-PH2-BOOT0)` | `R5` (10 kOhm pull-down to GND) |
| 45 | `PB8` | `CAN_RX` | `U1.4` (TCAN1044AEVDRQ1 RXD) |
| 46 | `PB9` | `DEBUG` | `D2.2` (Orange Debug LED Anode -> `R7` 120 ohm -> GND) |
| 47 | `VSS` | `GND` | Ground rail |
| 48 | `VDD` | `3.3V` | 3.3 V power rail |

---

## Peripheral Pins Summary (with `DS15135` Verified Alternate Functions)

- **Debug LED:** `PB9` (Pin 46) — `DEBUG` (`D2`, Orange, active-HIGH)
- **SWD / Programming (`J17`):**
  - `PA13` (Pin 34) — `SWDIO` (`AF0: JTMS/SWDIO`)
  - `PA14` (Pin 37) — `SWCLK` (`AF0: JTCK/SWCLK`)
  - `NRST` (Pin 7) — `nRST`
- **CAN (`U1` TCAN1044AEVDRQ1, `FDCAN1`):**
  - `PB7` (Pin 43) — `CAN_TX` (`AF9: FDCAN1_TX`) — **Verified**
  - `PB8` (Pin 45) — `CAN_RX` (`AF9: FDCAN1_RX`) — **Verified**
- **SPI Bus (`SPI1`: BMI270 `U3`, BNO085 `U4`, Header `J19`):**
  - `PA4` (Pin 14) — `MOSI` (`AF4: SPI1_MOSI`) — **Verified**
  - `PA5` (Pin 15) — `SCLK` (`AF5: SPI1_SCK`) — **Verified**
  - `PA6` (Pin 16) — `MISO` (`AF5: SPI1_MISO`) — **Verified**
  - `PB5` (Pin 41) — `CS_BMI` (`U3`)
  - `PB4` (Pin 40) — `INT_BMI` (`U3`)
  - `PB6` (Pin 42) — `CS_BN0` (`U4`)
  - `PC13` (Pin 2) — `INT_BN0` (`U4`)
  - `PE2` (Pin 1) — `RST_BN0` (`U4`)
- **I2C Bus (`I2C1`: INA237 `U5` 5.2V, INA237 `U6` 12V, Header `J7` JST-GH):**
  - `PB10` (Pin 21) — `SCL` (`AF4: I2C1_SCL`) — **Verified**
  - `PA12` (Pin 33) — `SDA` (`AF8: I2C1_SDA`) — **Verified**
  - `PC14` (Pin 3) — `5.2V_ALERT` (`U5` Alert, 10 kOhm pull-up)
  - `PC15` (Pin 4) — `12V_ALERT` (`U6` Alert, 10 kOhm pull-up)
- **PWM Outputs (`TIM1` & `TIM2`, `J8`–`J15`):**
  - `PA11` (Pin 32) — `PWM1` (`J8`, `AF1: TIM1_CH4`) — **Verified**
  - `PA10` (Pin 31) — `PWM2` (`J9`, `AF1: TIM1_CH3`) — **Verified**
  - `PA9` (Pin 30) — `PWM3` (`J10`, `AF1: TIM1_CH2`) — **Verified**
  - `PA8` (Pin 29) — `PWM4` (`J11`, `AF1: TIM1_CH1`) — **Verified**
  - `PA0` (Pin 10) — `PWM5` (`J12`, `AF1: TIM2_CH1`) — **Verified**
  - `PA1` (Pin 11) — `PWM6` (`J13`, `AF1: TIM2_CH2`) — **Verified**
  - `PA2` (Pin 12) — `PWM7` (`J14`, `AF1: TIM2_CH3`) — **Verified**
  - `PA3` (Pin 13) — `PWM8` (`J15`, `AF1: TIM2_CH4`) — **Verified**
- **Solenoid MOSFET Drivers (`Q1`–`Q10`, AO3400A):**
  - `PA7` (Pin 17) — `SOL1A` (`Q1`) | `PB0` (Pin 18) — `SOL1B` (`Q2`)
  - `PB1` (Pin 19) — `SOL2A` (`Q3`) | `PB2` (Pin 20) — `SOL2B` (`Q4`)
  - `PB3` (Pin 39) — `SOL3A` (`Q5`) | `PA15` (Pin 38) — `SOL3B` (`Q6`)
  - `PB15` (Pin 28) — `SOL4A` (`Q7`) | `PB14` (Pin 27) — `SOL4B` (`Q8`)
  - `PB13` (Pin 26) — `SOL5A` (`Q9`) | `PB12` (Pin 25) — `SOL5B` (`Q10`)
- **Clock / Boot / Power:**
  - `PH0` / `PH1` (Pins 5–6) — 24 MHz HSE crystal (`Y1`)
  - `PH2-BOOT0` (Pin 44) — 10 kOhm pull-down to `GND` (`R5`)
  - `VCAP` (Pin 22) — 2.2 uF to `GND` (`C1`)
  - `VDD` (Pins 24, 36, 48) — `3.3V` | `VSS` (Pins 23, 35, 47) & `VREF-`/`VREF+` (Pins 8, 9) — `GND`

---

## Hardware Review and Verification Checklist

### Resolved Since the 2026-09-28 Audit
- `VCAP` (Pin 22) now has `C1` (2.2 uF to `GND`) instead of a solenoid gate.
- `PH2-BOOT0` (Pin 44) now has `R5` (10 kOhm pull-down to `GND`) instead of `PWM_B1`.
- `VSS` (Pin 23) is properly connected to `GND`.
- `PB9` (Pin 46) provides an active-HIGH debug LED (`D2`).
- Physical PCB is manufactured and reachable over ST-Link SWD.

### Datasheet Verification Results (`DS15135 - Rev 2`)
- **All Peripheral Pin Assignments Valid:** Every hardware bus and timer output on Node 2 (`FDCAN1` on `PB7`/`PB8`, `SPI1` on `PA4`–`PA6`, `I2C1` on `PB10`/`PA12`, `TIM1` CH1–CH4 on `PA8`–`PA11`, and `TIM2` CH1–CH4 on `PA0`–`PA3`) is directly supported by `STM32C542CCT6` alternate functions (`DS15135` pp. 46–47).
- **`VREF+` (Pin 9) Tied to `GND`:** Explicitly permitted by `DS15135` p. 10 ("`VREF+` can be grounded when ADCs and DAC are not active"). Firmware must **not** enable the internal ADC or DAC.
- **`VCAP` (Pin 22) `2.2 uF` (`C1`):** Matches `DS15135` p. 10 / p. 49 (`COUT = 2.2 uF` typical).
- **JTAG Reset-Default Pins (`PA15`, `PB3`, `PB4`):** `PA15` (`SOL3B`, `AF0: JTDI`), `PB3` (`SOL3A`, `AF0: JTDO/TRACESWO`), and `PB4` (`INT_BMI`, `AF0: NJTRST`) default to JTAG functions out of reset and must be reconfigured to GPIO in firmware (without disturbing SWD on `PA13`/`PA14`). `PA15` also uses a `4.7 kOhm` pull-down (`R20`) vs `10 kOhm` on the other solenoid gates.
- **Sensor Bus Note:** Schematic includes `BMI270` (`U3`) and `BNO085` (`U4`) on `SPI1`, two `INA237` monitors (`U5`, `U6`) on `I2C1`, and external `I2C1` JST-GH header `J7` (e.g. for MS5837 depth sensor).
- **Linker Script:** `boards/stm32c5/STM32C542xx_FLASH.ld` has been updated to `256K` Flash / `64K` RAM (and will be replaced by CubeMX auto-generation via `python rov.py generate stm32c5` once STM32CubeMX with the STM32C5 pack is installed).
