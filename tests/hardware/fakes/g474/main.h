#ifndef X19_G474_FAKE_MAIN_H
#define X19_G474_FAKE_MAIN_H

#include "../main.h"

#define GPIO_PIN_2           PIN_2
#define GPIO_PIN_3           PIN_3
#define GPIO_PIN_8           PIN_8
#define GPIO_MODE_AF_PP      3U
#define GPIO_SPEED_FREQ_HIGH 2U
#define GPIO_AF12_LPUART1    12U

typedef struct {
    uint32_t Instance;
    struct {
        uint32_t BaudRate, WordLength, StopBits, Parity, Mode, HwFlowCtl, OneBitSampling, ClockPrescaler;
    } Init;
    struct {
        uint32_t AdvFeatureInit;
    } AdvancedInit;
} UART_HandleTypeDef;

typedef struct {
    uint32_t PeriphClockSelection, Lpuart1ClockSelection;
} RCC_PeriphCLKInitTypeDef;

enum {
    LPUART1 = 1,
    RCC_PERIPHCLK_LPUART1,
    RCC_LPUART1CLKSOURCE_HSI,
    UART_WORDLENGTH_8B,
    UART_STOPBITS_1,
    UART_PARITY_NONE,
    UART_MODE_TX_RX,
    UART_HWCONTROL_NONE,
    UART_ONE_BIT_SAMPLE_DISABLE,
    UART_PRESCALER_DIV1,
    UART_ADVFEATURE_NO_INIT
};

#define __HAL_TIM_SET_AUTORELOAD(timer, value) ((timer)->autoreload = (value))
#define __HAL_RCC_GPIOA_CLK_ENABLE()           ((void)0)
#define __HAL_RCC_LPUART1_CLK_ENABLE()         ((void)0)
#define HAL_RCCEx_PeriphCLKConfig(config)      ((void)(config))
#define HAL_UART_Init(uart)                    ((void)(uart))

uint32_t HAL_UART_Transmit(UART_HandleTypeDef *uart, const uint8_t *data, uint16_t size, uint32_t timeout_ms);
int __io_putchar(int ch);

#endif
