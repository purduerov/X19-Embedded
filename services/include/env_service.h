/**
 * @file env_service.h
 * @brief High-level environmental sensor service (BME280 / ambient telemetry).
 * @author Purdue ROV Embedded Team
 *
 * Provides domain-level environmental telemetry reading for application code.
 * Encapsulates sensor initialization, bus transfers, and compensation math.
 */

#ifndef X19_ENV_SERVICE_H
#define X19_ENV_SERVICE_H

#ifdef __cplusplus
extern "C" {
#endif

#include "rov_types.h"
#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Initialize the environmental sensor service.
 * @return ROV_OK on success, error code otherwise.
 */
rov_status_t env_service_init(void);

/**
 * @brief Read all environmental sensor values in engineering units.
 * @param temp_c Pointer to store temperature in degrees Celsius (may be NULL).
 * @param press_hpa Pointer to store barometric pressure in hPa (may be NULL).
 * @param hum_pct Pointer to store relative humidity in %RH (may be NULL).
 * @return ROV_OK if readings are valid, error code otherwise.
 */
rov_status_t env_read_all(float *temp_c, float *press_hpa, float *hum_pct);

/** Start a new enclosure assessment before the pump is connected. */
void env_enclosure_reset(void);

/** Update the pre-dive state and BME leak flag at 10 Hz. Zero pressure marks a failed read. */
void env_enclosure_update(uint32_t now_ms, rov_env_telemetry_t *sample);

#ifdef __cplusplus
}
#endif

#endif /* X19_ENV_SERVICE_H */
