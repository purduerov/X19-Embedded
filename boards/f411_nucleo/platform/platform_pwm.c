/**
 * @file platform_pwm.c
 * @brief NUCLEO-F411 platform PWM & solenoid implementation.
 */

#include "bsp.h"
#include "rov_parameters.h"

static uint16_t g_bench_pwm[ROV_NUM_THRUSTERS] = {ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US,
                                                  ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US, ROV_PWM_STOP_US};
static uint16_t g_bench_solenoids = 0;

void bsp_pwm_set_us(uint8_t channel, uint16_t pulse_us) {
    if (channel < ROV_NUM_THRUSTERS) {
        g_bench_pwm[channel] = bsp_is_emergency_brake_tripped() ? ROV_PWM_STOP_US : pulse_us;
    }
}

uint16_t bsp_pwm_get_us(uint8_t channel) {
    return (channel < ROV_NUM_THRUSTERS) ? g_bench_pwm[channel] : ROV_PWM_STOP_US;
}

void bsp_solenoid_set(uint16_t mask) {
    g_bench_solenoids = bsp_is_emergency_brake_tripped() ? 0U : mask;
}

uint16_t bsp_solenoid_get(void) {
    return g_bench_solenoids;
}
