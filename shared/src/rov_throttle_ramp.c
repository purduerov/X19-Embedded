#include "rov_throttle_ramp.h"
#include "rov_parameters.h"

static int16_t clamp_throttle(int16_t command) {
    if (command > ROV_THROTTLE_MAX) {
        return ROV_THROTTLE_MAX;
    }
    if (command < ROV_THROTTLE_MIN) {
        return ROV_THROTTLE_MIN;
    }
    return command;
}

int16_t rov_throttle_step_ramp(int16_t current, int16_t target, int16_t max_step) {
    current = clamp_throttle(current);
    if (max_step <= 0) {
        return current;
    }

    target = clamp_throttle(target);
    const int32_t delta = (int32_t)target - current;
    if (delta > max_step) {
        return (int16_t)(current + max_step);
    }
    if (delta < -(int32_t)max_step) {
        return (int16_t)(current - max_step);
    }
    return target;
}
