/**
 * @file tps25990.h
 * @brief TI TPS25990 eFuse telemetry over PMBus.
 * @organization Purdue ROV
 */

#ifndef TPS25990_H
#define TPS25990_H

#include "rov_i2c.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct {
    const rov_i2c_bus_t *bus;
    uint8_t pmbus_addr;
    float imon_ohms;
    float input_voltage_v;
    float output_voltage_v;
    float input_current_a;
    float temperature_c;
    uint16_t status_word;
} tps25990_dev_t;

/** Verify MFR_MODEL. Supply the fitted IMON resistor in ohms. */
rov_status_t tps25990_init(tps25990_dev_t *dev, const rov_i2c_bus_t *bus, uint8_t pmbus_addr, float imon_ohms);
rov_status_t tps25990_read_telemetry(tps25990_dev_t *dev);

#ifdef __cplusplus
}
#endif

#endif /* TPS25990_H */
