/** Verify the part before HAL, clock, GPIO or CAN setup. */
#ifndef X19_F4_DEVICE_H
#define X19_F4_DEVICE_H

#include "stm32f4xx_hal.h"

#if defined(STM32F411xE) == defined(STM32F446xx)
#error "Select exactly one supported F4 device"
#endif

static inline void f4_require_matching_device(void) {
#if defined(STM32F411xE)
    const uint32_t expected = 0x431U; /* RM0383, DBGMCU_IDCODE */
#else
    const uint32_t expected = 0x421U; /* RM0390, DBGMCU_IDCODE */
#endif
    if (HAL_GetDEVID() != expected) {
        /* Error_Handler touches part-specific timer registers. Stay here instead. */
        __disable_irq();
        for (;;) {
        }
    }
}

#endif
