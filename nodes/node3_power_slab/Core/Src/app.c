/**
 * @file app.c
 * @brief Node 3 (Power Slab) Application Layer Logic.
 *
 * Handles PMBus telemetry for four 12 V converters and a separate 5.2 V monitor,
 * PCB copper thermal monitoring, LM74700 diode status, 20 Hz Power Telemetry CAN stream,
 * and 0x005 eFuse Fault Alert broadcast upon overcurrent / overtemp trip.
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

static bool node3_u16_value_valid(float value) {
    return isfinite(value) && value >= 0.0f && value <= (float)UINT16_MAX;
}

static bool node3_i16_value_valid(float value) {
    return isfinite(value) && value >= -32768.0f && value <= (float)INT16_MAX;
}

static uint16_t node3_to_u16(float value) {
    return node3_u16_value_valid(value) ? (uint16_t)lroundf(value) : 0U;
}

static int16_t node3_to_i16(float value) {
    return node3_i16_value_valid(value) ? (int16_t)value : 0;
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
        if (!can_receive(&id, data, &len)) {
            return true;
        }
        if (len >= 2U && ((id == ROV_CAN_ID_EMERGENCY_BREAK && data[0] == 0xAA && data[1] == 0x55) ||
                          (id == ROV_CAN_ID_EFUSE_FAULT_ALERT && data[0] == 0xEF && data[1] == 0x01))) {
            power_sequence_emergency_stop();
            return false;
        }
    }
    return false;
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

    /* 20 Hz Power Telemetry and Protection Loop */
    if (current_time - g_last_power_time >= (1000 / ROV_POWER_TELEMETRY_FREQ_HZ)) {
        g_last_power_time = current_time;

        rov_power_telemetry_t sample = {0};
        float total_tether_power_w = 0.0f;
        float total_tether_current_a = 0.0f;
        float measured_tether_voltage_v = 0.0f;
        bool fault_detected = sequence_fault;
        bool thermal_fault = false;
        bool overcurrent_fault = false;
        int16_t max_temp_c_tenths = INT16_MIN;
        bool temp_valid = false;

        for (uint8_t i = 0; g_bricks_ready && i < ROV_NUM_12V_BRICKS; ++i) {
            rov_status_t status = pmbus_brick_read_telemetry(&g_pmbus_bricks[i]);
            /* Retry a lost transaction once within this sample. A persistent
             * read error or a real fault word still trips on the same tick. */
            if (status == ROV_ERROR) {
                status = pmbus_brick_read_telemetry(&g_pmbus_bricks[i]);
            }
            if (status != ROV_OK || !isfinite(g_pmbus_bricks[i].input_voltage_v) ||
                !isfinite(g_pmbus_bricks[i].output_voltage_v) || !isfinite(g_pmbus_bricks[i].output_current_a) ||
                !isfinite(g_pmbus_bricks[i].temperature_c)) {
                fault_detected = true;
                continue;
            }

            if (g_pmbus_bricks[i].input_voltage_v > 0.0f &&
                (measured_tether_voltage_v <= 0.0f || g_pmbus_bricks[i].input_voltage_v > measured_tether_voltage_v)) {
                measured_tether_voltage_v = g_pmbus_bricks[i].input_voltage_v;
            }

            float v12_current_ma = g_pmbus_bricks[i].output_current_a * 1000.0f;
            if (!node3_u16_value_valid(v12_current_ma)) {
                fault_detected = true;
            }
            sample.v12_current_ma[i] = node3_to_u16(v12_current_ma);
            if (g_pmbus_bricks[i].output_current_a > ROV_BRICK_MAX_CURRENT_A) {
                overcurrent_fault = true;
            }

            total_tether_power_w += g_pmbus_bricks[i].output_voltage_v * g_pmbus_bricks[i].output_current_a;

            float brick_temp_tenths_value = g_pmbus_bricks[i].temperature_c * 10.0f;
            if (!node3_i16_value_valid(brick_temp_tenths_value)) {
                fault_detected = true;
            } else if (!temp_valid || brick_temp_tenths_value > max_temp_c_tenths) {
                max_temp_c_tenths = node3_to_i16(brick_temp_tenths_value);
                temp_valid = true;
            }
            if (g_pmbus_bricks[i].temperature_c >= ROV_BRICK_MAX_SAFE_TEMP_C) {
                thermal_fault = true;
            }
            if (g_pmbus_bricks[i].status_word != 0U) {
                fault_detected = true;
            }
        }

        float pcb_temperature_c = power_get_pcb_temperature_c();
        if (!isfinite(pcb_temperature_c)) {
            fault_detected = true;
        } else {
            float pcb_temp_tenths_value = pcb_temperature_c * 10.0f;
            if (!node3_i16_value_valid(pcb_temp_tenths_value)) {
                fault_detected = true;
            } else if (!temp_valid || pcb_temp_tenths_value > max_temp_c_tenths) {
                max_temp_c_tenths = node3_to_i16(pcb_temp_tenths_value);
                temp_valid = true;
            }
            if (pcb_temperature_c >= ROV_PCB_MAX_SAFE_TEMP_C) {
                thermal_fault = true;
            }
        }

        /* The logic converter has no PMBus interface. Its measurements
         * must come from a separate monitor, never the 48 V input shunt. */
        uint32_t logic_mv = power_get_logic_voltage_mv();
        float logic_a = bsp_get_logic_current_a();
        if (!power_lm74700_is_ok() || logic_mv == 0U || logic_mv > UINT16_MAX ||
            !node3_u16_value_valid(logic_a * 1000.0f)) {
            fault_detected = true;
        } else {
            sample.v5_voltage_mv = (uint16_t)logic_mv;
            sample.v5_current_ma = node3_to_u16(logic_a * 1000.0f);
            total_tether_power_w += (float)logic_mv * 0.001f * logic_a;
            if (logic_a > ROV_LOGIC_RAIL_MAX_CURRENT_A)
                overcurrent_fault = true;
        }

        if (isfinite(total_tether_power_w) && measured_tether_voltage_v > 0.0f) {
            total_tether_current_a = total_tether_power_w / measured_tether_voltage_v;
        } else {
            fault_detected = true;
        }
        if (!isfinite(total_tether_current_a) || total_tether_power_w > ROV_TETHER_MAX_POWER_W ||
            total_tether_current_a > ROV_TETHER_MAX_CURRENT_A) {
            overcurrent_fault = true;
        }

        float tether_voltage_mv = measured_tether_voltage_v * 1000.0f;
        float tether_current_ma = total_tether_current_a * 1000.0f;
        if (!node3_u16_value_valid(tether_voltage_mv) || !node3_u16_value_valid(tether_current_ma)) {
            fault_detected = true;
        }

        fault_detected = fault_detected || thermal_fault || overcurrent_fault;
        sample.tether_voltage_mv = node3_to_u16(tether_voltage_mv);
        sample.tether_current_ma = node3_to_u16(tether_current_ma);
        sample.pcb_temp_c = temp_valid ? max_temp_c_tenths : 0;

        if (fault_detected && !sequence_fault) {
            power_sequence_emergency_stop();
        } else if (!fault_detected && node3_poll_stops() && !g_can_recovery.offline && !can_is_bus_off()) {
            /* A stop could arrive while reading the converters. Never start
             * another one before this sample has passed every check. */
            power_sequence_on_healthy_sample();
        }
        if (power_sequence_get_state() == PWR_SEQ_FAULT) {
            sample.status_flags = 0x0001U;
            if (!sequence_fault) {
                node3_report_fault();
            }
        }

        /* Stream 0x300 Power Telemetry over CAN FD */
        uint8_t tx_buf[64];
        size_t packed_len = 0;
        if (!g_can_recovery.offline &&
            rov_can_pack_power_telemetry(&sample, tx_buf, sizeof(tx_buf), &packed_len) == ROV_OK) {
            can_send(ROV_CAN_ID_POWER_TELEMETRY, tx_buf, (uint8_t)packed_len);
        }

        led_toggle();
    }
}

#if !defined(ROV_UNIT_TEST) && !defined(X19_RND_SELECTOR)
void app_main(void) {
    node3_app_init();
    while (1) {
        node3_app_step();
    }
}
#endif
