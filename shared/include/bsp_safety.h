/**
 * @file bsp_safety.h
 * @brief Board Support Package (BSP) Safety, Leak, Emergency Brake, and Watchdog Interface.
 * @organization Purdue ROV
 */

#ifndef X19_BSP_SAFETY_H
#define X19_BSP_SAFETY_H

#ifdef __cplusplus
extern "C" {
#endif

#include <stdbool.h>
#include <stdint.h>

/**
 * @brief Read floor leak probe sensor input.
 * @param probe_idx Probe index (0 or 1).
 * @return true if water contact detected (wet), false if dry.
 */
bool bsp_leak_probe_read(uint8_t probe_idx);

/**
 * @brief Hardware Emergency Brake trigger (TIMx_BDTR BKIN cutoff / latch).
 */
void bsp_emergency_brake_trip(void);

/**
 * @brief Check if hardware emergency brake is tripped.
 * @return true if tripped, false if normal.
 */
bool bsp_is_emergency_brake_tripped(void);

/**
 * @brief Attempt to clear the hardware emergency brake latch.
 * @return true if cleared, false if hardware latch cannot be reset or is unsupported.
 */
bool bsp_emergency_brake_reset(void);

/**
 * @brief Enable hardware Independent Watchdog (IWDG) and freeze PWM/IWDG on debug halt.
 * @param timeout_ms Watchdog reset timeout in milliseconds.
 */
void bsp_watchdog_init(uint32_t timeout_ms);

/**
 * @brief Refresh/kick the hardware Independent Watchdog counter.
 */
void bsp_watchdog_kick(void);

#ifdef __cplusplus
}
#endif

#endif /* X19_BSP_SAFETY_H */
