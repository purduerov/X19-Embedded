#include "rov_parameters.h"
#include "rov_throttle_ramp.h"
#include <assert.h>
#include <stdint.h>

int main(void) {
    /* Zero is neutral. Passing through it cannot restart from a PWM pulse width. */
    assert(rov_throttle_step_ramp(4, -10, 4) == ROV_THROTTLE_STOP);
    assert(rov_throttle_step_ramp(0, -10, 4) == -4);
    assert(rov_throttle_step_ramp(-2, 6, 4) == 2);
    assert(rov_throttle_step_ramp(-8, -10, 4) == -10);
    assert(rov_throttle_step_ramp(9, 10, 4) == 10);
    assert(rov_throttle_step_ramp(14, 14, 7) == 14);

    /* A sub-unit budget is common at the 1 kHz application tick. */
    assert(rov_throttle_step_ramp(-11, 30, 0) == -11);
    assert(rov_throttle_step_ramp(11, -30, INT16_MIN) == 11);
    assert(rov_throttle_step_ramp(INT16_MAX, 0, 0) == ROV_THROTTLE_MAX);
    assert(rov_throttle_step_ramp(INT16_MIN, 0, 0) == ROV_THROTTLE_MIN);

    /* Clamp both inputs before subtracting, even at maximum reversal. */
    assert(rov_throttle_step_ramp(INT16_MIN, INT16_MAX, 1) == ROV_THROTTLE_MIN + 1);
    assert(rov_throttle_step_ramp(INT16_MAX, INT16_MIN, 1) == ROV_THROTTLE_MAX - 1);
    assert(rov_throttle_step_ramp(INT16_MIN, INT16_MAX, INT16_MAX) == ROV_THROTTLE_MAX);
    assert(rov_throttle_step_ramp(INT16_MAX, INT16_MIN, INT16_MAX) == ROV_THROTTLE_MIN);
    return 0;
}
