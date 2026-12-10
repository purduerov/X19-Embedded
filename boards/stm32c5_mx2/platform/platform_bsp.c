/**
 * @file platform_bsp.c
 * @brief STM32C542 HAL2 Board Support Package for Node 2 Control Board.
 * @organization Purdue ROV
 */

#include "bsp_actuator.h"
#include "bsp_i2c.h"
#include "bsp_safety.h"
#include "bsp_time.h"
#include "platform_dshot.h"
#include "rov_parameters.h"
#include "stm32_hal.h"
#include <stdbool.h>
#include <stdint.h>

static volatile bool g_emergency_tripped = false;
static uint16_t g_pwm_shadow_us[ROV_NUM_THRUSTERS] = {
    ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US,
    ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US,
};
static uint16_t g_solenoid_mask = 0U;

void bsp_init(void) {
    g_emergency_tripped = false;
    g_solenoid_mask = 0U;
    HAL_GPIO_WritePin(HAL_GPIOB, HAL_GPIO_PIN_9, HAL_GPIO_PIN_RESET);
}

uint32_t time_get_ms(void) {
    return HAL_GetTick();
}

uint64_t time_get_us(void) {
    return (uint64_t)HAL_GetTick() * 1000ULL;
}

void delay_ms(uint32_t ms) {
    HAL_Delay(ms);
}

void led_toggle(void) {
    HAL_GPIO_TogglePin(HAL_GPIOB, HAL_GPIO_PIN_9);
}

void led_set(bool state) {
    HAL_GPIO_WritePin(HAL_GPIOB, HAL_GPIO_PIN_9, state ? HAL_GPIO_PIN_SET : HAL_GPIO_PIN_RESET);
}

void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    if (channel < ROV_NUM_THRUSTERS) {
        g_pwm_shadow_us[channel] = pulse_us;
    }
}

uint16_t bsp_pwm_get_us(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS) {
        return g_pwm_shadow_us[channel];
    }
    return ROV_PWM_STOP_US;
}

void bsp_solenoid_set(uint16_t mask) {
    g_solenoid_mask = mask & 0x03FFU;
}

uint16_t bsp_solenoid_get(void) {
    return g_solenoid_mask;
}

bool bsp_leak_probe_read(uint8_t probe_idx) {
    (void)probe_idx;
    return false;
}

void bsp_emergency_brake_trip(void) {
    g_emergency_tripped = true;
    g_solenoid_mask = 0U;
    platform_dshot_emergency_stop();
}

bool bsp_is_emergency_brake_tripped(void) {
    return g_emergency_tripped;
}

void bsp_watchdog_init(uint32_t timeout_ms) {
    (void)timeout_ms;
}

void bsp_watchdog_kick(void) {
    platform_dshot_service_1khz();
}
