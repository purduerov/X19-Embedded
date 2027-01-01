/**
 * @file app.c
 * @brief Node 3 (Power Slab) Application Layer Logic.
 *
 * Handles PMBus telemetry for four 12 V converters and a separate 5.2 V monitor,
 * PCB copper thermal monitoring, LM74700 diode status, 20 Hz Power Telemetry CAN stream,
 * and 0x005 eFuse Fault Alert broadcast on a protection trip.
 * Pure application logic with zero vendor ST HAL calls.
 * @organization Purdue ROV
 */

#include "app.h"
#include "bsp.h"
#include "can_interface.h"
#include "pmbus_brick.h"
#include "power_sequence.h"
#include "power_service.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "safety_service.h"
#include <math.h>

static pmbus_brick_dev_t g_pmbus_bricks[ROV_NUM_12V_BRICKS];
static bool g_bricks_ready;
static uint32_t g_last_power_time = 0;
static bool g_can_ready = false;
static can_recovery_t g_can_recovery;
static bool g_fault_alert_latched = false;

/* Convert V or A to the corresponding unsigned mV or mA field. Latch
 * errors across the sample so subsequent good readings cannot clear one. */
static uint16_t node3_milli(float value, bool *fault) {
    float milli = value * 1000.0f;
    if (!isfinite(milli) || milli < 0.0f || milli > (float)UINT16_MAX) {
        *fault = true;
        return 0U;
    }
    return (uint16_t)lroundf(milli);
}

typedef struct {
    int16_t tenths;
    bool valid;
} peak_temperature_t;

/* The legacy pcb_temp_c field carries the highest valid measurement.
 * Use the unrounded sensor value for the corresponding protection limit. */
static bool node3_record_temperature(peak_temperature_t *peak, float celsius, float limit) {
    float tenths = celsius * 10.0f;
    if (!isfinite(tenths) || tenths < (float)INT16_MIN || tenths > (float)INT16_MAX) {
        return false;
    }
    int16_t reading = (int16_t)tenths;
    if (!peak->valid || reading > peak->tenths) {
        peak->tenths = reading;
        peak->valid = true;
    }
    return celsius < limit;
}

/* The sequencer already cut power. Report on the same step and retry a
 * saturated CAN queue without waiting for the next telemetry interval. */
static void node3_report_fault(void) {
    if (!g_fault_alert_latched) {
        safety_emergency_trip();
        const uint8_t alert[8] = {0xEF, 0x01, 0x01};
        g_fault_alert_latched =
            !g_can_recovery.offline && can_send_emergency(ROV_CAN_ID_EFUSE_FAULT_ALERT, alert, sizeof(alert));
    }
}

static bool init_converters(void) {
    const rov_i2c_bus_t *bus = bsp_i2c_bus();
    for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; ++i) {
        uint8_t addr = bsp_power_brick_address(i);
        for (uint8_t prev = 0; prev < i; ++prev) {
            if (g_pmbus_bricks[prev].pmbus_addr == addr)
                return false;
        }
        if (pmbus_brick_init(&g_pmbus_bricks[i], bus, addr) != ROV_OK)
            return false;
    }
    return true;
}

void node3_app_init(void) {
    bsp_init();
    safety_service_init();

    /* Request all four converters off before CAN bring-up. Board wiring
     * and the power-up state of the enable inputs are unverified. */
    power_sequence_init();

    g_can_recovery = (can_recovery_t){0};
    g_can_ready = can_init(CAN_RX_SAFETY_ONLY);

    g_bricks_ready = init_converters();

    g_last_power_time = 0;
    g_fault_alert_latched = false;
    if (!g_can_ready || !g_bricks_ready) {
        power_sequence_emergency_stop();
    }
}

/* A busy FIFO must not turn the bounded receive loop into permission to
 * enable a converter. Only an observed empty queue passes this check. */
static bool node3_poll_stops(void) {
    uint32_t id;
    uint8_t data[64], len;
    for (unsigned i = 0; i < 32U; ++i) {
        can_poll_result_t result = can_poll(&id, data, &len);
        if (result == CAN_POLL_IGNORED)
            continue;
        if (result == CAN_POLL_SAFETY_LOST) {
            power_sequence_emergency_stop();
            return false;
        }
        if (result != CAN_POLL_FRAME) {
            return result == CAN_POLL_EMPTY;
        }
        if (len >= 2U && ((id == ROV_CAN_ID_EMERGENCY_BREAK && data[0] == 0xAA && data[1] == 0x55) ||
                          (id == ROV_CAN_ID_EFUSE_FAULT_ALERT && data[0] == 0xEF && data[1] == 0x01))) {
            power_sequence_emergency_stop();
            return false;
        }
    }
    return false;
}

static bool node3_read_converter(pmbus_brick_dev_t *brick) {
    /* Retry a lost transaction once within the same sample. */
    rov_status_t status = pmbus_brick_read_telemetry(brick);
    if (status == ROV_ERROR) {
        status = pmbus_brick_read_telemetry(brick);
    }
    return status == ROV_OK && isfinite(brick->input_voltage_v) && isfinite(brick->output_voltage_v) &&
           isfinite(brick->output_current_a) && isfinite(brick->temperature_c);
}

/* Fill a zero-initialized report even on a fault. Missing channels must
 * stay zero and the other valid measurements must still reach the host. */
static bool node3_read_power(rov_power_telemetry_t *sample) {
    bool fault = !g_bricks_ready;
    float total_w = 0.0f;
    float tether_v = 0.0f;
    peak_temperature_t peak = {0};

    for (uint8_t i = 0; g_bricks_ready && i < ROV_NUM_12V_BRICKS; ++i) {
        pmbus_brick_dev_t *brick = &g_pmbus_bricks[i];
        if (!node3_read_converter(brick)) {
            fault = true;
            continue;
        }

        if (brick->input_voltage_v > tether_v) {
            tether_v = brick->input_voltage_v;
        }
        /* Keep the multiply-add for the tether estimate. Check each
         * converter separately even when the other three are idle. */
        total_w += brick->output_voltage_v * brick->output_current_a;
        sample->v12_current_ma[i] = node3_milli(brick->output_current_a, &fault);
        if (!node3_record_temperature(&peak, brick->temperature_c, ROV_BRICK_MAX_SAFE_TEMP_C) ||
            brick->output_current_a > ROV_BRICK_MAX_CURRENT_A ||
            brick->output_voltage_v * brick->output_current_a > ROV_BRICK_MAX_POWER_W || brick->status_word != 0U) {
            fault = true;
        }
    }

    if (!node3_record_temperature(&peak, power_get_pcb_temperature_c(), ROV_PCB_MAX_SAFE_TEMP_C)) {
        fault = true;
    }
    sample->pcb_temp_c = peak.tenths;

    /* The logic converter has a separate monitor. The 48 V input shunt
     * cannot supply either of the 5.2 V measurements. */
    uint32_t logic_mv = power_get_logic_voltage_mv();
    float logic_a = bsp_get_logic_current_a();
    bool invalid_current = false;
    uint16_t logic_ma = node3_milli(logic_a, &invalid_current);
    if (!power_lm74700_is_ok() || logic_mv == 0U || logic_mv > UINT16_MAX || invalid_current) {
        fault = true;
    } else {
        sample->v5_voltage_mv = (uint16_t)logic_mv;
        sample->v5_current_ma = logic_ma;
        total_w += (float)logic_mv * 0.001f * logic_a;
        /* Compare mV * A in mW before converting units or rounding to mA. */
        if (logic_a > ROV_LOGIC_RAIL_MAX_CURRENT_A ||
            (float)logic_mv * logic_a > 1000.0f * ROV_LOGIC_RAIL_MAX_POWER_W) {
            fault = true;
        }
    }

    float tether_a = 0.0f;
    if (isfinite(total_w) && tether_v > 0.0f) {
        tether_a = total_w / tether_v;
    } else {
        fault = true;
    }
    sample->tether_voltage_mv = node3_milli(tether_v, &fault);
    sample->tether_current_ma = node3_milli(tether_a, &fault);
    return !fault && total_w <= ROV_TETHER_MAX_POWER_W && tether_a <= ROV_TETHER_MAX_CURRENT_A;
}

void node3_app_step(void) {
    bsp_watchdog_kick();
    uint32_t current_time = time_get_ms();

    if (!g_can_ready) {
        power_sequence_emergency_stop();
        safety_emergency_trip();
        return;
    }

    can_service_bus_off(&g_can_recovery, current_time);

    /* Act on a waiting emergency before any sensor transactions. */
    node3_poll_stops();
    power_sequence_step();
    bool sequence_fault = power_sequence_get_state() == PWR_SEQ_FAULT;
    if (sequence_fault) {
        node3_report_fault();
    }

    if (current_time - g_last_power_time < (1000U / ROV_POWER_TELEMETRY_FREQ_HZ)) {
        return;
    }
    g_last_power_time = current_time;
    rov_power_telemetry_t sample = {0};
    bool healthy = node3_read_power(&sample);
    if (!sequence_fault) {
        if (!healthy) {
            power_sequence_emergency_stop();
        } else if (node3_poll_stops() && !g_can_recovery.offline && !can_is_bus_off()) {
            /* A stop could arrive while reading the converters. */
            power_sequence_on_healthy_sample();
        }
    }
    if (power_sequence_get_state() == PWR_SEQ_FAULT) {
        sample.status_flags = 0x0001U;
        if (!sequence_fault) {
            node3_report_fault();
        }
    }

    uint8_t tx_buf[64];
    size_t packed_len = 0;
    if (!g_can_recovery.offline &&
        rov_can_pack_power_telemetry(&sample, tx_buf, sizeof(tx_buf), &packed_len) == ROV_OK) {
        can_send(ROV_CAN_ID_POWER_TELEMETRY, tx_buf, (uint8_t)packed_len);
    }

    led_toggle();
}

#if !defined(ROV_UNIT_TEST) && !defined(X19_RND_SELECTOR)
void app_main(void) {
    node3_app_init();
    while (1) {
        node3_app_step();
    }
}
#endif
