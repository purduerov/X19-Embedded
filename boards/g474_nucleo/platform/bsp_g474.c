/**
 * @file bsp_g474.c
 * @brief Board Support Package setup and safety coordinator for NUCLEO-G474.
 */

#include "bsp.h"
#include "g474_pwm.h"
#include "main.h"
#include "rov_parameters.h"
#include <stdio.h>

extern TIM_HandleTypeDef htim1;
extern TIM_HandleTypeDef htim8;

UART_HandleTypeDef hlpuart1;
static volatile bool g_emergency_tripped;
static bool g_pwm_ready;

bool g474_pwm_ready(void) {
    return g_pwm_ready;
}

/* No verified leak probes or power slab telemetry on the development board. */
bool bsp_leak_probe_read(uint8_t probe_idx) {
    (void)probe_idx;
    return true;
}

uint32_t bsp_get_logic_voltage_mv(void) {
    return 0U;
}

bool bsp_lm74700_status_ok(void) {
    return false;
}

void bsp_init(void) {
    /* Board initialization is also used by the CAN and sensor diagnostics. */
    __HAL_TIM_MOE_DISABLE_UNCONDITIONALLY(&htim1);
    __HAL_TIM_MOE_DISABLE_UNCONDITIONALLY(&htim8);
    g_pwm_ready = false;

    /* Disable stdout buffering so printf flushes immediately to UART */
    setvbuf(stdout, NULL, _IONBF, 0);

    /* 1. Configure clock and GPIO for LPUART1 (ST-Link Virtual COM Port) */
    RCC_PeriphCLKInitTypeDef PeriphClkInit = {0};
    PeriphClkInit.PeriphClockSelection = RCC_PERIPHCLK_LPUART1;
    PeriphClkInit.Lpuart1ClockSelection = RCC_LPUART1CLKSOURCE_HSI;
    HAL_RCCEx_PeriphCLKConfig(&PeriphClkInit);

    __HAL_RCC_LPUART1_CLK_ENABLE();
    __HAL_RCC_GPIOA_CLK_ENABLE();

    GPIO_InitTypeDef GPIO_InitStruct = {0};
    GPIO_InitStruct.Pin = GPIO_PIN_2 | GPIO_PIN_3;
    GPIO_InitStruct.Mode = GPIO_MODE_AF_PP;
    GPIO_InitStruct.Pull = GPIO_PULLUP;
    GPIO_InitStruct.Speed = GPIO_SPEED_FREQ_HIGH;
    GPIO_InitStruct.Alternate = GPIO_AF12_LPUART1;
    HAL_GPIO_Init(GPIOA, &GPIO_InitStruct);

    hlpuart1.Instance = LPUART1;
    hlpuart1.Init.BaudRate = 115200;
    hlpuart1.Init.WordLength = UART_WORDLENGTH_8B;
    hlpuart1.Init.StopBits = UART_STOPBITS_1;
    hlpuart1.Init.Parity = UART_PARITY_NONE;
    hlpuart1.Init.Mode = UART_MODE_TX_RX;
    hlpuart1.Init.HwFlowCtl = UART_HWCONTROL_NONE;
    hlpuart1.Init.OneBitSampling = UART_ONE_BIT_SAMPLE_DISABLE;
    hlpuart1.Init.ClockPrescaler = UART_PRESCALER_DIV1;
    hlpuart1.AdvancedInit.AdvFeatureInit = UART_ADVFEATURE_NO_INIT;
    HAL_UART_Init(&hlpuart1);

#if defined(X19_G474_BENCH_PWM) && X19_G474_BENCH_PWM
    /* Legacy 400 Hz PWM. Only the dedicated fake-HAL test opts in. */
    __HAL_TIM_SET_AUTORELOAD(&htim1, 2499U);
    __HAL_TIM_SET_AUTORELOAD(&htim8, 2499U);

    static const uint32_t tim_channels[4] = {
        TIM_CHANNEL_1,
        TIM_CHANNEL_2,
        TIM_CHANNEL_3,
        TIM_CHANNEL_4,
    };

    for (uint8_t i = 0; i < ROV_NUM_THRUSTERS; i++) {
        bsp_pwm_set_us(i, ROV_PWM_STOP_US);
    }

    /* HAL_TIM_PWM_Start enables MOE per channel. A later failure must turn
     * both timers off even when other channels have already started. */
    bool all_started = true;
    for (uint8_t i = 0; i < 4; i++) {
        if (HAL_TIM_PWM_Start(&htim1, tim_channels[i]) != HAL_OK ||
            HAL_TIM_PWM_Start(&htim8, tim_channels[i]) != HAL_OK) {
            __HAL_TIM_MOE_DISABLE_UNCONDITIONALLY(&htim1);
            __HAL_TIM_MOE_DISABLE_UNCONDITIONALLY(&htim8);
            all_started = false;
            bsp_emergency_brake_trip();
            break;
        }
    }
    g_pwm_ready = all_started;
#endif
    bsp_watchdog_init(2000U);
}

int __io_putchar(int ch) {
    uint8_t byte = (uint8_t)ch;
    return HAL_UART_Transmit(&hlpuart1, &byte, 1U, 5U) == HAL_OK ? ch : EOF;
}

/* PA5 is SPI1_SCK. The bench exposes neither a status LED nor solenoids. */
void led_toggle(void) {}

void led_set(bool state) {
    (void)state;
}

void bsp_solenoid_set(uint16_t mask) {
    (void)mask;
}

uint16_t bsp_solenoid_get(void) {
    return 0U;
}

void bsp_emergency_brake_trip(void) {
    g_emergency_tripped = true;
    for (uint8_t ch = 0; ch < ROV_NUM_THRUSTERS; ch++) {
        bsp_pwm_set_us(ch, ROV_PWM_STOP_US);
    }
    bsp_solenoid_set(0);
}

bool bsp_is_emergency_brake_tripped(void) {
    return g_emergency_tripped;
}

bool bsp_emergency_brake_reset(void) {
    if (!g_pwm_ready) {
        return false;
    }
    g_emergency_tripped = false;
    return true;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
#if defined(__HAL_DBGMCU_FREEZE_IWDG)
    __HAL_DBGMCU_FREEZE_IWDG();
#endif
#if defined(__HAL_DBGMCU_FREEZE_TIM1)
    __HAL_DBGMCU_FREEZE_TIM1();
#endif
#if defined(__HAL_DBGMCU_FREEZE_TIM8)
    __HAL_DBGMCU_FREEZE_TIM8();
#endif
#if defined(IWDG)
    uint32_t reload = (timeout_ms > 4095U) ? 4095U : ((timeout_ms > 0U) ? (timeout_ms - 1U) : 1U);
    IWDG->KR = 0x5555U; /* Unlock PR and RLR */
    IWDG->PR = 3U;      /* Prescaler /32 (~1 kHz from ~32 kHz LSI => ~1 ms/tick) */
    IWDG->RLR = reload;
    uint32_t guard = 100000U;
    while ((IWDG->SR != 0U) && (guard-- > 0U)) {
    }
    IWDG->KR = 0xAAAAU; /* Reload counter */
    IWDG->KR = 0xCCCCU; /* Start IWDG */
#else
    (void)timeout_ms;
#endif
}

void bsp_watchdog_kick(void) {
#if defined(IWDG)
    IWDG->KR = 0xAAAAU;
#endif
}
