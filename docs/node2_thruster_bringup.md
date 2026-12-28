# Node 2 control board checks before thruster bring-up

> **Keep ESCs, motors and pneumatic loads disconnected.** Treat all four
> power slab 12 V outputs as potentially live at power-up. The C542 has
> a software brake, but an independent cutoff for both DShot banks is
> unverified. Review the [board findings](board_findings.md#x19-power-slab-board-node-3)
> and [target blockers](target-integration-blockers.md) before using hardware.

## Build and check the C542 configuration offline

Follow the [CubeMX2 instructions](cubemx2_workflow.md#build-the-checked-in-c542-firmware-without-regenerating-it)
to restore missing ST packs. From the repository root, run

```sh
python rov.py build control_board -b stm32c5_mx2
python rov.py can timing
```

The C542 control board uses FDCAN1 on PB7 (TX) and PB8 (RX). The Raspberry
Pi adapter for this bus needs CAN FD with 1 Mbit/s arbitration and 4 Mbit/s
data. The G474 development board uses 5 Mbit/s data on a separate bus.
`python rov.py can timing --shared-bus` currently exits 1. Neither command
opens an interface, changes bus settings or measures signal quality.

## Exercise the commands in host simulation

Start a [private SIL bridge](sil_simulation_guide.md) on the indicated port.
The following examples affect that simulation. The last command latches the
simulated emergency stop, so run it last.

```sh
python rov.py can --sil localhost:8765 sniff -t 2
python rov.py can --sil localhost:8765 pwm 100 0 0 0 0 0 0 0 --hz 50 -t 1
python rov.py can --sil localhost:8765 estop
```

The historical `pwm` name accepts **signed throttle**. Frame `0x100` carries
eight little-endian signed 16-bit values from −1000 to +1000. One argument
sets all channels. Zero requests a ramp back to neutral and refreshes the
heartbeat. The CLI attempts a final zero frame. Successful transmission
provides no independent evidence of cutoff.

After the three-second arming gate, the first firmware step more than
250 ms after the last valid thrust command forces neutral and clears the
solenoids. A fresh thrust command can resume motion after a heartbeat lapse.
A valid `0x001` emergency stop stays latched.

## Measurements still needed

- Confirm the board revision, pin routing and independent stop path with
  the hardware owner. The [C542 pinout](node2_control_board_pinout.md)
  lists the SWD header J17 and the ESC signal headers J8 through J15.
- On an isolated, unloaded setup, check signal timing on both timer banks.
  Channels 0–3 use TIM1 channels 4–1 on PA11 to PA8. Channels 4–7 use
  TIM2 channels 1–4 on PA0 to PA3. At DShot300, about 3.33 µs is **one bit**.
  Check the full 16-bit word and idle gap. Verify arming, heartbeat loss,
  a latched stop and DMA faults independently on both banks.
- Record the Pi interface settings and error counters before and after
  two-way traffic. Confirm reception of the expected 100 Hz `0x200`
  navigation stream and verify identifier filtering and bus-off recovery.
  On an already configured Linux interface, inspect it with

  ```sh
  ip -details -statistics link show can0
  python rov.py can -i can0 sniff -t 2
  ```

These checks leave powered thruster evaluation pending a verified independent
cutoff, the actual ESC configuration and a board-specific acceptance procedure.
