/**
 * @file rov_timesync.c
 * @brief Distributed Time Synchronization & Network Latency Engine Implementation.
 * @organization Purdue ROV
 */

#include "rov_timesync.h"
#include <string.h>

#define ROV_TIME_SYNC_FLAG_VALID (0x02U)
#define SYNC_PERIOD_US           (1000000U / ROV_TIME_SYNC_MASTER_FREQ_HZ)
#define SLEW_INTERVAL_US         (SYNC_PERIOD_US / ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP)

_Static_assert(SLEW_INTERVAL_US > 1U, "Clock corrections must be slower than the local timer");

/* Apply negative corrections one microsecond at a time over the nominal
 * sync period. Read-only queries do not affect the rate. At 10 Hz and
 * 50 us per update, one local tick in every 2000 repeats a timestamp. */
static int64_t effective_offset(const rov_timesync_state_t *ts, uint64_t now_us) {
    uint64_t elapsed = now_us - ts->last_sync_rx_us;
    if (!ts->negative_slew_us || elapsed >= SYNC_PERIOD_US)
        return ts->clock_offset_us;
    uint32_t applied = (uint32_t)elapsed / SLEW_INTERVAL_US;
    if (applied >= ts->negative_slew_us)
        return ts->clock_offset_us;
    /* The sum cannot exceed the previous offset from which the slew began. */
    return ts->clock_offset_us + (ts->negative_slew_us - applied);
}

/* Subtract in the unsigned timestamp domain before narrowing the offset.
 * INT64_MIN has no positive counterpart in int64_t. */
static bool clock_difference(uint64_t a, uint64_t b, int64_t *difference) {
    if (a >= b) {
        if (a - b > INT64_MAX)
            return false;
        *difference = (int64_t)(a - b);
    } else {
        const uint64_t limit = (uint64_t)INT64_MAX + 1U;
        if (b - a > limit)
            return false;
        *difference = b - a == limit ? INT64_MIN : -(int64_t)(b - a);
    }
    return true;
}

void rov_timesync_init(rov_timesync_state_t *ts) {
    if (!ts)
        return;

    memset(ts, 0, sizeof(rov_timesync_state_t));
    ts->one_way_delay_us = ROV_TIME_SYNC_DEFAULT_DELAY_US;
    ts->synchronized = false;
    ts->initial_sync_done = false;
}

rov_status_t rov_timesync_process_master(rov_timesync_state_t *ts, const rov_time_sync_master_t *sync,
                                         uint64_t local_rx_us) {
    if (!ts || !sync)
        return ROV_ERR_INVALID_ARG;

    if ((sync->flags & ROV_TIME_SYNC_FLAG_VALID) == 0U) {
        ts->master_status = sync->flags;
        ts->synchronized = false;
        return ROV_OK;
    }

    bool timed_out = false;
    if (ts->initial_sync_done) {
        timed_out = (local_rx_us < ts->last_sync_rx_us) ||
                    ((local_rx_us - ts->last_sync_rx_us) > (uint64_t)ROV_TIME_SYNC_TIMEOUT_MS * 1000ULL);
        uint32_t advance = sync->sync_seq - ts->last_seq;
        if (!timed_out && (advance == 0U || advance > INT32_MAX)) {
            return ROV_ERR_INVALID_ARG;
        }
    }

    /* Target synchronized master time accounting for one-way bus propagation delay */
    int64_t target_offset;
    if (sync->master_time_us > UINT64_MAX - ts->one_way_delay_us ||
        !clock_difference(sync->master_time_us + ts->one_way_delay_us, local_rx_us, &target_offset))
        return ROV_ERR_INVALID_ARG;

    if (!ts->initial_sync_done || timed_out) {
        /* First sync or recovery after timeout: snap directly to master time */
        ts->clock_offset_us = target_offset;
        ts->negative_slew_us = 0U;
        ts->initial_sync_done = true;
    } else {
        /* The distance between two valid signed offsets can require 64 unsigned bits. */
        int64_t prior = effective_offset(ts, local_rx_us);
        if (target_offset > prior && (uint64_t)target_offset - (uint64_t)prior > ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP)
            target_offset = prior + ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP;
        if (target_offset < prior && (uint64_t)prior - (uint64_t)target_offset > ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP)
            target_offset = prior - ROV_TIME_SYNC_MAX_SLEW_US_PER_STEP;
        ts->negative_slew_us = target_offset < prior ? (uint32_t)(prior - target_offset) : 0U;
        ts->clock_offset_us = target_offset;
    }

    ts->last_sync_rx_us = local_rx_us;
    ts->last_master_time_us = sync->master_time_us;
    ts->last_seq = sync->sync_seq;
    ts->master_status = sync->flags;
    ts->synchronized = true;

    return ROV_OK;
}

rov_status_t rov_timesync_calc_latency(uint64_t t1_us, uint64_t t2_us, uint64_t t3_us, uint64_t t4_us,
                                       int64_t *offset_us, uint32_t *rtt_us, uint32_t *one_way_delay_us) {
    if (!offset_us || !rtt_us || !one_way_delay_us)
        return ROV_ERR_INVALID_ARG;

    /* Check causality */
    if (t4_us < t1_us || t3_us < t2_us)
        return ROV_ERR_INVALID_ARG;

    uint64_t total_elapsed = t4_us - t1_us;
    uint64_t node_dwell = t3_us - t2_us;

    if (total_elapsed < node_dwell)
        return ROV_ERR_INVALID_ARG;

    uint64_t rtt = total_elapsed - node_dwell;
    if (rtt > (uint64_t)UINT32_MAX)
        return ROV_ERR_INVALID_ARG;
    /* Offset = t2 - (t1 + RTT/2). The midpoint cannot exceed t4.
     * For odd RTT, round the signed result toward zero as in C division. */
    uint64_t midpoint = t1_us + rtt / 2U;
    if ((rtt & 1U) && t2_us > midpoint)
        ++midpoint;
    if (!clock_difference(t2_us, midpoint, offset_us))
        return ROV_ERR_INVALID_ARG;
    *rtt_us = (uint32_t)rtt;
    *one_way_delay_us = (uint32_t)(rtt / 2U);

    return ROV_OK;
}

rov_status_t rov_timesync_update_latency(rov_timesync_state_t *ts, uint32_t rtt_us, uint32_t one_way_delay_us) {
    if (!ts)
        return ROV_ERR_INVALID_ARG;

    /* Exponential moving average jitter estimation */
    uint32_t delay_diff = (one_way_delay_us > ts->one_way_delay_us) ? (one_way_delay_us - ts->one_way_delay_us)
                                                                    : (ts->one_way_delay_us - one_way_delay_us);
    ts->jitter_us = (uint32_t)(((uint64_t)ts->jitter_us * 3U + delay_diff) / 4U);

    ts->round_trip_us = rtt_us;
    ts->one_way_delay_us = one_way_delay_us;

    return ROV_OK;
}

uint64_t rov_timesync_get_time_us(const rov_timesync_state_t *ts, uint64_t local_now_us) {
    if (!ts || !rov_timesync_is_synchronized(ts, local_now_us))
        return local_now_us;

    int64_t offset = effective_offset(ts, local_now_us);
    if (offset < 0) {
        uint64_t magnitude = 0ULL - (uint64_t)offset;
        return magnitude > local_now_us ? 0U : local_now_us - magnitude;
    }
    uint64_t advance = (uint64_t)offset;
    return advance > UINT64_MAX - local_now_us ? UINT64_MAX : local_now_us + advance;
}

bool rov_timesync_is_synchronized(const rov_timesync_state_t *ts, uint64_t local_now_us) {
    if (!ts || !ts->synchronized || !ts->initial_sync_done)
        return false;

    if (local_now_us < ts->last_sync_rx_us)
        return false;

    uint64_t elapsed_us = local_now_us - ts->last_sync_rx_us;
    if (elapsed_us > (uint64_t)ROV_TIME_SYNC_TIMEOUT_MS * 1000ULL)
        return false;

    return true;
}
