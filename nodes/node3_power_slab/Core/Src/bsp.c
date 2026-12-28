/**
 * @file bsp.c
 * @brief Board Support Package Implementation for Node 3 (Power Slab).
 * @author Purdue ROV Embedded Team
 *
 * Implements low-level hardware routines for Node 3:
 * - Converter control only when a verified enable interface is present
 * - Logic rail monitoring remains unavailable on the current schematic
 * - TI LM74700-Q1 ideal diode status check
 * - TMP1075 PCB temperature reading
 * - System timers & diagnostic LED
 *
 * Note: Under host unit testing (-DROV_UNIT_TEST), mock_bsp.c provides the
 * implementation. This file is compiled when targeting bare-metal hardware.
 */

#ifndef ROV_UNIT_TEST

#include "bsp.h"
#include "can_interface.h"
#include <math.h>

#if __has_include("main.h")
#include "main.h"
#endif

#include "../../../../boards/platform_systick.h"

void bsp_init(void) {
    /* Peripheral init is performed in main.c by STM32CubeMX generated code */
}

uint32_t time_get_ms(void) {
#if defined(HAL_GetTick) || defined(STM32C5) || defined(STM32G4) || defined(USE_HAL_DRIVER)
    return HAL_GetTick();
#else
    return 0;
#endif
}

uint64_t time_get_us(void) {
    return platform_systick_us();
}

void delay_ms(uint32_t ms) {
#if defined(HAL_Delay) || defined(STM32C5) || defined(STM32G4) || defined(USE_HAL_DRIVER)
    HAL_Delay(ms);
#else
    (void)ms;
#endif
}

void led_toggle(void) {
#if defined(LED_HEARTBEAT_GPIO_Port) && defined(LED_HEARTBEAT_Pin)
    HAL_GPIO_TogglePin(LED_HEARTBEAT_GPIO_Port, LED_HEARTBEAT_Pin);
#endif
}

void led_set(bool state) {
#if defined(LED_HEARTBEAT_GPIO_Port) && defined(LED_HEARTBEAT_Pin)
    HAL_GPIO_WritePin(LED_HEARTBEAT_GPIO_Port, LED_HEARTBEAT_Pin, state ? GPIO_PIN_SET : GPIO_PIN_RESET);
#else
    (void)state;
#endif
}

void bsp_power_brick_enable(uint8_t brick_idx) {
    /* The current slab has no MCU enable wires. A future isolated control
     * interface must specify its MCU-side active level explicitly. */
#if defined(BRICK1_EN_GPIO_Port) && defined(BRICK1_EN_Pin)
    switch (brick_idx) {
    case 0:
        HAL_GPIO_WritePin(BRICK1_EN_GPIO_Port, BRICK1_EN_Pin, BRICK_EN_ACTIVE_STATE);
        break;
    case 1:
        HAL_GPIO_WritePin(BRICK2_EN_GPIO_Port, BRICK2_EN_Pin, BRICK_EN_ACTIVE_STATE);
        break;
    case 2:
        HAL_GPIO_WritePin(BRICK3_EN_GPIO_Port, BRICK3_EN_Pin, BRICK_EN_ACTIVE_STATE);
        break;
    case 3:
        HAL_GPIO_WritePin(BRICK4_EN_GPIO_Port, BRICK4_EN_Pin, BRICK_EN_ACTIVE_STATE);
        break;
    default:
        break;
    }
#else
    (void)brick_idx;
#endif
}

void bsp_power_brick_disable_all(void) {
#if defined(BRICK1_EN_GPIO_Port) && defined(BRICK1_EN_Pin)
    const uint32_t inactive = BRICK_EN_ACTIVE_STATE == GPIO_PIN_SET ? GPIO_PIN_RESET : GPIO_PIN_SET;
    HAL_GPIO_WritePin(BRICK1_EN_GPIO_Port, BRICK1_EN_Pin, inactive);
    HAL_GPIO_WritePin(BRICK2_EN_GPIO_Port, BRICK2_EN_Pin, inactive);
    HAL_GPIO_WritePin(BRICK3_EN_GPIO_Port, BRICK3_EN_Pin, inactive);
    HAL_GPIO_WritePin(BRICK4_EN_GPIO_Port, BRICK4_EN_Pin, inactive);
#endif
}

uint32_t bsp_get_logic_voltage_mv(void) {
    /* U3 measures the tether. No 5.2 V monitor is routed. */
    return 0U;
}

bool bsp_lm74700_status_ok(void) {
    /* Read ideal diode status flag GPIO; fail closed if unconfigured */
#if defined(LM74700_STAT_GPIO_Port) && defined(LM74700_STAT_Pin)
    return (HAL_GPIO_ReadPin(LM74700_STAT_GPIO_Port, LM74700_STAT_Pin) == GPIO_PIN_SET);
#else
    return false;
#endif
}

float bsp_get_pcb_temperature_c(void) {
    /* Fail closed (NaN) until TMP1075 hardware driver is wired on target */
    return NAN;
}

#endif /* ROV_UNIT_TEST */
