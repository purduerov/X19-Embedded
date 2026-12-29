/** Signed throttle slew limiting for the control board. */
#ifndef ROV_THROTTLE_RAMP_H
#define ROV_THROTTLE_RAMP_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

/**
 * Move toward target by at most max_step signed throttle units.
 * Both commands are clamped to the vehicle range. A nonpositive budget
 * holds the clamped current command. Emergency stops bypass this ramp.
 */
int16_t rov_throttle_step_ramp(int16_t current, int16_t target, int16_t max_step);

#ifdef __cplusplus
}
#endif

#endif /* ROV_THROTTLE_RAMP_H */
