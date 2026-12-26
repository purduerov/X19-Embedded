/**
 * @file platform_dshot.h
 * @brief Internal platform hooks for STM32C542 8-channel DShot300 DMA burst output.
 */

#ifndef STM32C5_MX2_PLATFORM_DSHOT_H
#define STM32C5_MX2_PLATFORM_DSHOT_H

#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * @brief Service the 1 kHz DShot300 DMA burst stream on TIM1 and TIM2.
 * Called from platform_bsp.c (bsp_watchdog_kick) inside the main loop.
 */
void platform_dshot_service_1khz(void);

/**
 * @brief Immediately halt DShot DMA bursts and clamp TIM1/TIM2 outputs to LOW.
 */
void platform_dshot_emergency_stop(void);

/**
 * @brief Clear software DShot emergency stop latch and re-enable TIM1 MOE with zeroed frames.
 */
bool platform_dshot_reset(void);

#ifdef __cplusplus
}
#endif

#endif /* STM32C5_MX2_PLATFORM_DSHOT_H */
