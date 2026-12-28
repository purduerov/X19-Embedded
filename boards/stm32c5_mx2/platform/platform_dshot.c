/**
 * @file platform_dshot.c
 * @brief STM32C542 HAL2 8-channel DShot300 driver using TIM1 + TIM2 LPDMA1 burst mode.
 * @organization Purdue ROV
 *
 * Node 2 PCB pinout (docs/node2_control_board_pinout.md):
 *   ch 0 (PWM1, PA11) -> TIM1_CH4 (CCR4, burst slot 3)
 *   ch 1 (PWM2, PA10) -> TIM1_CH3 (CCR3, burst slot 2)
 *   ch 2 (PWM3, PA9)  -> TIM1_CH2 (CCR2, burst slot 1)
 *   ch 3 (PWM4, PA8)  -> TIM1_CH1 (CCR1, burst slot 0)
 *   ch 4 (PWM5, PA0)  -> TIM2_CH1 (CCR1, burst slot 0)
 *   ch 5 (PWM6, PA1)  -> TIM2_CH2 (CCR2, burst slot 1)
 *   ch 6 (PWM7, PA2)  -> TIM2_CH3 (CCR3, burst slot 2)
 *   ch 7 (PWM8, PA3)  -> TIM2_CH4 (CCR4, burst slot 3)
 */

#include "platform_dshot.h"
#include "bsp_actuator.h"
#include "bsp_safety.h"
#include "mx_tim1.h"
#include "mx_tim2.h"
#include "rov_parameters.h"
#include <stdbool.h>
#include <stdint.h>

/* DShot300 @ 144 MHz (ARR = 479 -> 480 ticks = 3.333 us bit period):
 *   Bit 0 = 37.5% = 180 ticks (1.250 us)
 *   Bit 1 = 75.0% = 360 ticks (2.500 us)
 */
#define DSHOT300_BIT0_TICKS 180U
#define DSHOT300_BIT1_TICKS 360U
#define DSHOT_BITS          16U
#define DSHOT_BURST_ROWS    18U /* 16 data bits + 2 trailing 0 reset rows */
#define DSHOT_BURST_WIDTH   4U

static hal_tim_handle_t *g_htim1 = NULL;
static hal_tim_handle_t *g_htim2 = NULL;
static bool g_dshot_initialized = false;
static volatile bool g_dma_error;
static uint32_t g_last_frame_ms = 0U;

static uint16_t g_latest_frames[ROV_NUM_THRUSTERS];
static uint32_t g_tim1_burst_buf[DSHOT_BURST_ROWS * DSHOT_BURST_WIDTH];
static uint32_t g_tim2_burst_buf[DSHOT_BURST_ROWS * DSHOT_BURST_WIDTH];

static void pack_burst_buffers(void) {
    /* Map ch 0..3 -> TIM1 slots [3, 2, 1, 0], ch 4..7 -> TIM2 slots [0, 1, 2, 3] */
    const uint16_t tim1_frames[4] = {
        g_latest_frames[3], /* CCR1: PA8  (PWM4) */
        g_latest_frames[2], /* CCR2: PA9  (PWM3) */
        g_latest_frames[1], /* CCR3: PA10 (PWM2) */
        g_latest_frames[0], /* CCR4: PA11 (PWM1) */
    };
    const uint16_t tim2_frames[4] = {
        g_latest_frames[4], /* CCR1: PA0 (PWM5) */
        g_latest_frames[5], /* CCR2: PA1 (PWM6) */
        g_latest_frames[6], /* CCR3: PA2 (PWM7) */
        g_latest_frames[7], /* CCR4: PA3 (PWM8) */
    };

    for (uint32_t bit = 0U; bit < DSHOT_BITS; bit++) {
        uint16_t mask = (uint16_t)(1U << (15U - bit));
        uint32_t row = bit * DSHOT_BURST_WIDTH;
        for (uint32_t slot = 0U; slot < DSHOT_BURST_WIDTH; slot++) {
            g_tim1_burst_buf[row + slot] = (tim1_frames[slot] & mask) ? DSHOT300_BIT1_TICKS : DSHOT300_BIT0_TICKS;
            g_tim2_burst_buf[row + slot] = (tim2_frames[slot] & mask) ? DSHOT300_BIT1_TICKS : DSHOT300_BIT0_TICKS;
        }
    }

    for (uint32_t row_idx = DSHOT_BITS; row_idx < DSHOT_BURST_ROWS; row_idx++) {
        uint32_t row = row_idx * DSHOT_BURST_WIDTH;
        for (uint32_t slot = 0U; slot < DSHOT_BURST_WIDTH; slot++) {
            g_tim1_burst_buf[row + slot] = 0U;
            g_tim2_burst_buf[row + slot] = 0U;
        }
    }
}

static bool start_all_oc_channels(hal_tim_handle_t *htim) {
    const hal_tim_channel_t channels[4] = {
        HAL_TIM_CHANNEL_1,
        HAL_TIM_CHANNEL_2,
        HAL_TIM_CHANNEL_3,
        HAL_TIM_CHANNEL_4,
    };
    for (uint32_t i = 0U; i < 4U; i++) {
        if (HAL_TIM_OC_StartChannel(htim, channels[i]) != HAL_OK) {
            return false;
        }
    }
    return true;
}

static void zero_all_compare_units(hal_tim_handle_t *htim) {
    const hal_tim_oc_compare_unit_t units[4] = {
        HAL_TIM_OC_COMPARE_UNIT_1,
        HAL_TIM_OC_COMPARE_UNIT_2,
        HAL_TIM_OC_COMPARE_UNIT_3,
        HAL_TIM_OC_COMPARE_UNIT_4,
    };
    for (uint32_t i = 0U; i < 4U; i++) {
        (void)HAL_TIM_OC_SetCompareUnitPulse(htim, units[i], 0U);
    }
}

static bool dma_burst_idle(const hal_tim_handle_t *htim) {
    if (htim == NULL || htim->hdma[HAL_TIM_DMA_ID_UPD] == NULL) {
        return false;
    }
    return htim->hdma[HAL_TIM_DMA_ID_UPD]->global_state == HAL_DMA_STATE_IDLE;
}

bool bsp_dshot_init(void) {
    g_dshot_initialized = false;
    g_dma_error = false;
    g_htim1 = mx_tim1_gethandle();
    g_htim2 = mx_tim2_gethandle();
    if (bsp_is_emergency_brake_tripped() || g_htim1 == NULL || g_htim2 == NULL) {
        return false;
    }
    if (g_htim1->hdma[HAL_TIM_DMA_ID_UPD] == NULL || g_htim2->hdma[HAL_TIM_DMA_ID_UPD] == NULL) {
        return false;
    }

    for (uint32_t i = 0U; i < ROV_NUM_THRUSTERS; i++) {
        g_latest_frames[i] = 0U;
    }
    pack_burst_buffers();

    zero_all_compare_units(g_htim1);
    zero_all_compare_units(g_htim2);

    if (!start_all_oc_channels(g_htim1) || !start_all_oc_channels(g_htim2)) {
        return false;
    }

    if (HAL_TIM_BREAK_EnableMainOutput(g_htim1) != HAL_OK) {
        return false;
    }

    if (HAL_TIM_Start(g_htim1) != HAL_OK || HAL_TIM_Start(g_htim2) != HAL_OK) {
        return false;
    }

    g_last_frame_ms = HAL_GetTick();
    g_dshot_initialized = true;
    return true;
}

void bsp_dshot_set_frame(uint8_t channel, uint16_t frame_16) {
    if (channel >= ROV_NUM_THRUSTERS) {
        return;
    }
    if (bsp_is_emergency_brake_tripped()) {
        g_latest_frames[channel] = 0U;
        return;
    }
    g_latest_frames[channel] = frame_16;
}

/* HAL2 calls this from the DMA IRQ. Leave HAL shutdown to the main loop. */
void HAL_TIM_ErrorCallback(hal_tim_handle_t *htim) {
    if (htim == g_htim1 || htim == g_htim2) {
        g_dma_error = true;
    }
}

static bool submit_frames(void) {
    if (!g_dshot_initialized || g_dma_error || bsp_is_emergency_brake_tripped()) {
        return false;
    }
    uint32_t now_ms = HAL_GetTick();
    uint32_t elapsed = now_ms - g_last_frame_ms;
    if (elapsed == 0U) {
        return true;
    }

    /* An 18-bit burst lasts 60 us. It can straddle one millisecond tick. */
    if (!dma_burst_idle(g_htim1) || !dma_burst_idle(g_htim2)) {
        return elapsed == 1U;
    }

    g_last_frame_ms = now_ms;
    pack_burst_buffers();
    return HAL_TIM_StartDMABurst(g_htim1, HAL_TIM_DMABURST_WRITE, (const uint8_t *)g_tim1_burst_buf,
                                 sizeof(g_tim1_burst_buf)) == HAL_OK &&
           !g_dma_error &&
           HAL_TIM_StartDMABurst(g_htim2, HAL_TIM_DMABURST_WRITE, (const uint8_t *)g_tim2_burst_buf,
                                 sizeof(g_tim2_burst_buf)) == HAL_OK &&
           !g_dma_error;
}

bool bsp_dshot_service(void) {
    if (submit_frames()) {
        return true;
    }
    bsp_emergency_brake_trip();
    return false;
}

void platform_dshot_emergency_stop(void) {
    for (uint32_t i = 0U; i < ROV_NUM_THRUSTERS; i++) {
        g_latest_frames[i] = 0U;
    }

    if (g_htim1 != NULL) {
        if (g_htim1->hdma[HAL_TIM_DMA_ID_UPD] != NULL) {
            (void)HAL_TIM_StopDMABurst(g_htim1);
        }
        (void)HAL_TIM_BREAK_DisableMainOutput(g_htim1);
        zero_all_compare_units(g_htim1);
    }
    if (g_htim2 != NULL) {
        if (g_htim2->hdma[HAL_TIM_DMA_ID_UPD] != NULL) {
            (void)HAL_TIM_StopDMABurst(g_htim2);
        }
        zero_all_compare_units(g_htim2);
    }
}

bool platform_dshot_reset(void) {
    for (uint32_t i = 0U; i < ROV_NUM_THRUSTERS; i++) {
        g_latest_frames[i] = 0U;
    }

    if (!g_dshot_initialized || !dma_burst_idle(g_htim1) || !dma_burst_idle(g_htim2)) {
        return false;
    }
    g_dma_error = false;

    zero_all_compare_units(g_htim1);
    zero_all_compare_units(g_htim2);

    if (HAL_TIM_BREAK_EnableMainOutput(g_htim1) != HAL_OK) {
        return false;
    }

    g_last_frame_ms = HAL_GetTick();
    return !g_dma_error;
}
