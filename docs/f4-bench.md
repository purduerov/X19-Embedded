# F411RE and F446RE bench images

**Rebuild older F4 images before use.** Older `f411_*.elf` and
`f446_*.elf` files were copies of a single F446 build. The runtime clock
branch could not replace the linked vector table or HAL device headers.

Both targets use [the shared F4 directory](../boards/f411_nucleo).
Select by part number. These commands only build firmware.

```sh
./rov build rnd -b f411
./rov build rnd -b f446
```

| Board | CMSIS definition | Vector entries | ID in DBGMCU | CAN |
|---|---|---|---|---|
| [F411RE](https://www.st.com/resource/en/datasheet/stm32f411re.pdf) | `STM32F411xE` | 102 | [0x431, RM0383](https://www.st.com/resource/en/reference_manual/rm0383-stm32f411xce-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=810) | Unavailable. The board functions return failure. |
| [F446RE](https://www.st.com/en/microcontrollers-microprocessors/stm32f446re.html) | `STM32F446xx` | 113 | [0x421, RM0390](https://www.st.com/resource/en/reference_manual/rm0390-stm32f446xx-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=1279) | Classic CAN1. The scanner and sensor examples reserve PB8/PB9 for I²C. |

The two RE parts share the 512 KiB flash and 128 KiB SRAM layout in
[`STM32F446xx_FLASH.ld`](../boards/f411_nucleo/STM32F446xx_FLASH.ld).
Each image compiles its own HAL and startup assembly. The
[research project](../nodes/testing_and_rnd/README.md) builds for F446 only.
Both boards have simulated leak and power inputs. Neither can drive the
vehicle DShot outputs.

## Offline checks

CI checks vector table size and linked symbols for each node image. It
also runs the ARM instructions in [the part check](../boards/f411_nucleo/platform/f4_device.h)
for all 4,096 possible 12-bit device IDs using Unicorn 2.1.4. To reproduce
after installing that Python package and building both scanner targets,
run the following commands in a POSIX shell.

```sh
dir=build/arm-m4-debug/boards/f411_nucleo
python tests/hardware/check_f4_device.py f411 "$dir/f411_i2c_scanner.elf"
python tests/hardware/check_f4_device.py f446 "$dir/f446_i2c_scanner.elf"
```

The emulator starts at `main` and stops before `HAL_Init`. On a mismatch
the firmware masks interrupts and waits. The guard cannot prevent writing
an incorrect file or verify board wiring, package, memory capacity,
boot code before `main`, or electrical behavior.

## CubeMX and custom projects

The checked-in [CubeMX project](../boards/f411_nucleo/f411_nucleo.ioc)
describes an F446. Its generation key is `f446`. No F411 CubeMX project is
present. After regenerating the F446 project, check the entry guard,
device-specific clock setup and CAN selection on both builds.

For a new project with only an `.ioc`, [the CMake selector](../boards/bench/device.cmake)
uses the current part number each time the project changes. Only the
F411RE, F446RE and G474RE can borrow bench sources. Other parts need
their own generated startup, linker script and board support. The selector
cannot verify that a custom PCB uses the same pins. Inspect custom
`CMakeLists.txt` files created with older tools, which may still choose the
first startup file they find. The generator preserves existing files.

The F411 device header and GCC startup come from
[ST CMSIS Device F4 v2.6.11](https://github.com/STMicroelectronics/cmsis-device-f4/tree/0fa0e489e053fa1ca7790bb40b4d76458f64c55d)
under [Apache 2.0](../boards/f411_nucleo/Drivers/CMSIS/LICENSE.txt).
The header is unchanged. The assembly has a local change notice and
trailing whitespace removed. Both files are included for offline builds.
