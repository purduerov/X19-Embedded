/**
 * @file bsp_i2c.h
 * @brief Board Support Package (BSP) I2C Transport Interface.
 * @organization Purdue ROV
 */

#ifndef X19_BSP_I2C_H
#define X19_BSP_I2C_H

#ifdef __cplusplus
extern "C" {
#endif

#include "rov_i2c.h"
#include "rov_types.h"
#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Write bytes to a 7-bit I2C device address.
 * @param addr 7-bit I2C address.
 * @param data Data buffer to transmit.
 * @param len Number of bytes to transmit.
 * @return true on success, false on failure.
 */
bool bsp_i2c_write(uint8_t addr, const uint8_t *data, uint16_t len);

/**
 * @brief Read bytes from a 7-bit I2C device address.
 * @param addr 7-bit I2C address.
 * @param data Destination buffer.
 * @param len Number of bytes to read.
 * @return true on success, false on failure.
 */
bool bsp_i2c_read(uint8_t addr, uint8_t *data, uint16_t len);

/**
 * @brief Probe whether an I2C device with the specified 7-bit address responds with ACK.
 * @param addr 7-bit I2C address (0x08 to 0x77).
 * @return true if device acknowledges, false otherwise.
 */
bool bsp_i2c_probe(uint8_t addr);

/**
 * @brief Initialize low-level I2C hardware bus and pull-up GPIOs.
 */
void bsp_i2c_init(void);

/**
 * @brief Scan the I2C bus (0x08 to 0x77) and log detected devices over UART.
 * @return Number of detected devices.
 */
uint8_t bsp_i2c_scan(void);

/**
 * @brief Send a one-byte command and read the reply with a repeated START.
 * @param addr 7-bit I2C device address.
 * @param reg Starting register address.
 * @param data Destination buffer.
 * @param len Number of bytes to read.
 * @return ROV_OK on success or an error status.
 */
rov_status_t bsp_i2c_mem_read(uint8_t addr, uint8_t reg, uint8_t *data, uint16_t len);

/**
 * @brief Write registers to an I2C peripheral.
 * @param addr 7-bit I2C device address.
 * @param reg Starting register address.
 * @param data Source buffer.
 * @param len Number of bytes to write.
 * @return ROV_OK on success or an error status.
 */
rov_status_t bsp_i2c_mem_write(uint8_t addr, uint8_t reg, const uint8_t *data, uint16_t len);

/**
 * @brief Get the board's I2C transport as an injectable bus.
 * @return Pointer to a statically allocated bus describing this board's I2C.
 */
const rov_i2c_bus_t *bsp_i2c_bus(void);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_I2C_H */
