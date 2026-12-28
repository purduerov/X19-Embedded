#include "bsp.h"
#include "main.h"
#include "rov_parameters.h"
#include <assert.h>

void app_main(void);

uint32_t HAL_UART_Transmit(UART_HandleTypeDef *uart, const uint8_t *data, uint16_t size, uint32_t timeout_ms) {
    (void)uart;
    (void)data;
    (void)size;
    (void)timeout_ms;
    return HAL_OK;
}

static void check_idle(void) {
    assert(fake_htim1.pwm_started_mask == 0U && fake_htim8.pwm_started_mask == 0U);
    assert(!fake_htim1.moe_enabled && !fake_htim8.moe_enabled);
}

int main(void) {
    fake_hal_reset();
    app_main();
    assert(fake_hal_gpio_was_configured(GPIOA, GPIO_PIN_8, GPIO_MODE_INPUT, GPIO_NOPULL));
    assert(!fake_hal_gpio_was_configured(GPIOA, GPIO_PIN_2, GPIO_MODE_AF_PP, GPIO_PULLUP));
    check_idle();

    fake_htim1.moe_enabled = fake_htim8.moe_enabled = true;
    bsp_init();
    check_idle();
    assert(fake_hal_gpio_was_configured(GPIOA, GPIO_PIN_2, GPIO_MODE_AF_PP, GPIO_PULLUP));
    for (uint8_t ch = 0; ch < ROV_NUM_THRUSTERS; ++ch) {
        bsp_pwm_set_us(ch, 1900U);
        assert(bsp_pwm_get_us(ch) == ROV_PWM_STOP_US);
        check_idle();
    }
    bsp_emergency_brake_trip();
    assert(bsp_is_emergency_brake_tripped());
    assert(!bsp_emergency_brake_reset());
    bsp_init();
    assert(!bsp_emergency_brake_reset());
    assert(bsp_is_emergency_brake_tripped());
    check_idle();
    return 0;
}
