/**
 * @file bmi270.h
 * @brief Bosch BMI270 6-Axis IMU SPI Driver & Orientation Estimator Interface.
 * @organization Purdue ROV
 */

#ifndef BMI270_H
#define BMI270_H

#include "imu_attitude.h"

#ifdef __cplusplus
extern "C" {
#endif

typedef imu_state_t bmi270_dev_t;

rov_status_t bmi270_init(bmi270_dev_t *dev);
rov_status_t bmi270_read_raw(bmi270_dev_t *dev);
/* Integrate the last sampled rates. This step never reloads the pose. */
static inline rov_status_t bmi270_update_attitude(bmi270_dev_t *dev, float dt_sec) {
    return imu_integrate_gyro(dev, dt_sec);
}

#ifdef __cplusplus
}
#endif

#endif /* BMI270_H */
