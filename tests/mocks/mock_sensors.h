/**
 * @file mock_sensors.h
 * @brief Synthetic Sensor Injection for Software-in-the-Loop Host Testing.
 * @organization Purdue ROV
 */

#ifndef MOCK_SENSORS_H
#define MOCK_SENSORS_H

#include "bme280.h"
#include "bmi270.h"
#include "lsm6dsoxtr.h"
#include "ms5837.h"
#include "pmbus_brick.h"
#include "tps25990.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Reset all simulated sensor registers to nominal atmospheric values.
 */
void mock_sensors_reset(void);

/**
 * @brief Inject MS5837-30BA hydrostatic pressure and temperature.
 */
void mock_sensors_set_ms5837(float pressure_mbar, float temp_c);
void mock_sensors_set_ms5837_valid(bool valid);
bool mock_sensors_get_ms5837(float *pressure_mbar, float *temp_c);
bool mock_ms5837_command(uint8_t command, uint32_t now_ms);
bool mock_ms5837_read(uint8_t *data, uint16_t len, uint32_t now_ms);

/**
 * @brief Inject LSM6DSOXTR / BMI270 6-axis IMU quaternion, gyro rates, and status.
 */
void mock_sensors_set_imu(const imu_data_t *data);
bool mock_sensors_get_imu(imu_data_t *data);

/**
 * @brief Inject converter telemetry by PMBus address offset (0..3 for 12 V, 4 for 5.2 V).
 */
void mock_sensors_set_tps25990(uint8_t brick_idx, float v_in, float v_out, float i_out, float temp_c, uint16_t status);
bool mock_sensors_get_tps25990(uint8_t brick_idx, float *v_in, float *v_out, float *i_out, float *temp_c,
                               uint16_t *status);

#ifdef __cplusplus
}
#endif

#endif /* MOCK_SENSORS_H */
