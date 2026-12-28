/* No SPI acquisition is configured for this sensor on the current
 * targets. Never report a working IMU until the device is identified.
 * The host vehicle supplies synthetic poses in tests/mocks/mock_imu.c. */
#include "bmi270.h"

rov_status_t bmi270_init(bmi270_dev_t *dev) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;
    *dev = (bmi270_dev_t){0};
    return ROV_ERROR;
}

rov_status_t bmi270_read_raw(bmi270_dev_t *dev) {
    return dev ? ROV_ERROR : ROV_ERR_INVALID_ARG;
}
