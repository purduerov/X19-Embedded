/**
 * @file stm32c5_led_blink.c
 * @brief 1 Hz Debug LED blinky with RTT-over-SWD printf for Node 2 Control Board (STM32C542CCT6, PB9 / D2).
 * @organization Purdue ROV
 */

#include "bsp.h"
#include <stdio.h>

void app_main(void) {
    uint32_t count = 0U;
    while (1) {
        led_toggle();
        printf("[STM32C542] PB9 D2 blink #%lu (t=%lu ms)\r\n", (unsigned long)count, (unsigned long)time_get_ms());
        count++;
        delay_ms(500U);
    }
}
