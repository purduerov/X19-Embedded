/** @brief Bench scanner. An ACK identifies an address, not the attached part. */
#include "bsp.h"

void app_main(void) {
    bsp_init();
    bsp_i2c_scan();

#ifndef ROV_UNIT_TEST
    while (1) {
        bsp_watchdog_kick();
        led_toggle();
        delay_ms(500U);
    }
#endif
}
