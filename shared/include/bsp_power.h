/**
 * @file bsp_power.h
 * @brief Board Support Package (BSP) Power Distribution & Telemetry Interface.
 * @organization Purdue ROV
 */

#ifndef X19_BSP_POWER_H
#define X19_BSP_POWER_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Enable a specific DC-DC converter brick on Node 3 (0 to 3).
 * @param brick_idx Converter brick index (0 to 3).
 */
void bsp_power_brick_enable(uint8_t brick_idx);

/**
 * @brief Disable all 4 DC-DC converter bricks immediately.
 */
void bsp_power_brick_disable_all(void);

/**
 * @brief Get 5.2V logic rail voltage in millivolts (measured via INA237).
 * @return Voltage in millivolts.
 */
uint32_t bsp_get_logic_voltage_mv(void);

/**
 * @brief Query TI LM74700-Q1 ideal diode status.
 * @return true if diode status indicates normal operation (no reverse current / fault), false otherwise.
 */
bool bsp_lm74700_status_ok(void);

/**
 * @brief Read one 16-bit PMBus command word from a converter brick.
 * @param pmbus_addr 7-bit PMBus slave address.
 * @param command PMBus command code.
 * @param raw_word Destination for the 16-bit response.
 * @return true if the transaction succeeded.
 */
bool bsp_pmbus_read_word(uint8_t pmbus_addr, uint8_t command, uint16_t *raw_word);

/**
 * @brief Get PCB temperature in degrees Celsius from onboard sensor (TMP1075).
 * @return Temperature in degrees C.
 */
float bsp_get_pcb_temperature_c(void);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_POWER_H */
