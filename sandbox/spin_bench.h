#pragma once

#include "bsp_safety.h"
#include "spin_guard.h"
#include "stm32g4xx_hal.h"

/* No assumed button pin, polarity or cutoff. A verified bench adapter must
 * provide a nonblocking sample. Missing input leaves PA8 high impedance. */
extern spin_input_t spin_operator_input(void) __attribute__((weak));

static inline void spin_bench_run(bool (*init)(void), bool (*send_frame)(uint16_t)) {
    spin_guard_t guard = {0};
    bool initialized = false;
    bool failed = false;

    /* CubeMX configures the pins but does not start PWM. Keep this example
     * independent of the general board setup and any optional PWM code. */
    GPIO_InitTypeDef idle = {.Pin = GPIO_PIN_8, .Mode = GPIO_MODE_INPUT, .Pull = GPIO_NOPULL};
    HAL_GPIO_Init(GPIOA, &idle);
    bsp_watchdog_init(100U);
    for (;;) {
        spin_input_t input = !failed && spin_operator_input ? spin_operator_input() : SPIN_UNAVAILABLE;
        uint32_t now = HAL_GetTick();
        if (!failed) {
            uint16_t value = spin_step(&guard, now, input);
            if (value != SPIN_SILENT) {
                if (!initialized) {
                    initialized = init();
                }
                if (!initialized || !send_frame(value)) {
                    HAL_GPIO_Init(GPIOA, &idle);
                    failed = true; /* No automatic retry after an output fault. */
                }
            }
        }
        while (HAL_GetTick() == now) {
        }
        bsp_watchdog_kick();
    }
}
