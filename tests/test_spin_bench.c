#include "spin_guard.h"
#include "spin_reply.h"
#include <assert.h>
#include <stddef.h>

static void release_for_50ms(spin_guard_t *guard, uint32_t start) {
    for (uint32_t i = 0; i <= 50U; ++i) {
        assert(spin_step(guard, start + i, SPIN_RELEASED) == SPIN_SILENT);
    }
}

static void test_guard(uint32_t start) {
    spin_guard_t guard = {0};
    assert(spin_step(&guard, start - 10000U, SPIN_HELD) == SPIN_SILENT);
    assert(spin_step(&guard, start - 100U, SPIN_HELD) == SPIN_SILENT);
    assert(spin_step(&guard, start - 55U, SPIN_RELEASED) == SPIN_SILENT);
    assert(spin_step(&guard, start - 54U, SPIN_HELD) == SPIN_SILENT);
    release_for_50ms(&guard, start - 51U);
    assert(spin_step(&guard, start, SPIN_HELD) == DSHOT_CMD_MOTOR_STOP);
    for (uint32_t i = 1; i < 2250U; ++i) {
        uint16_t value = spin_step(&guard, start + i, SPIN_HELD);
        assert(value == (i < 2000U ? DSHOT_CMD_MOTOR_STOP : dshot_from_signed_throttle(50)));
    }
    assert(spin_step(&guard, start + 2250U, SPIN_HELD) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&guard, start + 5000U, SPIN_HELD) == SPIN_SILENT);
    release_for_50ms(&guard, start + 5001U);
    assert(spin_step(&guard, start + 5052U, SPIN_HELD) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&guard, start + 5053U, SPIN_RELEASED) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&guard, start + 5054U, SPIN_HELD) == SPIN_SILENT);
}

static void test_interruptions(void) {
    spin_guard_t guard = {0};
    assert(spin_step(&guard, 0, SPIN_UNAVAILABLE) == SPIN_SILENT);
    assert(spin_step(&guard, 1, SPIN_RELEASED) == SPIN_SILENT);
    assert(spin_step(&guard, 51, SPIN_RELEASED) == SPIN_SILENT);
    assert(spin_step(&guard, 52, SPIN_HELD) == SPIN_SILENT);
    release_for_50ms(&guard, 53);
    for (uint32_t t = 104; t <= 2104; ++t) {
        spin_step(&guard, t, SPIN_HELD);
    }
    spin_guard_t copy = guard;
    assert(spin_step(&copy, 2105, SPIN_RELEASED) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&copy, 2106, SPIN_HELD) == SPIN_SILENT);
    copy = guard;
    assert(spin_step(&copy, 2105, SPIN_UNAVAILABLE) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&copy, 2106, SPIN_HELD) == SPIN_SILENT);
    assert(spin_step(&guard, 2200, SPIN_HELD) == DSHOT_CMD_MOTOR_STOP);
    assert(spin_step(&guard, 2201, SPIN_HELD) == SPIN_SILENT);
}

static void test_reply(void) {
    /* Falling start edge, then transitions of differential GCR for 0x123F. */
    const uint8_t edges[] = {0, 1, 2, 4, 5, 6, 9, 11, 14, 15, 17, 18, 19, 20};
    const uint8_t bad_crc[] = {0, 1, 2, 4, 5, 6, 9, 11, 14, 15, 16, 17, 20, 21};
    uint16_t ticks[22];
    uint16_t frame = 0;
    for (size_t i = 0; i < sizeof(edges); i++) {
        ticks[i] = (uint16_t)(65000U + (edges[i] * 1360U + 1U) / 3U);
    }
    assert(spin_decode_reply(ticks, sizeof(edges), &frame) && frame == 0x123F);
    assert(!spin_decode_reply(ticks, 0, &frame));
    assert(!spin_decode_reply(ticks, sizeof(edges) - 2, &frame));
    assert(!spin_decode_reply(ticks, 23, &frame));
    ticks[2] = ticks[1];
    assert(!spin_decode_reply(ticks, sizeof(edges), &frame));
    for (size_t i = 0; i < sizeof(edges); i++) {
        ticks[i] = edges[i] * 567U;
    }
    assert(!spin_decode_reply(ticks, sizeof(edges), &frame));
    for (size_t i = 0; i < sizeof(bad_crc); i++) {
        ticks[i] = bad_crc[i] * 453U;
    }
    assert(!spin_decode_reply(ticks, sizeof(bad_crc), &frame));
}

int main(void) {
    test_guard(10000U);
    test_guard(UINT32_MAX - 2100U);
    test_guard(20U);
    test_interruptions();
    test_reply();
    return 0;
}
