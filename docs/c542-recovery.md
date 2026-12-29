# Node 2 firmware recovery constraints

**Do not count on recovery over the vehicle CAN connector.** The C542 build
starts at the base of main flash. It contains the Node 2 application and no
resident updater. Keep the four 12 V outputs isolated and treat them as
potentially live at power-up. This review used source files and linked images
only.

## Where the CAN signals go

[ST AN2606 revision 71, section 10, table 21](https://www.st.com/resource/en/application_note/an2606-stm32-microcontroller-system-memory-boot-mode-stmicroelectronics.pdf#page=82)
assigns the STM32C542 system-memory bootloader to **FDCAN2**. Compare that
pin assignment with the [Node 2 schematic record at `22fabc2`](node2_control_board_pinout.md)
and [generated FDCAN1 configuration](../boards/stm32c5_mx2/generated/hal/mx_fdcan1.c).

| MCU pin | Factory bootloader | Control board at `22fabc2` |
| --- | --- | --- |
| PB5 | FDCAN2 RX | BMI270 chip select, U3 |
| PB6 | FDCAN2 TX | BNO085 chip select, U4 |
| PB7 | — | FDCAN1 TX to U1 transceiver |
| PB8 | — | FDCAN1 RX from U1 transceiver |

The transceiver reaches a different peripheral. Changing the running
application's CAN filters or bit timing cannot reroute those traces. Review
the effect on both chip selects before considering system-memory boot.
The [proposed X19 transfer protocol](../bootloader/README.md) requires its
own device implementation. Receiving IDs `0x700` and `0x701` in an
application is insufficient.

The same schematic shows a 10 kΩ pull-down on PH2-BOOT0 and NRST, SWCLK and
SWDIO on J17. Confirm the assembled revision, connector access, reset behavior,
option bytes, device security state and permitted recovery method with the
board owner. Neither boot entry nor debug access was tested.

## What is built today

The [C542 linker script](../boards/stm32c5_mx2/user_modifiable/Device/STM32C542CCT6/stm32c542xc_flash.ld)
defines 256 KiB of ROM starting at `0x08000000` and 64 KiB of RAM. It places
the initial stack at the linked `__StackTop`. The G474 development
application's 16 KiB prefix and stack address are specific to that build.
An update needs a separately reviewed C542 layout. For normal main flash,
[ST RM0522, flash organization](https://www.st.com/resource/en/reference_manual/rm0522-stm32c5xxx-series-advanced-armbased-32bit-mcus-stmicroelectronics.pdf#page=136)
describes two banks, 8 KiB pages and 128-bit words with ECC. Confirm the
actual flash configuration before assigning any region to an updater,
image slots or metadata.

After the [CubeMX2 build dependencies](cubemx2_workflow.md) are available,
these commands compile and inspect the linked vehicle image offline.

~~~sh
python rov.py build control_board -b stm32c5_mx2
python bootloader/tools/firmware_image.py --profile c542 --target control_board \
  boards/stm32c5_mx2/build/debug_GCC_STM32C542CCT6/stm32c5_mx2.elf
~~~

The check covers architecture, vector location, stack, handler ranges,
entry point, node symbols and size. It cannot establish recovery on a board.

## Decisions before field updates

1. Establish an independent recovery path with the board owner. Require a
   documented way to recover even when the application cannot start. Resolve
   the [electrical blockers](target-integration-blockers.md) before bench work.
2. Specify image identity, authenticity, version policy, allowable flash
   ranges, recovery metadata, boot confirmation and rollback. Budget complete
   erase pages for every region and account for partially programmed words.
3. Model loss of power at each erase, write, verification and confirmation
   boundary. Test invalid vectors, a wrong board or node, interrupted transfers,
   repeated frames and a new image that fails to confirm. Require a known-good
   image or a reachable recovery mode after every interruption.
4. Validate on an isolated, unloaded board of the confirmed revision before
   making any vehicle recovery claim. Record the exact build, board revision,
   recovery route and observed output states through reset.
