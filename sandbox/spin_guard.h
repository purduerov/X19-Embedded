#pragma once

#include "dshot.h"

#define SPIN_SILENT     UINT16_MAX
#define SPIN_RELEASE_MS 50U
#define SPIN_ARM_MS     2000U
#define SPIN_RUN_MS     250U

typedef enum { SPIN_UNAVAILABLE, SPIN_RELEASED, SPIN_HELD } spin_input_t;

typedef struct {
    enum { SPIN_LOCKED, SPIN_RELEASING, SPIN_READY_TO_HOLD, SPIN_ACTIVE } state;
    uint32_t since;
    uint32_t last_sample;
} spin_guard_t;

/* Time from the press bounds the entire sequence, including zero-command arming.
 * A late sample must never resume a partially completed run. */
static inline uint16_t spin_step(spin_guard_t *guard, uint32_t now, spin_input_t input) {
    uint32_t gap = now - guard->last_sample;
    guard->last_sample = now;
    if (guard->state == SPIN_ACTIVE) {
        uint32_t elapsed = now - guard->since;
        if (input != SPIN_HELD || gap > 5U || elapsed >= SPIN_ARM_MS + SPIN_RUN_MS) {
            guard->state = SPIN_LOCKED;
            return DSHOT_CMD_MOTOR_STOP;
        }
        return elapsed < SPIN_ARM_MS ? DSHOT_CMD_MOTOR_STOP : dshot_from_signed_throttle(50);
    }
    /* A release must be observed continuously, including before the press. */
    if (gap > 5U) {
        guard->state = SPIN_LOCKED;
    }
    if (input == SPIN_RELEASED) {
        if (guard->state == SPIN_LOCKED) {
            guard->state = SPIN_RELEASING;
            guard->since = now;
        } else if (now - guard->since >= SPIN_RELEASE_MS) {
            guard->state = SPIN_READY_TO_HOLD;
        }
    } else if (input == SPIN_HELD && guard->state == SPIN_READY_TO_HOLD) {
        guard->state = SPIN_ACTIVE;
        guard->since = now;
        return DSHOT_CMD_MOTOR_STOP;
    } else {
        guard->state = SPIN_LOCKED;
    }
    return SPIN_SILENT;
}
