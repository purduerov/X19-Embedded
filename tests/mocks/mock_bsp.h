/**
 * @file mock_bsp.h
 * @brief Mock Board Support Package (BSP) for Host-Native Testing.
 * @organization Purdue ROV
 */

#ifndef MOCK_BSP_H
#define MOCK_BSP_H

#include "bsp.h"
#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Reset mock BSP state (time = 0, LEDs off, PWMs 1500 us neutral, etc.).
 */
void mock_bsp_reset(void);

/**
 * @brief Set the virtual system time in milliseconds.
 */
void mock_bsp_set_time_ms(uint32_t ms);

/**
 * @brief Advance the virtual system time by delta_ms.
 */
void mock_bsp_advance_time_ms(uint32_t delta_ms);

/**
 * @brief Set the virtual system time in microseconds.
 */
void mock_bsp_set_time_us(uint64_t us);

/**
 * @brief Advance the virtual system time by delta_us.
 */
void mock_bsp_advance_time_us(uint64_t delta_us);

/**
 * @brief Query diagnostic LED state.
 */
bool mock_bsp_get_led_state(void);

/**
 * @brief Query how many times the LED was toggled.
 */
uint32_t mock_bsp_get_led_toggle_count(void);

/**
 * @brief Query current commanded pulse width on ESC channel (0 to 7).
 */
uint16_t mock_bsp_get_pwm_us(uint8_t channel);

/**
 * @brief Query last 16-bit DShot frame sent to ESC channel (0 to 7).
 */
uint16_t mock_bsp_get_dshot_frame(uint8_t channel);

/**
 * @brief Configure whether bsp_dshot_init() succeeds or fails closed.
 */
void mock_bsp_set_dshot_init_ok(bool ok);

/**
 * @brief Query active pneumatic solenoid output bitmask.
 */
uint16_t mock_bsp_get_solenoid_mask(void);

/** Union of coils selected since mock_bsp_reset(), including brief pulses. */
uint16_t mock_bsp_get_solenoid_history(void);

/**
 * @brief Inject wet/dry state on floor leak probe (0 or 1).
 */
void mock_bsp_set_leak_probe(uint8_t probe_idx, bool wet);

/**
 * @brief Configure whether delay_ms() auto-advances virtual time.
 * @param enable true to auto-advance virtual clock by ms parameter.
 */
void mock_bsp_set_auto_advance_delay(bool enable);

/**
 * @brief Check if emergency brake was tripped.
 */
bool mock_bsp_is_emergency_brake_tripped(void);

/** Simulate a brake that stays asserted after accepting a reset. */
void mock_bsp_set_brake_stuck(bool stuck);

/**
 * @brief Drop the next count PMBus word reads from a specific slave.
 */
void mock_bsp_pmbus_fail_reads(uint8_t address, uint8_t count);

/** Fire a one-shot event during the next simulated converter transaction. */
void mock_bsp_on_next_pmbus_read(void (*event)(void));

/**
 * @brief Set independent logic rail readings and the simulated PMBus map.
 */
void mock_bsp_set_logic_current_a(float amperes);
void mock_bsp_set_brick_address(uint8_t index, uint8_t addr);
void mock_bsp_set_logic_voltage_mv(uint32_t mv);

/**
 * @brief Set the simulated LM74700 diode status (true = ok).
 */
void mock_bsp_set_lm74700_ok(bool ok);

/**
 * @brief Set the simulated PCB temperature in degrees Celsius.
 */
void mock_bsp_set_pcb_temperature_c(float temp_c);

/**
 * @brief Set one register in the mock I2C register map.
 *
 * @param addr 7-bit I2C device address.
 * @param reg Register address.
 * @param value Value to store.
 */
void mock_bsp_i2c_set_reg(uint8_t addr, uint8_t reg, uint8_t value);

/**
 * @brief Set multiple consecutive registers in the mock I2C register map.
 *
 * @param addr 7-bit I2C device address.
 * @param start_reg First register address.
 * @param data Values to store.
 * @param len Number of registers to write.
 */
void mock_bsp_i2c_set_regs(uint8_t addr, uint8_t start_reg, const uint8_t *data, uint16_t len);

/**
 * @brief Set a 16-bit register and mark the device word-addressed.
 *
 * A byte-addressed device (BME280) stores register R at byte offset R. A
 * word-addressed device (INA226, INA237, TMP1075) stores the 16-bit register R
 * as one word, and a driver reads two big-endian bytes from register R. The mock
 * keeps those words in a separate file so register R cannot alias register R+1,
 * which the byte file would otherwise do because it advances one byte per step.
 *
 * @param addr 7-bit I2C device address.
 * @param reg Register address.
 * @param value 16-bit register value.
 */
void mock_bsp_i2c_set_word(uint8_t addr, uint8_t reg, uint16_t value);

/**
 * @brief Read a 16-bit register from the mock word file.
 *
 * @param addr 7-bit I2C device address.
 * @param reg Register address.
 * @return Stored word, or 0 for an unknown address.
 */
uint16_t mock_bsp_i2c_get_word(uint8_t addr, uint8_t reg);

/**
 * @brief Read one register from the mock I2C register map.
 *
 * @param addr 7-bit I2C device address.
 * @param reg Register address.
 * @return Current register value.
 */
uint8_t mock_bsp_i2c_get_reg(uint8_t addr, uint8_t reg);

/**
 * @brief Force every mock I2C transfer to fail with this status until reset.
 *
 * @param status Error to return; ROV_OK clears the fault.
 */
void mock_bsp_i2c_set_fault(rov_status_t status);

/**
 * @brief Set register-device presence for probes and transfers. Seeding a register attaches the device.
 *
 * @param addr 7-bit I2C address.
 * @param present true if the bus should report the device present.
 */
void mock_bsp_i2c_set_present(uint8_t addr, bool present);

/**
 * @brief Report whether a converter brick's enable line is asserted.
 *
 * The power sequencing state machine drives these lines, so a test that asserts
 * on a sequencing outcome needs to read back what the sequencer actually did
 * rather than infer it.
 *
 * @param brick_idx Brick index 0 to 3.
 * @return true if the brick is enabled.
 */
bool mock_bsp_is_power_brick_enabled(uint8_t brick_idx);

/** All enable requests since reset, including ones undone in the same step. */
uint32_t mock_bsp_power_brick_enable_count(void);

#ifdef __cplusplus
}
#endif

#endif /* MOCK_BSP_H */
