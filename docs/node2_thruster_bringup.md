# Node 2 Control Board Thruster Bring-Up Runbook (`STM32C542CCT6`)

This runbook covers end-to-end bench bring-up on the fabricated **Node 2 Control Board (`STM32C542CCT6`)**:

**Pi 5 / CAN FD Adapter** -> **FDCAN1 (`PB7`/`PB8`, 1 Mbps / 4 Mbps BRS, ID `0x100`)** -> **Node 2 `app.c`** -> **TIM1 + TIM2 LPDMA1 Burst DShot300 (`J8`–`J15`)** -> **Bluejay 3D ESCs**

---

## 1. Prerequisites & Hardware Checklist

- **Target PCB:** Node 2 Control Board (`STM32C542CCT6`), powered at 3.3 V / 12 V.
- **ST-Link SWD:** Connected to `J17` (`NRST`, `SWCLK` `PA14`, `SWDIO` `PA13`, `GND`).
- **CAN FD Bus:** Connected to `U1` (`TCAN1044`) CANH/CANL with 120 ohm termination on both ends.
- **ESCs:** Bluejay ESCs flashed in **3D / Bidirectional Mode** (via `tools/esc_passthrough` + `esc-configurator.com`), powered by a current-limited 12 V bench supply (>= 9 A limit per `docs/dshot_hardware_architecture.md`).
- **Channel Map (`J8`–`J15`):**
  - `ch 0..3` (`PWM1..PWM4`, `J8..J11`): `PA11` (`TIM1_CH4`), `PA10` (`TIM1_CH3`), `PA9` (`TIM1_CH2`), `PA8` (`TIM1_CH1`)
  - `ch 4..7` (`PWM5..PWM8`, `J12..J15`): `PA0..PA3` (`TIM2_CH1..CH4`)

---

## 2. Build & Flash Node 2

```powershell
# 1. (First time after git pull) Restore CubeMX2 HAL2 packs locally:
python rov.py generate stm32c5_mx2

# 2. Build Node 2 Control Board firmware (STM32C542CCT6 @ 144 MHz HSE):
python rov.py build control_board -b stm32c5_mx2

# 3. Flash over ST-Link SWD:
python rov.py flash control_board -b stm32c5_mx2
```

- **Expected on boot:** Debug LED `D2` (`PB9`) toggles at 100 Hz nav telemetry cadence (`~50 Hz` blink), and Node 2 streams DShot `0` (motor stop) for `3000 ms` so all 8 ESCs complete their rising arming chime.

---

## 3. Bring Up CAN FD on Raspberry Pi 5 (`can0`)

```bash
sudo ip link set can0 down 2>/dev/null || true
sudo ip link set can0 up type can bitrate 1000000 dbitrate 4000000 fd on
```

Verify Node 2 is transmitting `0x200` (100 Hz Nav Telemetry):

```bash
python rov.py can sniff -i can0 -t 2
```

---

## 4. Spin Thrusters Safely (Props Off First!)

`0x100` carries **8 signed `int16_t` values (`-1000..+1000`, `0` = stop)** packed little-endian (`<8h`) with `FD_BRS` at **>= 10 Hz** (default `50 Hz`; heartbeat timeout is `250 ms` and auto-recovers when `0x100` resumes):

```bash
# Spin all 8 channels gently forward (+150/1000) for 2 seconds, then return to 0:
python rov.py can -i can0 pwm 150 --hz 50 -t 2.0

# Test reverse (-150/1000) on all channels:
python rov.py can -i can0 pwm -150 --hz 50 -t 2.0

# Test individual channels (e.g. only PWM1 = +200, rest = 0):
python rov.py can -i can0 pwm 200 0 0 0 0 0 0 0 --hz 50 -t 2.0

# Emergency stop (0x001, latches disarmed until MCU reset):
python rov.py can -i can0 estop
```

---

## 5. Tuning & Troubleshooting

- **Slew rate:** Defined by `ROV_THRUSTER_SLEW_UNITS_PER_SEC` (default `600`) in `shared/include/rov_parameters.h`. Keep within `500–800` for T200s to prevent BEMF desync.
- **Heartbeat timeout:** `ROV_HEARTBEAT_TIMEOUT_MS` (`250 ms`) in `shared/include/rov_parameters.h` (single source of truth for C, C++, and Python tools via `tools/rov_params.py`).
- **Live debug logs (no UART on Node 2):** Run `python rov.py monitor --rtt` over ST-Link SWD.
- **Thruster doesn't arm:** Confirm 24 MHz HSE crystal (`Y1`) is oscillating, `D2` (`PB9`) is blinking, and `TIM1`/`TIM2` output `3.333 us` DShot300 frames (`180` / `360` ticks) during the 3 s arming window.
