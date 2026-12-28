/* Adapt the board's raw byte operations to the driver bus contract. */
#include "bsp_i2c.h"

static rov_status_t bsp_bus_write(void *ctx, uint8_t addr, const uint8_t *data, uint16_t len) {
    (void)ctx;
    return bsp_i2c_write(addr, data, len) ? ROV_OK : ROV_ERROR;
}

static rov_status_t bsp_bus_read(void *ctx, uint8_t addr, uint8_t *data, uint16_t len) {
    (void)ctx;
    return bsp_i2c_read(addr, data, len) ? ROV_OK : ROV_ERROR;
}

static bool bsp_bus_probe(void *ctx, uint8_t addr) {
    (void)ctx;
    return bsp_i2c_probe(addr);
}

static rov_status_t bsp_bus_command(void *ctx, uint8_t addr, uint8_t command, uint8_t *data, uint16_t len) {
    (void)ctx;
    return bsp_i2c_mem_read(addr, command, data, len);
}

const rov_i2c_bus_t *bsp_i2c_bus(void) {
    static const rov_i2c_bus_t bus = {NULL, bsp_bus_write, bsp_bus_read, bsp_bus_probe, bsp_bus_command};

    return &bus;
}
