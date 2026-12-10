/**
 * @file bsp_time.h
 * @brief Board Support Package (BSP) Timing and Diagnostic LED Interface.
 * @organization Purdue ROV
 */

#ifndef X19_BSP_TIME_H
#define X19_BSP_TIME_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Initialize low-level board hardware, clocks, peripherals, and debug UART.
 */
void bsp_init(void);

/**
 * @brief Get elapsed system time in milliseconds since boot.
 * @return Milliseconds elapsed.
 */
uint32_t time_get_ms(void);

/**
 * @brief Get elapsed system time in microseconds since boot.
 * @return Microseconds elapsed.
 */
uint64_t time_get_us(void);

/**
 * @brief Non-preemptive millisecond delay.
 * @param ms Duration to delay in milliseconds.
 */
void delay_ms(uint32_t ms);

/**
 * @brief Toggle the board heartbeat / diagnostic indicator LED.
 */
void led_toggle(void);

/**
 * @brief Set the board indicator LED state.
 * @param state true = ON, false = OFF.
 */
void led_set(bool state);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_TIME_H */
