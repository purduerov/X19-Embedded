/* Combined SMBus command reads. A Read Word response is low byte first. */
#ifndef ROV_PMBUS_READ_H
#define ROV_PMBUS_READ_H

#include "rov_i2c.h"

static inline bool pmbus_transport_valid(const rov_i2c_bus_t *bus, uint8_t addr) {
    return bus && bus->read_command && addr >= 0x08U && addr <= 0x77U;
}

static inline bool pmbus_read_word(const rov_i2c_bus_t *bus, uint8_t addr, uint8_t command, uint16_t *word) {
    uint8_t bytes[2];
    if (bus->read_command(bus->ctx, addr, command, bytes, sizeof(bytes)) != ROV_OK) {
        return false;
    }
    *word = (uint16_t)bytes[0] | ((uint16_t)bytes[1] << 8U);
    return true;
}

#endif
