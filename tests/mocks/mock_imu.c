/* The SIL plant supplies an absolute attitude and angular velocity.
 * This adapter emulates the sensor boundary only. The real estimator
 * is built separately and integration never re-samples the plant. */
#include "mock_sensors.h"

static rov_status_t init_pose(imu_state_t *dev) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;
    *dev = (imu_state_t){.q_w = 1.0f};
    return ROV_OK;
}

static rov_status_t sample_pose(imu_state_t *dev) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;

    imu_data_t data;
    if (!mock_sensors_get_imu(&data))
        return ROV_ERROR;
    imu_state_t sample = {.q_w = data.q_w,
                          .q_x = data.q_x,
                          .q_y = data.q_y,
                          .q_z = data.q_z,
                          .gyro_x_dps = data.gyro_x_dps,
                          .gyro_y_dps = data.gyro_y_dps,
                          .gyro_z_dps = data.gyro_z_dps,
                          .status_flags = data.status};
    if (!imu_state_valid(&sample))
        return ROV_ERROR;
    *dev = sample;
    return ROV_OK;
}

rov_status_t bmi270_init(bmi270_dev_t *dev) {
    return init_pose(dev);
}

rov_status_t bmi270_read_raw(bmi270_dev_t *dev) {
    return sample_pose(dev);
}

rov_status_t lsm6dsoxtr_init(lsm6dsoxtr_dev_t *dev) {
    return init_pose(dev);
}

rov_status_t lsm6dsoxtr_read_raw(lsm6dsoxtr_dev_t *dev) {
    return sample_pose(dev);
}
