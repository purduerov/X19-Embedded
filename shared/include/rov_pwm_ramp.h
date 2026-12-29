/**
 * @file rov_pwm_ramp.h
 * @brief PWM pulse-width ramping and normalized stick response.
 * @organization Purdue ROV
 */

#ifndef ROV_PWM_RAMP_H
#define ROV_PWM_RAMP_H

/* Existing clients may have included this header for the signed throttle API. */
#include "rov_throttle_ramp.h"
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

float rov_pwm_apply_expo(float raw_norm);
uint16_t rov_pwm_step_ramp(uint16_t current_us, uint16_t target_us, uint16_t max_step_us);

#ifdef __cplusplus
}
#endif

#endif /* ROV_PWM_RAMP_H */
