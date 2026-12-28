/**
 * @file pmbus_brick.c
 * @brief Isolated DC-DC Converter Brick PMBus Driver Implementation.
 * @organization Purdue ROV
 */

#include "pmbus_brick.h"
#include "pmbus_read.h"
#include <math.h>
#include <stdbool.h>
#include <string.h>

float pmbus_linear11_to_float(uint16_t raw_value) {
    int16_t exponent = (int16_t)((int8_t)((raw_value >> 11) & 0x1F));
    if (exponent > 15) {
        exponent -= 32;
    }
    int16_t mantissa = (int16_t)(raw_value & 0x07FF);
    if (mantissa > 1023) {
        mantissa -= 2048;
    }
    float result = (float)mantissa;
    return ldexpf(result, exponent);
}

rov_status_t pmbus_brick_init(pmbus_brick_dev_t *dev, const rov_i2c_bus_t *bus, uint8_t pmbus_addr) {
    if (!dev || !pmbus_transport_valid(bus, pmbus_addr)) {
        return ROV_ERR_INVALID_ARG;
    }
    memset(dev, 0, sizeof(*dev));
    dev->bus = bus;
    dev->pmbus_addr = pmbus_addr;
    return ROV_OK;
}

rov_status_t pmbus_brick_read_telemetry(pmbus_brick_dev_t *dev) {
    if (!dev || !pmbus_transport_valid(dev->bus, dev->pmbus_addr)) {
        return ROV_ERR_INVALID_ARG;
    }

    /* VOUT_MODE is a Read Byte command. Only LINEAR16 is supported. */
    uint8_t raw_vout_mode;
    if (dev->bus->read_command(dev->bus->ctx, dev->pmbus_addr, PMBUS_CMD_VOUT_MODE, &raw_vout_mode, 1U) != ROV_OK ||
        (raw_vout_mode & 0xE0U) != 0U) {
        return ROV_ERROR;
    }

    const rov_i2c_bus_t *bus = dev->bus;
    uint8_t addr = dev->pmbus_addr;
    uint16_t raw_vin, raw_vout, raw_iout, raw_temp, raw_status;
    if (!pmbus_read_word(bus, addr, PMBUS_CMD_READ_VIN, &raw_vin) ||
        !pmbus_read_word(bus, addr, PMBUS_CMD_READ_VOUT, &raw_vout) ||
        !pmbus_read_word(bus, addr, PMBUS_CMD_READ_IOUT, &raw_iout) ||
        !pmbus_read_word(bus, addr, PMBUS_CMD_READ_TEMPERATURE1, &raw_temp) ||
        !pmbus_read_word(bus, addr, PMBUS_CMD_STATUS_WORD, &raw_status)) {
        return ROV_ERROR;
    }

    /*
     * Convert PMBus telemetry.
     */
    int8_t vout_exp = (int8_t)(raw_vout_mode & 0x1FU);
    dev->input_voltage_v = pmbus_linear11_to_float(raw_vin);

    dev->output_voltage_v = pmbus_linear16_to_float(raw_vout, vout_exp);

    dev->output_current_a = pmbus_linear11_to_float(raw_iout);

    dev->temperature_c = pmbus_linear11_to_float(raw_temp);

    dev->status_word = raw_status;

    return ROV_OK;
}

bool pmbus_status_has_overcurrent(uint16_t status_word) {
    return (status_word & PMBUS_STATUS_IOUT_OC) != 0U;
}

bool pmbus_status_has_overvoltage(uint16_t status_word) {
    return (status_word & PMBUS_STATUS_VOUT_OV) != 0U;
}

bool pmbus_status_has_uvlo(uint16_t status_word) {
    return (status_word & PMBUS_STATUS_VIN_UV) != 0U;
}

bool pmbus_status_has_thermal_fault(uint16_t status_word) {
    return (status_word & PMBUS_STATUS_TEMP) != 0U;
}

float pmbus_linear16_to_float(uint16_t raw_value, int8_t exponent) {
    uint8_t encoded_exp = (uint8_t)exponent & 0x1FU;
    int16_t exp = (encoded_exp & 0x10U) != 0U ? (int16_t)encoded_exp - 32 : (int16_t)encoded_exp;

    return ldexpf((float)raw_value, (int)exp);
}
