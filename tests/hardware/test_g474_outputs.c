#include "bsp.h"
#include "main.h"
#include <stdio.h>

static unsigned s_failures;

#define CHECK(condition, description)                                                                                  \
    do {                                                                                                               \
        if (!(condition)) {                                                                                            \
            printf("[FAIL] %s\n", description);                                                                        \
            s_failures++;                                                                                              \
        }                                                                                                              \
    } while (0)

static uint16_t expected_compare(uint8_t channel) {
    return channel < 4U ? fake_htim1.compare[channel] : fake_htim8.compare[channel - 4U];
}

static bool s_tx_failed;
static uint8_t s_byte;

uint32_t HAL_UART_Transmit(UART_HandleTypeDef *uart, const uint8_t *data, uint16_t size, uint32_t timeout_ms) {
    CHECK(uart->Instance == LPUART1 && uart->Init.BaudRate == 115200U, "Send debug output through the ST-Link UART");
    CHECK(size == 1U && timeout_ms == 5U, "UART writes must be bounded");
    s_byte = *data;
    return s_tx_failed ? 1U : HAL_OK;
}

int main(void) {
    fake_hal_reset();
    bsp_init();

    CHECK(fake_hal_can_init_count() == 0U, "The application owns CAN initialization");
    CHECK(fake_htim1.autoreload == 2499U && fake_htim8.autoreload == 2499U, "Both timers need a 2500 us period");
    CHECK(fake_hal_gpio_was_configured(GPIOA, GPIO_PIN_2, GPIO_MODE_AF_PP, GPIO_PULLUP),
          "UART TX must use the alternate function on PA2");
    led_set(true);
    CHECK(fake_hal_get_output(GPIOA, PIN_5) == GPIO_PIN_RESET, "Do not toggle SPI SCK as an LED");
    CHECK(__io_putchar('X') == 'X' && s_byte == 'X', "UART must transmit the requested byte");
    s_tx_failed = true;
    CHECK(__io_putchar('Y') == EOF, "Report UART transmission errors");
    CHECK(fake_htim1.moe_enabled && fake_htim8.moe_enabled, "Both timers must be enabled after startup");
    CHECK(fake_htim1.pwm_started_mask == 0x0FU, "bsp_init must start all four TIM1 ESC outputs");
    CHECK(fake_htim8.pwm_started_mask == 0x0FU, "bsp_init must start all four TIM8 ESC outputs");
    for (uint8_t ch = 0; ch < 8U; ch++) {
        CHECK(expected_compare(ch) == 1500U, "Every ESC output must initialize at neutral pulse width");
    }

    for (uint8_t ch = 0; ch < 8U; ch++) {
        uint16_t pulse = (uint16_t)(1200U + (ch * 50U));
        bsp_pwm_set_us(ch, pulse);
        CHECK(bsp_pwm_get_us(ch) == pulse, "PWM readback must match its channel command");
        CHECK(expected_compare(ch) == pulse, "Each PWM channel must update its mapped timer compare register");
    }
    bsp_pwm_set_us(8U, 1800U);
    CHECK(bsp_pwm_get_us(8U) == 1500U, "Invalid PWM channels must not expose an output");

    bsp_pwm_set_us(1U, 0U);
    CHECK(expected_compare(1U) == 1500U, "A zero pulse command must stop the ESC");
    bsp_solenoid_set(0x155U);
    CHECK(bsp_solenoid_get() == 0U, "The bench has no solenoid bank");

    bsp_emergency_brake_trip();
    CHECK(bsp_is_emergency_brake_tripped(), "Brake must latch");
    for (uint8_t ch = 0; ch < 8U; ch++) {
        CHECK(expected_compare(ch) == 1500U, "Brake must return every ESC output to neutral");
        bsp_pwm_set_us(ch, 1900U);
        CHECK(bsp_pwm_get_us(ch) == 1500U && expected_compare(ch) == 1500U, "Brake must override new output commands");
    }
    CHECK(bsp_emergency_brake_reset() && !bsp_is_emergency_brake_tripped(), "Explicit reset must clear the latch");
    CHECK(expected_compare(1U) == 1500U, "Reset must leave outputs neutral");

    for (unsigned failed = 0; failed < 8; ++failed) {
        fake_hal_reset();
        TIM_HandleTypeDef *timer = (failed % 2 == 0) ? &htim1 : &htim8;
        timer->pwm_fail_mask = 1U << (failed / 2);
        bsp_init();
        CHECK(bsp_is_emergency_brake_tripped(), "Any PWM startup failure must latch the brake");
        CHECK(!fake_htim1.moe_enabled && !fake_htim8.moe_enabled, "Startup failure must disable both main outputs");
        CHECK(fake_htim1.pwm_started_mask == (1U << ((failed + 1) / 2)) - 1U &&
                  fake_htim8.pwm_started_mask == (1U << (failed / 2)) - 1U,
              "Do not start more channels after a failure");
        CHECK(!bsp_emergency_brake_reset(), "A reset cannot repair a failed PWM start");
        bsp_pwm_set_us(2U, 1900U);
        CHECK(bsp_pwm_get_us(2U) == 1500U && expected_compare(2U) == 1500U, "Failed outputs must remain neutral");
    }
    fake_hal_reset();
    bsp_init();
    CHECK(bsp_emergency_brake_reset(), "Reset is possible after a successful reinitialization");

    if (s_failures != 0U) {
        printf("G474 bench outputs: %u failure(s)\n", s_failures);
        return 1;
    }
    puts("G474 bench outputs passed");
    return 0;
}
