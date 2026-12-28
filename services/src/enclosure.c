/**
 * @file enclosure.c
 * @brief Node 1 pre-dive vacuum hold and BME280 ingress checks.
 */
#include "env_service.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include <math.h>
#include <stddef.h>

#define SAMPLE_PERIOD_MS (1000U / ROV_ENV_TELEMETRY_FREQ_HZ)
#define RH_WINDOW_MS     60000U
#define RH_SAMPLES       (RH_WINDOW_MS / SAMPLE_PERIOD_MS)
#define VACUUM_DROP_HPA  100.0f
#define SETTLE_PERIOD_MS 1000U
#define DECAY_PERIOD_MS  10000U

/* At 10 Hz the full sliding minute takes 2400 bytes. Old entries expire
 * on each sample, well before the 16-bit millisecond clock wraps. */
typedef struct {
    uint16_t ms;
    uint16_t rh_centi_pct;
} humidity_sample_t;

static humidity_sample_t history[RH_SAMPLES];
static unsigned next_sample;
static unsigned sample_count;

static struct {
    float ambient_hpa;
    float minimum_hpa;
    float reference_hpa;
    uint32_t last_ms;
    uint32_t reference_ms;
    unsigned windows;
    rov_vacuum_state_t state;
} hold;

void env_enclosure_reset(void) {
    hold.ambient_hpa = 0.0f;
    hold.state = ROV_VAC_ATMOSPHERIC;
    sample_count = 0U;
    next_sample = 0U;
}

static bool rapid_humidity_rise(uint32_t now, float humidity) {
    uint16_t rh = (uint16_t)(humidity * 100.0f + 0.5f);
    bool spike = false;
    /* Walk backwards to the first expired sample. Trimming it permanently
     * keeps it from reappearing after the next clock wrap. */
    for (unsigned ago = 0; ago < sample_count; ++ago) {
        const humidity_sample_t *old = &history[(next_sample + RH_SAMPLES - 1U - ago) % RH_SAMPLES];
        if ((uint16_t)(now - old->ms) > RH_WINDOW_MS) {
            sample_count = ago;
            break;
        }
        if (rh > old->rh_centi_pct + 1500U)
            spike = true;
    }
    history[next_sample] = (humidity_sample_t){(uint16_t)now, rh};
    next_sample = (next_sample + 1U) % RH_SAMPLES;
    if (sample_count < RH_SAMPLES)
        ++sample_count;
    return spike;
}

static void update_hold(uint32_t now, float pressure) {
    if (hold.state == ROV_VAC_FAILED)
        return;
    if (hold.ambient_hpa - pressure <= VACUUM_DROP_HPA) {
        if (hold.state != ROV_VAC_ATMOSPHERIC)
            hold.state = ROV_VAC_FAILED;
        return;
    }
    if (hold.state == ROV_VAC_ATMOSPHERIC) {
        hold.state = ROV_VAC_PUMPING;
        hold.reference_ms = now;
        hold.reference_hpa = pressure;
        hold.windows = 0U;
        return;
    }

    uint32_t elapsed = now - hold.reference_ms;
    bool settling = hold.state == ROV_VAC_PUMPING;
    if (elapsed < (settling ? SETTLE_PERIOD_MS : DECAY_PERIOD_MS))
        return;

    float change_pa = (pressure - hold.reference_hpa) * 100.0f;
    hold.reference_ms = now;
    hold.reference_hpa = pressure;
    if (settling) {
        /* Require 15 consecutive seconds below 10 Pa/s in either direction. */
        hold.windows = fabsf(change_pa) * 1000.0f < 10.0f * elapsed ? hold.windows + 1U : 0U;
        if (hold.windows >= 15U) {
            hold.state = ROV_VAC_TESTING;
            hold.windows = 0U;
        }
    } else if (change_pa * 60000.0f > 170.0f * elapsed) {
        hold.state = ROV_VAC_FAILED;
    } else if (hold.state == ROV_VAC_TESTING && ++hold.windows >= 60U) {
        /* Keep checking for deterioration even after ten good minutes. */
        hold.state = ROV_VAC_PASSED;
    }
}

void env_enclosure_update(uint32_t now, rov_env_telemetry_t *sample) {
    if (sample == NULL)
        return;
    float pressure = sample->pressure_hpa;
    bool valid = pressure > 0.0f && isfinite(pressure) && isfinite(sample->temperature_c) &&
                 sample->humidity_pct >= 0.0f && sample->humidity_pct <= 100.0f;
    if (!valid || (hold.ambient_hpa > 0.0f && now - hold.last_ms >= 2U * SAMPLE_PERIOD_MS)) {
        sample_count = 0U;
        if (hold.state != ROV_VAC_ATMOSPHERIC)
            hold.state = ROV_VAC_FAILED;
    }
    hold.last_ms = now;
    if (!valid) {
        sample->pressure_hpa = 0.0f;
        sample->temperature_c = 0.0f;
        sample->humidity_pct = 0.0f;
        sample->vacuum_state = hold.state == ROV_VAC_FAILED ? ROV_VAC_FAILED : ROV_VAC_UNAVAILABLE;
        return;
    }
    if (hold.ambient_hpa == 0.0f) {
        hold.ambient_hpa = pressure;
        hold.minimum_hpa = pressure;
    }
    if (pressure < hold.minimum_hpa)
        hold.minimum_hpa = pressure;
    if (rapid_humidity_rise(now, sample->humidity_pct) || sample->humidity_pct >= ROV_LEAK_HUMIDITY_MAX_PCT ||
        pressure - hold.minimum_hpa >= ROV_LEAK_PRESSURE_DROP_THRESHOLD_HPA)
        sample->leak_flags |= 0x01U;

    if (sample->leak_flags)
        hold.state = ROV_VAC_FAILED;
    update_hold(now, pressure);
    sample->vacuum_state = (uint8_t)hold.state;
}
