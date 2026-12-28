/**
 * @file tps25990.c
 * @brief TI TPS25990 PMBus Driver Implementation.
 * @organization Purdue ROV
 */

#include "tps25990.h"
#include "pmbus_read.h"
#include <math.h>
#include <string.h>

enum {
    STATUS_WORD = 0x79U,
    READ_VIN = 0x88U,
    READ_IIN = 0x89U,
    READ_VOUT = 0x8BU,
    READ_TEMPERATURE_1 = 0x8DU,
    MFR_MODEL = 0x9AU,
    MAX_ADC_CODE = 0x03FFU
};

rov_status_t tps25990_init(tps25990_dev_t *dev, const rov_i2c_bus_t *bus, uint8_t pmbus_addr, float imon_ohms) {
    if (!dev)
        return ROV_ERR_INVALID_ARG;

    memset(dev, 0, sizeof(*dev));
    if (!pmbus_transport_valid(bus, pmbus_addr) || !isfinite(imon_ohms) || imon_ohms <= 0.0f)
        return ROV_ERR_INVALID_ARG;

    /* Block Read starts with a length byte. Do not treat a converter or
     * another monitor at the same address as a TPS25990. */
    uint8_t model[9];
    rov_status_t status = bus->read_command(bus->ctx, pmbus_addr, MFR_MODEL, model, sizeof(model));
    if (status != ROV_OK)
        return status;
    if (model[0] != 8U || memcmp(&model[1], "TPS25990", 8U) != 0)
        return ROV_ERROR;

    dev->bus = bus;
    dev->pmbus_addr = pmbus_addr;
    dev->imon_ohms = imon_ohms;
    return ROV_OK;
}

rov_status_t tps25990_read_telemetry(tps25990_dev_t *dev) {
    if (!dev || !pmbus_transport_valid(dev->bus, dev->pmbus_addr) || !isfinite(dev->imon_ohms) ||
        dev->imon_ohms <= 0.0f)
        return ROV_ERR_INVALID_ARG;

    const rov_i2c_bus_t *bus = dev->bus;
    uint8_t addr = dev->pmbus_addr;
    uint16_t vin, vout, iin, temp, status;
    if (!pmbus_read_word(bus, addr, READ_VIN, &vin) || !pmbus_read_word(bus, addr, READ_VOUT, &vout) ||
        !pmbus_read_word(bus, addr, READ_IIN, &iin) || !pmbus_read_word(bus, addr, READ_TEMPERATURE_1, &temp) ||
        !pmbus_read_word(bus, addr, STATUS_WORD, &status))
        return ROV_ERROR;
    if (vin > MAX_ADC_CODE || vout > MAX_ADC_CODE || iin > MAX_ADC_CODE || temp > MAX_ADC_CODE)
        return ROV_ERROR;

    /* TI SLVSGG4C, Table 8-69. DIRECT uses X = (Y * 10^(-R) - b) / m.
     * The device measures input current with a board-specific IMON resistor. */
    float current_a = ((float)iin * 1000.0f / 9.538f) / dev->imon_ohms;
    if (!isfinite(current_a))
        return ROV_ERROR;
    dev->input_voltage_v = (float)vin * 100.0f / 5251.0f;
    dev->output_voltage_v = (float)vout * 100.0f / 5251.0f;
    dev->input_current_a = current_a;
    dev->temperature_c = ((float)temp * 100.0f - 32100.0f) / 140.0f;
    dev->status_word = status;
    return ROV_OK;
}
