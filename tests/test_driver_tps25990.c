/**
 * @file test_driver_tps25990.c
 * @brief Unit tests for TI TPS25990 PMBus Driver.
 * @organization Purdue ROV
 */

#include "tps25990.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

typedef struct {
    uint8_t model[9];
    uint16_t words[256];
    uint8_t timeout;
} efuse_t;

static rov_status_t command(void *ctx, uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len) {
    efuse_t *part = ctx;
    assert(addr == 0x41U);
    if (reg == part->timeout)
        return ROV_TIMEOUT;
    if (reg == 0x9AU) {
        assert(len == sizeof(part->model));
        memcpy(data, part->model, len);
    } else {
        assert(len == 2U);
        data[0] = (uint8_t)part->words[reg];
        data[1] = (uint8_t)(part->words[reg] >> 8U);
    }
    return ROV_OK;
}

int main(void) {
    efuse_t part = {.model = {8, 'T', 'P', 'S', '2', '5', '9', '9', '0'},
                    .words = {[0x88] = 650, [0x8B] = 633, [0x89] = 80, [0x8D] = 380, [0x79] = 0x4010}};
    const rov_i2c_bus_t bus = {.ctx = &part, .read_command = command};
    const rov_i2c_bus_t missing_transfers = {0};
    tps25990_dev_t dev;
    assert(tps25990_init(NULL, &bus, 0x41, 1000.0f) == ROV_ERR_INVALID_ARG);
    assert(tps25990_init(&dev, &missing_transfers, 0x41, 1000.0f) == ROV_ERR_INVALID_ARG);
    assert(tps25990_init(&dev, &bus, 0x78, 1000.0f) == ROV_ERR_INVALID_ARG);
    assert(tps25990_init(&dev, &bus, 0x41, 0.0f) == ROV_ERR_INVALID_ARG);
    assert(tps25990_init(&dev, &bus, 0x41, NAN) == ROV_ERR_INVALID_ARG);
    assert(tps25990_read_telemetry(NULL) == ROV_ERR_INVALID_ARG);
    part.timeout = 0x9A;
    assert(tps25990_init(&dev, &bus, 0x41, 1000.0f) == ROV_TIMEOUT);
    part.timeout = 0;
    part.model[8] = '1';
    assert(tps25990_init(&dev, &bus, 0x41, 1000.0f) == ROV_ERROR);
    assert(tps25990_read_telemetry(&dev) == ROV_ERR_INVALID_ARG);
    part.model[8] = '0';
    assert(tps25990_init(&dev, &bus, 0x41, 1000.0f) == ROV_OK);
    assert(tps25990_read_telemetry(&dev) == ROV_OK);
    assert(fabsf(dev.input_voltage_v - 12.3786f) < 0.001f);
    assert(fabsf(dev.output_voltage_v - 12.0548f) < 0.001f);
    assert(fabsf(dev.input_current_a - 8.3875f) < 0.001f);
    assert(fabsf(dev.temperature_c - 42.1429f) < 0.001f);
    assert(dev.status_word == 0x4010U);

    /* A failed final transaction or invalid ADC code preserves the last complete sample. */
    part.words[0x8B] = 10;
    part.timeout = 0x79;
    assert(tps25990_read_telemetry(&dev) == ROV_ERROR && dev.output_voltage_v > 12.0f);
    part.timeout = 0;
    part.words[0x8D] = 0x400;
    assert(tps25990_read_telemetry(&dev) == ROV_ERROR && dev.output_voltage_v > 12.0f);
    part.words[0x8D] = 307;
    assert(tps25990_init(&dev, &bus, 0x41, 2000.0f) == ROV_OK);
    assert(tps25990_read_telemetry(&dev) == ROV_OK);
    assert(fabsf(dev.input_current_a - 4.1938f) < 0.001f);
    assert(dev.temperature_c == -10.0f);
    puts("TPS25990 DIRECT telemetry passed");
    return 0;
}
