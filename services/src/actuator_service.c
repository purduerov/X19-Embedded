/**
 * @file actuator_service.c
 * @brief Implementation of actuator service (ESC PWM & pneumatic solenoids).
 */

#include "actuator_service.h"
#include "bsp_actuator.h"
#include "dshot.h"
#include "rov_parameters.h"
#include "safety_service.h"

#define ESC_PULSE_MIN_US     1000U
#define ESC_PULSE_MAX_US     2000U
#define ESC_PULSE_NEUTRAL_US 1500U

static uint16_t g_pwm_pulses[8] = {ESC_PULSE_NEUTRAL_US, ESC_PULSE_NEUTRAL_US, ESC_PULSE_NEUTRAL_US,
                                   ESC_PULSE_NEUTRAL_US, ESC_PULSE_NEUTRAL_US, ESC_PULSE_NEUTRAL_US,
                                   ESC_PULSE_NEUTRAL_US, ESC_PULSE_NEUTRAL_US};
static int16_t g_thruster_throttle[8] = {0, 0, 0, 0, 0, 0, 0, 0};
static uint16_t g_solenoid_mask = 0;

void actuator_service_init(void) {
    actuators_stop_all();
}

void pwm_set_pulse_us(uint8_t channel, uint16_t pulse_us) {
    if (channel >= 8U) {
        return;
    }

    /* Interlock: if safety is tripped, force neutral */
    if (safety_is_tripped()) {
        g_pwm_pulses[channel] = ESC_PULSE_NEUTRAL_US;
        bsp_pwm_set_us(channel, ESC_PULSE_NEUTRAL_US);
        return;
    }

    /* Enforce fail-safe neutral for invalid low pulses, clamp high */
    if (pulse_us < ESC_PULSE_MIN_US) {
        pulse_us = ESC_PULSE_NEUTRAL_US;
    } else if (pulse_us > ESC_PULSE_MAX_US) {
        pulse_us = ESC_PULSE_MAX_US;
    }

    g_pwm_pulses[channel] = pulse_us;
    bsp_pwm_set_us(channel, pulse_us);
}

uint16_t pwm_get_pulse_us(uint8_t channel) {
    if (channel >= 8U || safety_is_tripped()) {
        return ESC_PULSE_NEUTRAL_US;
    }
    return g_pwm_pulses[channel];
}

void thruster_set_throttle(uint8_t channel, int16_t throttle) {
    if (channel >= 8U) {
        return;
    }

    if (safety_is_tripped()) {
        throttle = ROV_THROTTLE_STOP;
    } else if (throttle < ROV_THROTTLE_MIN) {
        throttle = ROV_THROTTLE_MIN;
    } else if (throttle > ROV_THROTTLE_MAX) {
        throttle = ROV_THROTTLE_MAX;
    }

    g_thruster_throttle[channel] = throttle;

    uint16_t dshot_val = dshot_from_signed_throttle(throttle);
    uint16_t frame_16 = dshot_prepare_packet(dshot_val, false, false);
    bsp_dshot_set_frame(channel, frame_16);
}

int16_t thruster_get_throttle(uint8_t channel) {
    if (channel >= 8U || safety_is_tripped()) {
        return ROV_THROTTLE_STOP;
    }
    return g_thruster_throttle[channel];
}

void solenoid_set_mask(uint16_t mask) {
    if (safety_is_tripped()) {
        g_solenoid_mask = 0;
        bsp_solenoid_set(0);
        return;
    }

    uint16_t clean_mask = (uint16_t)(mask & 0x03FFU);
    for (uint8_t valve = 0U; valve < ROV_NUM_SOLENOIDS; valve++) {
        uint16_t pair_mask = (uint16_t)(0x3U << (valve * 2U));
        if ((clean_mask & pair_mask) == pair_mask) {
            g_solenoid_mask = 0;
            bsp_solenoid_set(0);
            return;
        }
    }

    g_solenoid_mask = clean_mask;
    bsp_solenoid_set(g_solenoid_mask);
}

uint16_t solenoid_get_mask(void) {
    if (safety_is_tripped()) {
        return 0;
    }
    return g_solenoid_mask;
}

void actuators_stop_all(void) {
    uint16_t stop_frame = dshot_prepare_packet(DSHOT_CMD_MOTOR_STOP, false, false);
    for (uint8_t ch = 0; ch < 8U; ch++) {
        g_thruster_throttle[ch] = ROV_THROTTLE_STOP;
        g_pwm_pulses[ch] = ESC_PULSE_NEUTRAL_US;
        bsp_dshot_set_frame(ch, stop_frame);
        bsp_pwm_set_us(ch, ESC_PULSE_NEUTRAL_US);
    }
    g_solenoid_mask = 0;
    bsp_solenoid_set(0);
}
