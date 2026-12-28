/** @file rov_i2c_scan.c
 * @brief One diagnostic pass over the standard 7-bit I2C device addresses.
 */
#include "bsp.h"
#include <stdio.h>

uint8_t bsp_i2c_scan(void) {
    uint8_t count = 0;
    printf("\r\nI2C bus scan\r\n     0  1  2  3  4  5  6  7  8  9  A  B  C  D  E  F\r\n");
    for (unsigned row = 0; row < 128; row += 16) {
        printf("%02X: ", row);
        for (unsigned addr = row; addr < row + 16; ++addr) {
            if (addr < 0x08 || addr > 0x77) {
                printf("   ");
            } else if (bsp_i2c_probe((uint8_t)addr)) {
                printf("%02X ", addr);
                ++count;
            } else {
                printf("-- ");
            }
        }
        bsp_watchdog_kick();
        printf("\r\n");
    }
    printf("Scan complete: found %u device(s).\r\n", (unsigned)count);
    return count;
}
