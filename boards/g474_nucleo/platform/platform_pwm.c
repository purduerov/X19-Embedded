/**
 * @file platform_pwm.c
 * @brief NUCLEO-G474 platform 8-channel ESC PWM driver (TIM1/TIM8).
 */

#include "bsp.h"
#include "g474_pwm.h"
#include "main.h"
#include "rov_parameters.h"

extern TIM_HandleTypeDef htim1;
extern TIM_HandleTypeDef htim8;

static uint16_t g_pwm_duty_us[ROV_NUM_THRUSTERS];

void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    if (channel >= ROV_NUM_THRUSTERS) {
        return;
    }

    if (bsp_is_emergency_brake_tripped() || !g474_pwm_ready() || pulse_us == 0U) {
        pulse_us = ROV_PWM_STOP_US;
    } else if (pulse_us < ROV_PWM_MIN_US) {
        pulse_us = ROV_PWM_MIN_US;
    } else if (pulse_us > ROV_PWM_MAX_US) {
        pulse_us = ROV_PWM_MAX_US;
    }

    g_pwm_duty_us[channel] = pulse_us;
    switch (channel) {
    case 0:
        __HAL_TIM_SET_COMPARE(&htim1, TIM_CHANNEL_1, pulse_us);
        break;
    case 1:
        __HAL_TIM_SET_COMPARE(&htim1, TIM_CHANNEL_2, pulse_us);
        break;
    case 2:
        __HAL_TIM_SET_COMPARE(&htim1, TIM_CHANNEL_3, pulse_us);
        break;
    case 3:
        __HAL_TIM_SET_COMPARE(&htim1, TIM_CHANNEL_4, pulse_us);
        break;
    case 4:
        __HAL_TIM_SET_COMPARE(&htim8, TIM_CHANNEL_1, pulse_us);
        break;
    case 5:
        __HAL_TIM_SET_COMPARE(&htim8, TIM_CHANNEL_2, pulse_us);
        break;
    case 6:
        __HAL_TIM_SET_COMPARE(&htim8, TIM_CHANNEL_3, pulse_us);
        break;
    case 7:
        __HAL_TIM_SET_COMPARE(&htim8, TIM_CHANNEL_4, pulse_us);
        break;
    default:
        break;
    }
}

uint16_t bsp_pwm_get_us(uint8_t channel) {
    if (channel < ROV_NUM_THRUSTERS && g474_pwm_ready()) {
        return g_pwm_duty_us[channel];
    }
    return ROV_PWM_STOP_US;
}
