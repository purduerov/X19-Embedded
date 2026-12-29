/** @brief MS5837 diagnostic using the same PROM validation and compensation as Node 2.
 * Build offline with python rov.py build sandbox/test_ms5837.c -b g474
 */
#include "bsp.h"
#include "ms5837.h"
#include <stdio.h>

void app_main(void) {
    bsp_init();
    ms5837_dev_t dev;
    for (;;) {
        bsp_watchdog_kick();
        rov_status_t status = ms5837_init(&dev, bsp_i2c_bus());
        if (status == ROV_OK)
            break;
        printf("MS5837 init failed (%d). Check the sensor at 0x76 and its PROM CRC.\r\n", status);
        delay_ms(500U);
    }

    printf("MS5837-%s PROM CRC valid\r\n", dev.is_model_02ba ? "02BA" : "30BA");
    for (unsigned i = 0; i < 7; ++i)
        printf("C[%u] = 0x%04X\r\n", i, (unsigned)dev.cal_coeffs[i]);

    for (;;) {
        bsp_watchdog_kick();
        rov_status_t status = ms5837_read_sync(&dev, 1000.0f);
        if (status == ROV_OK) {
            printf("Temp %.2f C | Pressure %.2f mbar | Depth %.3f m | D1=0x%06lX D2=0x%06lX\r\n",
                   (double)dev.temperature_c, (double)dev.pressure_mbar, (double)dev.depth_meters,
                   (unsigned long)dev.raw_pressure, (unsigned long)dev.raw_temperature);
        } else {
            printf("MS5837 sample failed (%d)\r\n", status);
        }
        led_toggle();
        delay_ms(500U);
    }
}
