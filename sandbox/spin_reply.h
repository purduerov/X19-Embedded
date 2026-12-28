#pragma once

#include "dshot.h"

/* TIM1 at 170 MHz, DShot300 reply at 375 kbit/s (1360/3 ticks per cell).
 * First edge falls from idle high. An even edge count returns to idle,
 * possibly at the very end of bit 21. GCR permits runs of at most 3 cells. */
static inline bool spin_decode_reply(const uint16_t *edges, uint16_t count, uint16_t *frame) {
    if (!edges || count < 2U || count > 22U || (count & 1U)) {
        return false;
    }
    uint32_t raw = 0;
    uint32_t bits = 0;
    for (uint16_t i = 1; i < count; ++i) {
        uint32_t delta = (uint16_t)(edges[i] - edges[i - 1U]);
        uint32_t cells = (delta * 3U + 680U) / 1360U;
        /* Allow 20% of one cell of edge jitter. */
        if (cells < 1U || cells > 3U || bits + cells > 21U || delta * 3U + 272U < cells * 1360U ||
            delta * 3U > cells * 1360U + 272U) {
            return false;
        }
        raw <<= cells;
        if ((i & 1U) == 0U) {
            raw |= (1U << cells) - 1U;
        }
        bits += cells;
    }
    if (bits < 18U) {
        return false;
    }
    uint32_t tail = 21U - bits;
    raw = (raw << tail) | ((1U << tail) - 1U);
    return dshot_decode_telemetry_frame(raw, frame);
}
