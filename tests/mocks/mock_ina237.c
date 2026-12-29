/**
 * @file mock_ina237.c
 * @brief INA237 device model for the host mock I2C register file.
 * @organization Purdue ROV
 */

#include "mock_ina237.h"

#include "mock_adc.h"
#include "mock_bsp.h"

/* Register map, matching drivers/src/ina237.c. */
#define INA237_REG_VBUS     0x05u
#define INA237_REG_DIE_TEMP 0x06u
#define INA237_REG_CURRENT  0x07u
#define INA237_REG_POWER    0x08u

#define INA237_BUS_VOLTAGE_LSB_V 0.003125f /* 3.125 mV per count */
#define INA237_DIE_TEMP_LSB_C    0.125f    /* 0.125 C per count */
#define INA237_CURRENT_LSB_A     0.0005f

void mock_ina237_set_reading(uint8_t addr, float bus_voltage_v, float current_a, float shunt_resistor_ohms) {
    uint16_t vbus_counts = (uint16_t)mock_adc_counts(bus_voltage_v / INA237_BUS_VOLTAGE_LSB_V, INT16_MIN, INT16_MAX);
    int16_t current_counts = (int16_t)mock_adc_counts(current_a / INA237_CURRENT_LSB_A, INT16_MIN, INT16_MAX);
    uint32_t power_counts =
        (uint32_t)mock_adc_counts((bus_voltage_v * current_a) / (0.2f * INA237_CURRENT_LSB_A), 0, 0xFFFFFF);

    mock_bsp_i2c_set_word(addr, INA237_REG_VBUS, vbus_counts);
    mock_bsp_i2c_set_word(addr, INA237_REG_CURRENT, (uint16_t)current_counts);
    mock_bsp_i2c_set_word(addr, INA237_REG_POWER, (uint16_t)(power_counts >> 8));
    mock_bsp_i2c_set_word(addr, (uint8_t)(INA237_REG_POWER + 1u), (uint16_t)((power_counts & 0xFFu) << 8));
    (void)shunt_resistor_ohms;
}

void mock_ina237_set_die_temperature(uint8_t addr, float temp_c) {
    int16_t counts = (int16_t)mock_adc_counts(temp_c / INA237_DIE_TEMP_LSB_C, -2048, 2047);

    /* Die temperature is 12-bit, left-justified in the 16-bit register. */
    mock_bsp_i2c_set_word(addr, INA237_REG_DIE_TEMP, (uint16_t)((uint16_t)counts << 4));
}
