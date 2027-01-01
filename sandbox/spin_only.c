/** PA8-only DShot300 timing example for an isolated G474 development bench. */
#ifdef ROV_UNIT_TEST
#include "bsp.h"
void app_main(void) {
    /* Host tests exercise the shared guard, never the GPIO timing loop. */
}
#else
#include "spin_bench.h"

static uint32_t s_t_bit;
static uint32_t s_t1h;
static uint32_t s_t0h;

static bool spin_init(void) {
    CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;
    DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
    uint32_t before = DWT->CYCCNT;
    s_t_bit = SystemCoreClock / 300000U;
    s_t1h = (s_t_bit * 3U) / 4U;
    s_t0h = (s_t_bit * 3U) / 8U;
    GPIO_InitTypeDef gpio = {
        .Pin = GPIO_PIN_8, .Mode = GPIO_MODE_OUTPUT_PP, .Pull = GPIO_PULLUP, .Speed = GPIO_SPEED_FREQ_VERY_HIGH};
    HAL_GPIO_WritePin(GPIOA, GPIO_PIN_8, GPIO_PIN_SET);
    HAL_GPIO_Init(GPIOA, &gpio);
    return DWT->CYCCNT != before;
}

static bool spin_send(uint16_t value) {
    uint16_t packet = dshot_prepare_packet(value, false, true);
    uint32_t primask = __get_PRIMASK();
    __disable_irq();
    GPIOA->BSRR = GPIO_PIN_8;
    GPIOA->MODER = (GPIOA->MODER & ~GPIO_MODER_MODE8_Msk) | GPIO_MODER_MODE8_0;

    /* Precompute 16 pulse low-widths so bit-bang loop does zero arithmetic */
    uint32_t t_low[16];
    for (int i = 0; i < 16; i++) {
        t_low[i] = (packet & (1U << (15 - i))) ? s_t1h : s_t0h;
    }

    /* Synchronize first bit on a clean future deadline so bit 0 (MSB) has identical timing */
    uint32_t bit_start = DWT->CYCCNT + 60U;
    while ((int32_t)(DWT->CYCCNT - bit_start) < 0) {
    }

    for (int i = 0; i < 16; i++) {
        GPIOA->BSRR = (uint32_t)GPIO_PIN_8 << 16;
        uint32_t low_end = bit_start + t_low[i];
        while ((int32_t)(DWT->CYCCNT - low_end) < 0) {
        }

        GPIOA->BSRR = GPIO_PIN_8;
        bit_start += s_t_bit;
        if (i < 15) {
            while ((int32_t)(DWT->CYCCNT - bit_start) < 0) {
            }
        }
    }
    while ((int32_t)(DWT->CYCCNT - bit_start) < 0) {
    }
    GPIOA->BSRR = GPIO_PIN_8;

    /* Release pin to Input (High-Z with Pull-Up) so ESC can transmit telemetry without collision */
    GPIOA->MODER = (GPIOA->MODER & ~GPIO_MODER_MODE8_Msk);

    __set_PRIMASK(primask);
    return true;
}

void app_main(void) {
    spin_bench_run(spin_init, spin_send);
}
#endif
