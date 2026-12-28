/**
 * @file bsp_actuator.h
 * @brief Board Support Package (BSP) Actuator Interface (DShot, PWM, Solenoids).
 * @organization Purdue ROV
 */

#ifndef X19_BSP_ACTUATOR_H
#define X19_BSP_ACTUATOR_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Initialize the hardware DShot timer/DMA output subsystem.
 * @return true if DShot hardware initialized and armed safely, false otherwise (fails closed).
 */
bool bsp_dshot_init(void);

/** Submit pending frames after applying command and heartbeat interlocks.
 * A false result is an output fault and requires a latched stop. */
bool bsp_dshot_service(void);

/**
 * @brief Output a prepared 16-bit DShot frame to an ESC channel (0 to 7).
 * @param channel ESC index (0 to 7).
 * @param frame_16 Prepared 16-bit DShot frame (with telemetry bit and CRC).
 */
void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16);

/**
 * @brief Output pulse width to an ESC channel (0 to 7).
 * @param channel ESC index (0 to 7).
 * @param pulse_us Pulse width in microseconds (1000 to 2000 us).
 */
void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us);

/**
 * @brief Get the last commanded pulse width on an ESC channel.
 * @param channel ESC index (0 to 7).
 * @return Pulse width in microseconds.
 */
uint16_t bsp_pwm_get_us(uint8_t channel);

/**
 * @brief Set pneumatic solenoid driver states.
 * @param mask 10-bit bitmask of energized solenoids.
 */
void bsp_solenoid_set(uint16_t mask);

/**
 * @brief Get active pneumatic solenoid driver bitmask.
 * @return 10-bit bitmask.
 */
uint16_t bsp_solenoid_get(void);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_ACTUATOR_H */
