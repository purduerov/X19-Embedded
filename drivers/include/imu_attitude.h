/** Shared IMU state and gyro-only quaternion integration. */
#ifndef ROV_IMU_ATTITUDE_H
#define ROV_IMU_ATTITUDE_H

#include "rov_types.h"
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    float accel_x_g;
    float accel_y_g;
    float accel_z_g;
    float gyro_x_dps;
    float gyro_y_dps;
    float gyro_z_dps;
    float q_w;
    float q_x;
    float q_y;
    float q_z;
    uint8_t status_flags;
} imu_state_t;

bool imu_state_valid(const imu_state_t *dev);
/** Advance the current orientation using the last sampled body rates.
 * No bus access or accelerometer correction is performed. */
rov_status_t imu_integrate_gyro(imu_state_t *dev, float dt_sec);

#ifdef __cplusplus
}
#endif
#endif
