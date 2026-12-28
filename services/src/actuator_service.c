/**
 * @file actuator_service.c
 * @brief Implementation of actuator service (ESC PWM & pneumatic solenoids).
 */

#include "actuator_service.h"
#include "bsp_actuator.h"
#include "dshot.h"
#include "rov_parameters.h"
#include "safety_service.h"

static int16_t g_thruster_throttle[ROV_NUM_THRUSTERS];

void actuator_service_init(void) {
    actuators_stop_all();
}

void pwm_set_pulse_us(uint8_t channel, uint16_t pulse_us) {
    if (channel >= ROV_NUM_THRUSTERS) {
        return;
    }

    /* Interlock: if safety is tripped, force neutral */
    if (safety_is_tripped()) {
        bsp_pwm_set_us(channel, ROV_PWM_STOP_US);
        return;
    }

    /* Enforce fail-safe neutral for invalid low pulses, clamp high */
    if (pulse_us < ROV_PWM_MIN_US) {
        pulse_us = ROV_PWM_STOP_US;
    } else if (pulse_us > ROV_PWM_MAX_US) {
        pulse_us = ROV_PWM_MAX_US;
    }

    bsp_pwm_set_us(channel, pulse_us);
}

uint16_t pwm_get_pulse_us(uint8_t channel) {
    if (channel >= ROV_NUM_THRUSTERS || safety_is_tripped()) {
        return ROV_PWM_STOP_US;
    }
    return bsp_pwm_get_us(channel);
}

void thruster_set_throttle(uint8_t channel, int16_t throttle) {
    if (channel >= ROV_NUM_THRUSTERS) {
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
    if (channel >= ROV_NUM_THRUSTERS || safety_is_tripped()) {
        return ROV_THROTTLE_STOP;
    }
    return g_thruster_throttle[channel];
}

void solenoid_set_mask(uint16_t mask) {
    if (safety_is_tripped()) {
        bsp_solenoid_set(0);
        return;
    }

    uint16_t clean_mask = (uint16_t)(mask & 0x03FFU);
    for (uint8_t valve = 0U; valve < ROV_NUM_SOLENOIDS; valve++) {
        uint16_t pair_mask = (uint16_t)(0x3U << (valve * 2U));
        if ((clean_mask & pair_mask) == pair_mask) {
            bsp_solenoid_set(0);
            return;
        }
    }

    bsp_solenoid_set(clean_mask);
}

uint16_t solenoid_get_mask(void) {
    if (safety_is_tripped()) {
        return 0;
    }
    return bsp_solenoid_get();
}

void actuators_stop_all(void) {
    uint16_t stop_frame = dshot_prepare_packet(DSHOT_CMD_MOTOR_STOP, false, false);
    for (uint8_t ch = 0; ch < ROV_NUM_THRUSTERS; ch++) {
        g_thruster_throttle[ch] = ROV_THROTTLE_STOP;
        bsp_dshot_set_frame(ch, stop_frame);
        bsp_pwm_set_us(ch, ROV_PWM_STOP_US);
    }
    bsp_solenoid_set(0);
}
