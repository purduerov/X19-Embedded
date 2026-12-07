# Middleware, utilities and board parts

Read this file only when the request uses middleware, a utility other than `Basic_stdio` (printf, UART entry of `identifiers.md`), or a board part driver. Rules verified on MX2 1.2.0 (STM32H7P lists on 1.1.2).

## Utilities and middleware (same lists on C5, G5 and H7P)

`utilities enable-utility -n` and `middleware enable-middleware -n` take the readable `name`, not the `id`: `-n Basic_stdio` works, `-n Basic_STDIO` fails.

- Utilities: `Syscalls` (on by default on C5 and G5), `Basic_stdio` (stdio), `Advanced_Trace`, `Adv_Trace`, `Sequencer`, `EEPROM_Emulation`, `Thread-safe libc`.
- Middleware: `FreeRTOS`, `FileX`, `LevelX`, `LwIP`, `USBX`, `USBPD`, `STCryptoLib`, `OpenBootloader`, `STFCF`, `HSP Engine`, and `stm32partner_*` libraries.

Without `-v`, `enable-utility` and `enable-middleware` take the latest compatible version. When its `pack.installed` is `false` in `get-available-utilities` or `get-available-middleware`, MX2 downloads the pack: allow 600 s, and report the pack name and version.

After enabling and configuring a utility or middleware, run `composer resolve-dependencies -p <ioc2>` and save. MX2's default `optimistic` strategy matches the GUI and records selected components as dependencies, so disabling the parent removes them. Do not add a component offered as a dependency with `composer add-component`: MX2 marks it `userAdded: true`, so it remains after the parent is disabled. Check remaining fixes after resolution; do not add `Device:STM32 HAL` or `LL` drivers, because MX2 resolves those hardware dependencies during generation.

## FreeRTOS timebase (verified on C5, G5 and H7P)

FreeRTOS keeps SysTick, so the HAL needs another timebase; until then HALCore reports a warning. In the phase that adds the FreeRTOS components, set HALCore `common/timebase_feature/hal_timebase_selection` = `TIM`, enable a timer that the request does not use, and save. Then run `--list-parameters` on HALCore (`--match timebase`) and set `common/timebase_feature/timer_selection` = that timer: enabling it does not select it. Never read `timer_selection` before that save: before `TIM`, MX2 answers `Parameter not found`, and until a timer is enabled, its `allowed` is empty, so enable one and save instead of stopping. Example on NUCLEO-G564RE, as in ST's FreeRTOS examples for NUCLEO-C562RE: `peripherals enable --peripheral TIM6` (no mode), then `timer_selection` = `TIM6`.

## Board parts (verified on C5 and G5)

Use a part driver only when the user asks for one; before choosing one yourself, ask, because users may keep HAL or LL. Without that choice, drive a board LED or button with HAL or LL (GPIO entry of `identifiers.md`). A project created from an MCU has no mounted parts: add a standalone part (`parts search-standalone-parts`, then `parts add-standalone-part`) only on request. `parts get-mounted-parts -p <ioc2>` lists a board's parts by `referenceOnBoard`, and `parts enable-part -p <ioc2> -r <reference>` enables a driver. Example on NUCLEO-C562RE: `LD1` (LED) and `B1` (button).

A part also needs its HAL resources: configure them, then bind them in the part's `resourcesAllocation` parameters, in the same phase. Without the binding, MX2 generates the part and reports nothing, but its header is missing and the generated code uses undefined macros. The part's `sw-config` resource is `<pcb>__<referenceOnBoard>` (both from `get-mounted-parts`), and a binding lists only pins already configured in the HAL GPIO group. Parameters differ per part and flavor (LED: GPIO or PWM; button: EXTI and debounce), so follow ST's example for that part and board, for example `STM32CubeC5/examples/parts/led/blinking_gpio/NUCLEO-C562RE`. Example on NUCLEO-C562RE, GPIO flavors (verified on C5):

- `LD1`: PA5 as `OUTPUT`, then `MB2213__LD1` `resourcesAllocation/gpioCfg/pinCfg` = `PA5`.
- `B1`: PC13 as `INPUT` with EXTI `INTERRUPT` on `RISING_FALLING` (GPIO entry of `identifiers.md`), then `MB2213__B1` `resourcesAllocation/gpioCfg/gpioCfg` = `PC13`.

After generation, `generated/parts` holds the header of each part (here `mx_led.h` and `mx_button.h`).
