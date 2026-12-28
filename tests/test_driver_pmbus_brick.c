/**
 * @file test_driver_pmbus_brick.c
 * @brief Unit tests for Power Slab PMBus DC-DC Converter Brick Driver.
 * @organization Purdue ROV
 */

#include "bsp_i2c.h"
#include "pmbus_brick.h"

#include "mocks/mock_sensors.h"

#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define FLOAT_TOLERANCE 0.001f

static bool float_near(float actual, float expected) {
    float difference = actual - expected;

    if (difference < 0.0f) {
        difference = -difference;
    }

    return difference <= FLOAT_TOLERANCE;
}

/**
 * @brief Verify basic PMBus brick initialization and mocked telemetry.
 */
static void test_pmbus_brick_driver(void) {
    pmbus_brick_dev_t dev;

    /* Negative test: NULL pointer */
    assert(pmbus_brick_init(NULL, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_0) == ROV_ERR_INVALID_ARG);

    assert(pmbus_brick_read_telemetry(NULL) == ROV_ERR_INVALID_ARG);

    pmbus_brick_dev_t zeroed_dev;
    memset(&zeroed_dev, 0, sizeof(zeroed_dev));
    assert(pmbus_brick_read_telemetry(&zeroed_dev) == ROV_ERR_INVALID_ARG);

    /* Valid initialization leaves unmeasured telemetry zeroed */
    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_1) == ROV_OK);

    assert(dev.pmbus_addr == PMBUS_BRICK_ADDR_12V_1);
    assert(float_near(dev.input_voltage_v, 0.0f));
    assert(float_near(dev.output_voltage_v, 0.0f));

    /*
     * Test mock telemetry injection:
     * 48.0 V in, 12.05 V out @ 8.5 A, 41.5 C
     */
    mock_sensors_reset();

    mock_sensors_set_tps25990(1U, 48.0f, 12.05f, 8.5f, 41.5f, 0x0000U);

    assert(pmbus_brick_read_telemetry(&dev) == ROV_OK);

    assert(float_near(dev.input_voltage_v, 48.0f));
    assert(float_near(dev.output_voltage_v, 12.05f));
    assert(float_near(dev.output_current_a, 8.5f));
    assert(float_near(dev.temperature_c, 41.5f));

    printf("[PASS] test_pmbus_brick_driver\n");
}

/**
 * @brief Verify known positive and negative LINEAR11 values.
 */
static void test_pmbus_linear11_conversion(void) {
    /*
     * LINEAR11:
     *
     * value = mantissa * 2^exponent
     *
     * 48.0  =  768 * 2^-4
     * 12.0  =  768 * 2^-6
     * 0.5   =  512 * 2^-10
     * -2.5  = -640 * 2^-8
     * 45.0  =  720 * 2^-4
     */

    assert(float_near(pmbus_linear11_to_float(0xE300U), 48.0f));

    assert(float_near(pmbus_linear11_to_float(0xD300U), 12.0f));

    assert(float_near(pmbus_linear11_to_float(0xB200U), 0.5f));

    assert(float_near(pmbus_linear11_to_float(0xC580U), -2.5f));

    assert(float_near(pmbus_linear11_to_float(0xE2D0U), 45.0f));

    printf("[PASS] test_pmbus_linear11_conversion\n");
}

/**
 * @brief Verify LINEAR16 exponent masking and signed two's-complement handling.
 */
static void test_pmbus_linear16_conversion(void) {
    assert(float_near(pmbus_linear16_to_float(768U, -12), 0.1875f));

    /* 5-bit signed exponent -1 for an encoded VOUT_MODE of 0x1F/0xFF. */
    assert(float_near(pmbus_linear16_to_float(768U, (int8_t)0xFF), 384.0f));

    /* Encoded exponents 0x10 and 0x0F map to -16 and +15. */
    assert(float_near(pmbus_linear16_to_float(65535U, (int8_t)0x10), 65535.0f / 65536.0f));
    assert(float_near(pmbus_linear16_to_float(1U, (int8_t)0x0F), 32768.0f));

    printf("[PASS] test_pmbus_linear16_conversion\n");
}

/**
 * @brief Verify all five Power Slab PMBus addresses.
 */
static void test_pmbus_address_validation(void) {
    assert(pmbus_brick_address_valid(PMBUS_BRICK_ADDR_12V_0));

    assert(pmbus_brick_address_valid(PMBUS_BRICK_ADDR_12V_1));

    assert(pmbus_brick_address_valid(PMBUS_BRICK_ADDR_12V_2));

    assert(pmbus_brick_address_valid(PMBUS_BRICK_ADDR_12V_3));

    assert(pmbus_brick_address_valid(PMBUS_BRICK_ADDR_5V2));

    assert(!pmbus_brick_address_valid(0x3FU));
    assert(!pmbus_brick_address_valid(0x45U));

    printf("[PASS] test_pmbus_address_validation\n");
}

/**
 * @brief Verify correct converter voltage initialization.
 */
static void test_pmbus_brick_voltage_mapping(void) {
    pmbus_brick_dev_t dev;

    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_0) == ROV_OK);
    assert(float_near(dev.output_voltage_v, 0.0f));

    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_1) == ROV_OK);
    assert(float_near(dev.output_voltage_v, 0.0f));

    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_2) == ROV_OK);
    assert(float_near(dev.output_voltage_v, 0.0f));

    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_12V_3) == ROV_OK);
    assert(float_near(dev.output_voltage_v, 0.0f));

    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), PMBUS_BRICK_ADDR_5V2) == ROV_OK);
    assert(float_near(dev.output_voltage_v, 0.0f));

    /* Invalid address */
    assert(pmbus_brick_init(&dev, bsp_i2c_bus(), 0x45U) == ROV_ERR_INVALID_ARG);

    printf("[PASS] test_pmbus_brick_voltage_mapping\n");
}

/**
 * @brief Verify round-robin polling order across all five bricks.
 */
static void test_pmbus_round_robin(void) {
    uint8_t address = PMBUS_BRICK_ADDR_12V_0;

    address = pmbus_brick_next_address(address);
    assert(address == PMBUS_BRICK_ADDR_12V_1);

    address = pmbus_brick_next_address(address);
    assert(address == PMBUS_BRICK_ADDR_12V_2);

    address = pmbus_brick_next_address(address);
    assert(address == PMBUS_BRICK_ADDR_12V_3);

    address = pmbus_brick_next_address(address);
    assert(address == PMBUS_BRICK_ADDR_5V2);

    address = pmbus_brick_next_address(address);
    assert(address == PMBUS_BRICK_ADDR_12V_0);

    printf("[PASS] test_pmbus_round_robin\n");
}

/**
 * @brief Verify PMBus STATUS_WORD fault-bit decoding.
 */
static void test_pmbus_status_word_faults(void) {
    uint16_t status = 0U;

    /*
     * No faults.
     */
    assert(!pmbus_status_has_overcurrent(status));
    assert(!pmbus_status_has_overvoltage(status));
    assert(!pmbus_status_has_uvlo(status));
    assert(!pmbus_status_has_thermal_fault(status));

    /*
     * Individual faults.
     */
    status = PMBUS_STATUS_IOUT_OC;
    assert(pmbus_status_has_overcurrent(status));

    status = PMBUS_STATUS_VOUT_OV;
    assert(pmbus_status_has_overvoltage(status));

    status = PMBUS_STATUS_VIN_UV;
    assert(pmbus_status_has_uvlo(status));

    status = PMBUS_STATUS_TEMP;
    assert(pmbus_status_has_thermal_fault(status));

    /*
     * Multiple fault bits asserted simultaneously.
     */
    status = PMBUS_STATUS_IOUT_OC | PMBUS_STATUS_VOUT_OV | PMBUS_STATUS_VIN_UV | PMBUS_STATUS_TEMP;

    assert(pmbus_status_has_overcurrent(status));
    assert(pmbus_status_has_overvoltage(status));
    assert(pmbus_status_has_uvlo(status));
    assert(pmbus_status_has_thermal_fault(status));

    printf("[PASS] test_pmbus_status_word_faults\n");
}

typedef struct {
    uint8_t mode;
    uint8_t fail_command;
    uint16_t vout;
    unsigned reads;
} brick_fixture_t;

static rov_status_t read_response(void *ctx, uint8_t addr, uint8_t command, uint8_t *data, uint16_t len) {
    brick_fixture_t *brick = ctx;
    assert(addr == 0x43U);
    brick->reads++;
    assert(len == (command == 0x20U ? 1U : 2U));
    if (command == brick->fail_command)
        return ROV_TIMEOUT;

    switch (command) {
    case 0x20U:
        *data = brick->mode;
        break;
    case 0x88U:
        data[0] = 0x00;
        data[1] = 0xE3;
        break;
    case 0x8BU:
        data[0] = (uint8_t)brick->vout;
        data[1] = (uint8_t)(brick->vout >> 8U);
        break;
    case 0x8CU:
        data[0] = 0x80;
        data[1] = 0xC5;
        break;
    case 0x8DU:
        data[0] = 0xD0;
        data[1] = 0xE2;
        break;
    case 0x79U:
        data[0] = 0x10;
        data[1] = 0x40;
        break;
    default:
        return ROV_ERROR;
    }
    return ROV_OK;
}

static void test_wire_transactions(void) {
    brick_fixture_t fixture = {.mode = 0x14U, .vout = 0xC000U};
    const rov_i2c_bus_t bus = {.ctx = &fixture, .read_command = read_response};
    const rov_i2c_bus_t no_combined_reads = {0};
    pmbus_brick_dev_t dev;
    assert(pmbus_brick_init(&dev, NULL, 0x43U) == ROV_ERR_INVALID_ARG);
    assert(pmbus_brick_init(&dev, &no_combined_reads, 0x43U) == ROV_ERR_INVALID_ARG);
    assert(pmbus_brick_init(&dev, &bus, 0x43U) == ROV_OK);
    assert(pmbus_brick_read_telemetry(&dev) == ROV_OK);
    assert(fixture.reads == 6U);
    assert(dev.input_voltage_v == 48.0f && dev.output_voltage_v == 12.0f);
    assert(dev.output_current_a == -2.5f && dev.temperature_c == 45.0f && dev.status_word == 0x4010U);

    fixture.mode = 0x1FU;
    fixture.vout = 21;
    assert(pmbus_brick_read_telemetry(&dev) == ROV_OK && dev.output_voltage_v == 10.5f);

    /* Do not overwrite a good sample when the final status word times out. */
    fixture.vout = 99;
    fixture.fail_command = 0x79U;
    assert(pmbus_brick_read_telemetry(&dev) == ROV_ERROR && dev.output_voltage_v == 10.5f);
    fixture.mode = 0x20U;
    fixture.reads = 0U;
    fixture.fail_command = 0U;
    assert(pmbus_brick_read_telemetry(&dev) == ROV_ERROR && fixture.reads == 1U);
    assert(dev.output_voltage_v == 10.5f);
}

int main(void) {
    printf("Running PMBus Brick Driver Unit Tests...\n");

    test_wire_transactions();
    test_pmbus_brick_driver();
    test_pmbus_linear11_conversion();
    test_pmbus_linear16_conversion();
    test_pmbus_address_validation();
    test_pmbus_brick_voltage_mapping();
    test_pmbus_round_robin();
    test_pmbus_status_word_faults();

    printf("All PMBus Brick Driver Tests Passed Successfully!\n");

    return 0;
}
