/**
 * @file sandbox.c
 * @brief Passive default for the development and host sandbox targets.
 *
 * Cube configures PA8 as TIM1_CH1. Release it without starting PWM or DMA.
 * The separate spin examples require a verified operator input.
 */
#if defined(STM32G474xx)
#include "main.h"

void app_main(void) {
    GPIO_InitTypeDef idle = {.Pin = GPIO_PIN_8, .Mode = GPIO_MODE_INPUT, .Pull = GPIO_NOPULL};
    HAL_GPIO_Init(GPIOA, &idle);
}
#elif defined(ROV_UNIT_TEST)
#include <stdio.h>

void app_main(void) {
    puts("[Host SIL] Passive sandbox. No motor commands.");
}
#else
void app_main(void) {}
#endif
