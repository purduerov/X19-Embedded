/**
 * @file test_driver_ina237.c
 * @brief Unit tests for TI INA237 High-Precision Power Monitor Driver.
 * @organization Purdue ROV
 */

#include "ina237.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_ina237.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>

#define INA237_TEST_ADDR       0x40u
#define INA237_TEST_SHUNT_OHMS 0.001f

void test_ina237_driver(void) {
    ina237_dev_t dev;
    const rov_i2c_bus_t *bus = bsp_i2c_bus();

    mock_bsp_reset();

    /* Negative test: NULL pointers and a non-positive shunt. */
    assert(ina237_init(NULL, bus, INA237_TEST_ADDR, INA237_TEST_SHUNT_OHMS) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, NULL, INA237_TEST_ADDR, INA237_TEST_SHUNT_OHMS) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, 0.0f) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, -0.01f) == ROV_ERR_INVALID_ARG);
    assert(ina237_read_power(NULL) == ROV_ERR_INVALID_ARG);

    /* An unpopulated address must fail before calibration. */
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, INA237_TEST_SHUNT_OHMS) == ROV_ERROR);
    mock_ina237_set_reading(INA237_TEST_ADDR, 5.2f, 0.0f, INA237_TEST_SHUNT_OHMS);
    /* Valid initialization stores the transport, address, and shunt. */
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, INA237_TEST_SHUNT_OHMS) == ROV_OK);
    assert(dev.i2c_addr == INA237_TEST_ADDR);
    assert(dev.shunt_resistor_ohms > 0.0009f && dev.shunt_resistor_ohms < 0.0011f);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x01u) == 0xFB69U);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x02u) == 0x019AU);

    /*
     * Datasheet round trip at the default ADCRANGE = 0:
     *   VBUS   = 5.2 V  -> 5.2 / 3.125 mV  = 1664 counts
     *   VSHUNT = 3.5 A * 1 mOhm = 3.5 mV -> 3.5 mV / 5 uV = 700 counts
     */
    mock_ina237_set_reading(INA237_TEST_ADDR, 5.2f, 3.5f, INA237_TEST_SHUNT_OHMS);
    mock_ina237_set_die_temperature(INA237_TEST_ADDR, 25.0f);

    assert(ina237_read_power(&dev) == ROV_OK);
    assert(dev.bus_voltage_v > 5.19f && dev.bus_voltage_v < 5.21f);
    assert(dev.shunt_current_a > 3.49f && dev.shunt_current_a < 3.51f);
    assert(dev.power_w > 18.19f && dev.power_w < 18.21f);
    assert(dev.die_temp_c > 24.9f && dev.die_temp_c < 25.1f);

    /* Negative VBUS ADC offset (0xFFFF = -1 LSB) clamps to 0.0 V, not +204.8 V. */
    mock_bsp_i2c_set_word(INA237_TEST_ADDR, 0x05u, 0xFFFFu);
    assert(ina237_read_power(&dev) == ROV_OK);
    assert(dev.bus_voltage_v == 0.0f);

    /* Reject invalid calibration before changing the device or writing ADC_CONFIG. */
    mock_bsp_i2c_set_word(INA237_TEST_ADDR, 0x01u, 0x1234u);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, 0.1f) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, NAN) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, INFINITY) == ROV_ERR_INVALID_ARG);
    assert(ina237_init(&dev, bus, INA237_TEST_ADDR, 1e-8f) == ROV_ERR_INVALID_ARG);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x01u) == 0x1234u);
    assert(dev.shunt_resistor_ohms == INA237_TEST_SHUNT_OHMS);

    /* A transport fault propagates and leaves the previous reading intact. */
    float held_voltage = dev.bus_voltage_v;
    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    assert(ina237_read_power(&dev) == ROV_TIMEOUT);
    assert(dev.bus_voltage_v == held_voltage);
    mock_bsp_i2c_set_fault(ROV_OK);

    /* Die temperature is a signed 12-bit field. Exercise both saturation limits. */
    mock_ina237_set_die_temperature(INA237_TEST_ADDR, 300.0f);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x06u) == 0x7FF0u);
    mock_ina237_set_die_temperature(INA237_TEST_ADDR, -300.0f);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x06u) == 0x8000u);
    mock_ina237_set_reading(INA237_TEST_ADDR, NAN, NAN, INA237_TEST_SHUNT_OHMS);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x05u) == 0u);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x07u) == 0u);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x08u) == 0u);
    assert(mock_bsp_i2c_get_word(INA237_TEST_ADDR, 0x09u) == 0u);

    /* The upper twelve bits encode temperature. All sixteen encode current or voltage. */
    for (uint32_t word = 0; word <= UINT16_MAX; ++word) {
        int32_t current = (int32_t)word - (word >= 32768U ? 65536 : 0);
        int32_t temp = (int32_t)(word / 16U) - (word >= 32768U ? 4096 : 0);
        mock_bsp_i2c_set_word(INA237_TEST_ADDR, 0x05U, (uint16_t)word);
        mock_bsp_i2c_set_word(INA237_TEST_ADDR, 0x06U, (uint16_t)word);
        mock_bsp_i2c_set_word(INA237_TEST_ADDR, 0x07U, (uint16_t)word);
        assert(ina237_read_power(&dev) == ROV_OK);
        float expected_v = word < 32768U ? (float)word / 320.0f : 0.0f;
        assert(fabsf(dev.bus_voltage_v - expected_v) < 0.00001f);
        assert(dev.die_temp_c == (float)temp / 8.0f);
        assert(fabsf(dev.shunt_current_a - (float)current / 2000.0f) < 0.00001f);
    }

    printf("[PASS] test_ina237_driver\n");
}

int main(void) {
    printf("Running INA237 Driver Unit Tests...\n");
    test_ina237_driver();
    printf("All INA237 Driver Tests Passed Successfully!\n");
    return 0;
}
