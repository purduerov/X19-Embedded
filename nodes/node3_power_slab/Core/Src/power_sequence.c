#include "power_sequence.h"

#include "bsp.h"
#include "power_service.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include <math.h>

#define LOGIC_MIN_VOLTAGE_MV  5000U
#define LOGIC_STABLE_TIME_MS  500U
#define BRICK_STAGGER_TIME_MS 50U

static power_seq_state_t g_state = PWR_SEQ_INIT;
static uint32_t g_state_start_ms = 0U;
static uint8_t g_next_brick = 0U;
static bool g_logic_stable_started = false;

static bool logic_voltage_ready(void) {
    uint32_t mv = power_get_logic_voltage_mv();
    /* A value outside the telemetry range is already a protection fault. */
    return mv > LOGIC_MIN_VOLTAGE_MV && mv <= UINT16_MAX;
}

static bool supply_ready(void) {
    return power_lm74700_is_ok() && logic_voltage_ready();
}

static void enter_fault_state(void) {
    /**
     * This must be the first action.
     * Emergency shutdown requirement is < 1 ms.
     */
    bsp_power_brick_disable_all();

    g_state = PWR_SEQ_FAULT;
}

void power_sequence_init(void) {
    /**
     * Requirement:
     * all 12 V bricks disabled immediately on startup.
     */
    bsp_power_brick_disable_all();

    power_slab_temperature_init();
    g_state = PWR_SEQ_INIT;
    g_state_start_ms = time_get_ms();
    g_next_brick = 0U;
    g_logic_stable_started = false;
}

void power_sequence_step(void) {
    uint32_t now = time_get_ms();

    /*
     * Critical thermal fault must shut down immediately,
     * regardless of the current sequencing state.
     * Guard against NaN (fail closed).
     */
    float pcb_temp_c = power_get_pcb_temperature_c();
    if (!isfinite(pcb_temp_c) || pcb_temp_c >= ROV_PCB_MAX_SAFE_TEMP_C) {
        enter_fault_state();
        return;
    }

    switch (g_state) {
    case PWR_SEQ_INIT: {
        bsp_power_brick_disable_all();

        g_state = PWR_SEQ_WAIT_LOGIC_STABLE;
        g_state_start_ms = now;
        g_logic_stable_started = false;

        break;
    }

    case PWR_SEQ_WAIT_LOGIC_STABLE: {
        if (logic_voltage_ready()) {
            /*
             * Start the 500 ms timer only when the logic rail
             * first rises above 5.0 V.
             */
            if (!g_logic_stable_started) {
                g_logic_stable_started = true;
                g_state_start_ms = now;
            }

            /*
             * The voltage must remain continuously above
             * 5.0 V for at least 500 ms.
             */
            if ((now - g_state_start_ms) >= LOGIC_STABLE_TIME_MS) {
                g_state = PWR_SEQ_DIAGNOSTICS;
            }
        } else {
            /* The full 500 ms stability period must restart. */
            g_logic_stable_started = false;
        }

        break;
    }

    case PWR_SEQ_DIAGNOSTICS: {
        if (!supply_ready()) {
            enter_fault_state();
            break;
        }

        g_next_brick = 0U;
        g_state_start_ms = now;
        g_state = PWR_SEQ_STAGGER_ENABLE;

        break;
    }

    case PWR_SEQ_STAGGER_ENABLE:
    case PWR_SEQ_RUNNING: {
        if (!supply_ready()) {
            enter_fault_state();
        }

        break;
    }

    case PWR_SEQ_FAULT: {
        /*
         * Stay latched off.
         */
        bsp_power_brick_disable_all();

        break;
    }

    default: {
        enter_fault_state();
        break;
    }
    }
}

void power_sequence_on_healthy_sample(void) {
    if (g_state != PWR_SEQ_STAGGER_ENABLE) {
        return;
    }
    /* The monitor transactions can take time. Recheck the supply before
     * changing an output and count the next delay from the actual request. */
    if (!supply_ready()) {
        enter_fault_state();
        return;
    }
    if (time_get_ms() - g_state_start_ms >= BRICK_STAGGER_TIME_MS) {
        bsp_power_brick_enable(g_next_brick);
        ++g_next_brick;
        g_state_start_ms = time_get_ms();
        if (g_next_brick >= ROV_NUM_12V_BRICKS) {
            g_state = PWR_SEQ_RUNNING;
        }
    }
}

void power_sequence_emergency_stop(void) {
    /* Local faults and received emergency frames share this latch. */
    enter_fault_state();
}

power_seq_state_t power_sequence_get_state(void) {
    return g_state;
}
