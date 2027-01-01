/**
 * @file app.c
 * @brief Node 2 (Control Board) Application Layer Logic.
 *
 * Handles 8-channel ESC PWM outputs, 1 kHz slew-rate ramping, 10-ch SMC solenoids,
 * BMI270 IMU (when available), MS5837 Depth (I2C), and 100 Hz Navigation Telemetry (CAN FD).
 * Pure application logic with zero vendor ST HAL calls.
 * @organization Purdue ROV
 */

#include "app.h"
#include "actuator_service.h"
#include "bmi270.h"
#include "bsp.h"
#include "can_interface.h"
#include "ms5837.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "rov_throttle_ramp.h"
#include "rov_timesync.h"
#include "safety_service.h"
#include <math.h>
#include <string.h>

typedef enum { ESC_STATE_BOOT, ESC_STATE_ARMING, ESC_STATE_ACTIVE, ESC_STATE_DISARMED } esc_state_t;

static esc_state_t g_esc_state = ESC_STATE_BOOT;
static uint32_t g_esc_arming_start_ms = 0U;

static rov_safety_state_t g_safety_state;
static rov_timesync_state_t g_timesync;
static rov_thruster_cmd_t g_target_throttles;
static rov_thruster_cmd_t g_active_throttles;
static uint32_t g_slew_remainder_ms = 0U;
static bmi270_dev_t g_imu_dev;
static bool g_imu_ready;
static ms5837_dev_t g_depth_dev;
static uint8_t g_depth_status;
static uint32_t g_last_nav_time = 0;
static uint32_t g_last_ramp_time = 0;
static bool g_can_ready = false;
static can_recovery_t g_can_recovery;
static bool g_discard_queued_motion;
static bool g_dshot_ready = false;

static void node2_force_thrusters_stop(void) {
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        g_target_throttles.throttle[i] = ROV_THROTTLE_STOP;
        g_active_throttles.throttle[i] = ROV_THROTTLE_STOP;
        thruster_set_throttle((uint8_t)i, ROV_THROTTLE_STOP);
    }
    g_slew_remainder_ms = 0U;
}

static void node2_force_neutral(void) {
    node2_force_thrusters_stop();
    solenoid_set_mask(0);
}

static void node2_latch_emergency(void) {
    rov_safety_trigger_emergency_break(&g_safety_state);
    safety_emergency_trip();
    g_esc_state = ESC_STATE_DISARMED;
    node2_force_neutral();
}

static bool node2_accepts_motion(void) {
    return g_esc_state == ESC_STATE_ACTIVE && !g_safety_state.emergency_break_active && !g_discard_queued_motion;
}

void node2_app_init(void) {
    bsp_init();
    safety_service_init();
    rov_safety_init(&g_safety_state);
    rov_timesync_init(&g_timesync);

    g_can_recovery = (can_recovery_t){0};
    g_discard_queued_motion = false;
    g_can_ready = can_init(CAN_RX_CONTROL_BOARD);
    g_dshot_ready = bsp_dshot_init();
    actuator_service_init();

    memset(&g_target_throttles, 0, sizeof(g_target_throttles));
    memset(&g_active_throttles, 0, sizeof(g_active_throttles));
    g_slew_remainder_ms = 0U;

    g_esc_arming_start_ms = time_get_ms();
    g_esc_state = ESC_STATE_ARMING;

    if (!g_can_ready || !g_dshot_ready) {
        node2_latch_emergency();
        return;
    }

    g_imu_ready = bmi270_init(&g_imu_dev) == ROV_OK;
    g_depth_status = ms5837_init(&g_depth_dev, bsp_i2c_bus()) == ROV_OK ? ROV_DEPTH_PENDING : ROV_DEPTH_UNAVAILABLE;

    g_last_nav_time = 0;
    g_last_ramp_time = 0;
}

void node2_app_step(void) {
    bsp_watchdog_kick();
    uint32_t current_time = time_get_ms();

    if (!g_can_ready || !g_dshot_ready) {
        node2_force_neutral();
        safety_emergency_trip();
        return;
    }

    can_service_bus_off(&g_can_recovery, current_time);

    if (g_esc_state == ESC_STATE_ARMING && (uint32_t)(current_time - g_esc_arming_start_ms) >= ROV_ESC_ARMING_TIME_MS) {
        g_esc_state = ESC_STATE_ACTIVE;
        g_last_ramp_time = current_time;
    }

    /* A queued heartbeat can start the next ramp. Keep the timeout visible
     * for this whole step, including any valve requests behind that heartbeat. */
    const bool watchdog_stop =
        g_esc_state == ESC_STATE_ACTIVE && g_safety_state.heartbeat_initialized &&
        rov_safety_is_heartbeat_lost(&g_safety_state, current_time) &&
        (!g_safety_state.watchdog_expired || current_time - g_last_ramp_time > ROV_HEARTBEAT_TIMEOUT_MS);
    if (watchdog_stop) {
        g_safety_state.watchdog_expired = true;
        node2_force_neutral();
        g_last_ramp_time = current_time;
    }

    uint32_t rx_id;
    uint8_t rx_data[64];
    uint8_t rx_len;
    uint16_t pending_coils = 0U;
    bool drained = false;

    for (uint32_t frame_budget = 0; frame_budget < 32U; frame_budget++) {
        can_poll_result_t result = can_poll(&rx_id, rx_data, &rx_len);
        if (result == CAN_POLL_EMPTY) {
            drained = true;
            break;
        }
        if (result == CAN_POLL_IGNORED)
            continue;
        if (result == CAN_POLL_SAFETY_LOST) {
            node2_latch_emergency();
            continue;
        }
        if (result != CAN_POLL_FRAME)
            break;
        if (rx_len >= 2U && ((rx_id == ROV_CAN_ID_EMERGENCY_BREAK && rx_data[0] == 0xAA && rx_data[1] == 0x55) ||
                             (rx_id == ROV_CAN_ID_EFUSE_FAULT_ALERT && rx_data[0] == 0xEF && rx_data[1] == 0x01))) {
            node2_latch_emergency();
        } else if (g_can_recovery.offline) {
            continue;
        } else if (rx_id == ROV_CAN_ID_THRUSTER_CMD) {
            if (node2_accepts_motion()) {
                rov_thruster_cmd_t cmd;

                if (rov_can_unpack_thruster_cmd(rx_data, rx_len, &cmd) == ROV_OK) {
                    rov_safety_feed_heartbeat(&g_safety_state, current_time);
                    g_target_throttles = cmd;
                }
            }
        } else if (rx_id == ROV_CAN_ID_SOLENOID_CMD) {
            rov_solenoid_cmd_t sol;
            /* Release immediately. Delay any assertion until later frames,
             * controller errors and the DShot service have been checked. */
            pending_coils = 0U;
            if (node2_accepts_motion() && !rov_safety_is_heartbeat_lost(&g_safety_state, current_time) &&
                rov_can_unpack_solenoid_cmd(rx_data, rx_len, &sol) == ROV_OK) {
                pending_coils = sol.solenoid_mask;
            }
            if (pending_coils == 0U)
                solenoid_set_mask(0);
        } else if (rx_id == ROV_CAN_ID_TIME_SYNC_MASTER) {
            rov_time_sync_master_t sync_msg;
            if (rov_can_unpack_time_sync_master(rx_data, rx_len, &sync_msg) == ROV_OK) {
                rov_timesync_process_master(&g_timesync, &sync_msg, time_get_us());
            }
        } else if (rx_id == ROV_CAN_ID_TIME_SYNC_REQ) {
            rov_time_sync_req_t req;
            if (rov_can_unpack_time_sync_req(rx_data, rx_len, &req) == ROV_OK) {
                if (req.target_node_id == ROV_NODE_CONTROL_BOARD || req.target_node_id == ROV_NODE_BROADCAST) {
                    uint64_t rx_time_us = time_get_us();
                    rov_time_sync_resp_t resp;
                    resp.responder_node_id = ROV_NODE_CONTROL_BOARD;
                    resp.seq = req.seq;
                    resp.reserved = 0;
                    resp.status = rov_timesync_is_synchronized(&g_timesync, time_get_us()) ? 1 : 0;
                    resp.t1_us = req.t1_us;
                    resp.t2_us = rx_time_us;
                    resp.t3_us = time_get_us();
                    uint8_t resp_buf[64];
                    size_t resp_len = 0;
                    if (rov_can_pack_time_sync_resp(&resp, resp_buf, sizeof(resp_buf), &resp_len) == ROV_OK) {
                        can_send(ROV_CAN_ID_TIME_SYNC_RESP, resp_buf, (uint8_t)resp_len);
                    }
                }
            }
        }
    }

    /* A lost frame, failed read or exhausted budget can hide a release.
     * Invalidate the whole batch. Discard further motion until both FIFOs
     * are observed empty online, including across arming and recovery. */
    g_discard_queued_motion = !drained || g_can_recovery.offline;
    if (g_discard_queued_motion)
        g_safety_state.heartbeat_initialized = false;

    /* Check heartbeat timeout: if no thruster command in 250 ms, cut to stop (auto-recovers) */
    bool heartbeat_lost = rov_safety_is_heartbeat_lost(&g_safety_state, current_time);
    if (g_esc_state != ESC_STATE_ACTIVE || heartbeat_lost) {
        node2_force_neutral();
        g_last_ramp_time = current_time;
    }
    /* 1 kHz Slew-Rate Ramping Step (executed every 1 ms or on step) */
    else if ((uint32_t)(current_time - g_last_ramp_time) > 0U) {
        uint32_t dt_ms = current_time - g_last_ramp_time;
        g_last_ramp_time = current_time;

        uint64_t scaled = (uint64_t)dt_ms * (uint64_t)ROV_THRUSTER_SLEW_UNITS_PER_SEC + g_slew_remainder_ms;
        uint64_t max_step_u64 = scaled / 1000ULL;
        g_slew_remainder_ms = (uint32_t)(scaled % 1000ULL);
        int16_t max_step = max_step_u64 > (uint64_t)INT16_MAX ? INT16_MAX : (int16_t)max_step_u64;
        for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
            g_active_throttles.throttle[i] =
                rov_throttle_step_ramp(g_active_throttles.throttle[i], g_target_throttles.throttle[i], max_step);
            thruster_set_throttle((uint8_t)i, g_active_throttles.throttle[i]);
        }
    }

    /* Consume stops and expire stale commands before launching another burst. */
    if (g_esc_state != ESC_STATE_DISARMED && !bsp_dshot_service()) {
        node2_latch_emergency();
    }
    if (pending_coils != 0U && !watchdog_stop && node2_accepts_motion() && !heartbeat_lost)
        solenoid_set_mask(pending_coils);

    /* 100 Hz Navigation Telemetry Stream (0x200) */
    if (current_time - g_last_nav_time >= (1000 / ROV_NAV_TELEMETRY_FREQ_HZ)) {
        g_last_nav_time = current_time;

        rov_status_t imu_status = g_imu_ready ? bmi270_read_raw(&g_imu_dev) : ROV_ERROR;
        rov_status_t depth_status = ms5837_read_pressure_depth(&g_depth_dev, 1000.0f);
        if (imu_status == ROV_OK && !imu_state_valid(&g_imu_dev)) {
            imu_status = ROV_ERROR;
        }
        /* Validate the retained sample on busy ticks too. */
        if ((depth_status != ROV_OK && depth_status != ROV_BUSY) || !isfinite(g_depth_dev.depth_meters) ||
            g_depth_dev.depth_meters < 0.0f) {
            g_depth_dev.depth_meters = 0.0f;
            g_depth_status = ROV_DEPTH_UNAVAILABLE;
        } else if (depth_status == ROV_OK) {
            g_depth_status = ROV_DEPTH_VALID;
        }

        rov_nav_telemetry_t nav = {0};
        nav.timestamp_us = rov_timesync_get_time_us(&g_timesync, time_get_us());
        if (imu_status == ROV_OK) {
            nav.q_w = g_imu_dev.q_w;
            nav.q_x = g_imu_dev.q_x;
            nav.q_y = g_imu_dev.q_y;
            nav.q_z = g_imu_dev.q_z;
            nav.gyro_x_rad_s = g_imu_dev.gyro_x_dps * (3.14159265f / 180.0f);
            nav.gyro_y_rad_s = g_imu_dev.gyro_y_dps * (3.14159265f / 180.0f);
            nav.gyro_z_rad_s = g_imu_dev.gyro_z_dps * (3.14159265f / 180.0f);
        } else {
            nav.q_w = 1.0f;
            nav.q_x = 0.0f;
            nav.q_y = 0.0f;
            nav.q_z = 0.0f;
            nav.gyro_x_rad_s = 0.0f;
            nav.gyro_y_rad_s = 0.0f;
            nav.gyro_z_rad_s = 0.0f;
        }
        nav.depth_meters = g_depth_dev.depth_meters;
        nav.depth_status = g_depth_status;
        nav.imu_status = imu_status == ROV_OK ? g_imu_dev.status_flags : 0U;

        uint8_t tx_buf[64];
        size_t packed_len = 0;
        if (!g_can_recovery.offline &&
            rov_can_pack_nav_telemetry(&nav, tx_buf, sizeof(tx_buf), &packed_len) == ROV_OK) {
            can_send(ROV_CAN_ID_NAV_TELEMETRY, tx_buf, (uint8_t)packed_len);
        }

        led_toggle();
    }
}

#if !defined(ROV_UNIT_TEST) && !defined(X19_RND_SELECTOR)
void app_main(void) {
    node2_app_init();
    while (1) {
        node2_app_step();
    }
}
#endif
