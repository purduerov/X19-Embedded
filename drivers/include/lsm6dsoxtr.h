/**
 * @file lsm6dsoxtr.h
 * @brief ST LSM6DSOXTR 6-Axis IMU SPI Driver & Gyro Integration Interface.
 * @organization Purdue ROV
 */

#ifndef LSM6DSOXTR_H
#define LSM6DSOXTR_H

#include "imu_attitude.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef imu_state_t lsm6dsoxtr_dev_t;

rov_status_t lsm6dsoxtr_init(lsm6dsoxtr_dev_t *dev);
rov_status_t lsm6dsoxtr_read_raw(lsm6dsoxtr_dev_t *dev);
/* Legacy API. This is gyro integration only. Read new measurements separately. */
static inline rov_status_t lsm6dsoxtr_update_madgwick(lsm6dsoxtr_dev_t *dev, float dt_sec) {
    return imu_integrate_gyro(dev, dt_sec);
}

#ifdef __cplusplus
}
#endif

#endif /* LSM6DSOXTR_H */
