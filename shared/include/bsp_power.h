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

/** Board-specific 7-bit PMBus address, or zero for an unmapped channel. */
uint8_t bsp_power_brick_address(uint8_t brick_idx);

/** Measured 5.2 V logic current in amperes, or NaN if unavailable. */
float bsp_get_logic_current_a(void);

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
 * @brief Read the 5.2 V logic rail in millivolts. Return zero if unavailable.
 * @return Voltage in millivolts.
 */
uint32_t bsp_get_logic_voltage_mv(void);

/**
 * @brief Query TI LM74700-Q1 ideal diode status.
 * @return true if diode status indicates normal operation (no reverse current / fault), false otherwise.
 */
bool bsp_lm74700_status_ok(void);

/**
 * @brief Get PCB temperature in degrees Celsius from onboard sensor (TMP1075).
 * @return Temperature in degrees C.
 */
float bsp_get_pcb_temperature_c(void);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_POWER_H */
