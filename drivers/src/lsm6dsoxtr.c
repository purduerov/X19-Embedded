/* No SPI acquisition is configured for this sensor on the current
 * targets. Never report a working IMU until the device is identified.
 * The host vehicle supplies synthetic poses in tests/mocks/mock_imu.c. */
#include "lsm6dsoxtr.h"

rov_status_t lsm6dsoxtr_init(lsm6dsoxtr_dev_t *dev) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;
    *dev = (lsm6dsoxtr_dev_t){0};
    return ROV_ERROR;
}

rov_status_t lsm6dsoxtr_read_raw(lsm6dsoxtr_dev_t *dev) {
    return dev ? ROV_ERROR : ROV_ERR_INVALID_ARG;
}
