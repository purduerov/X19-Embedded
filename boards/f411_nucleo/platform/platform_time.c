/**
 * @file platform_time.c
 * @brief NUCLEO-F411 platform timing implementation.
 */

#include "bsp.h"
#include "stm32f4xx_hal.h"

#include "../../platform_systick.h"

uint32_t time_get_ms(void) {
    return HAL_GetTick();
}

uint64_t time_get_us(void) {
    return platform_systick_us();
}

void delay_ms(uint32_t ms) {
    HAL_Delay(ms);
}
