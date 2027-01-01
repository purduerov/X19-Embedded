/**
 * @file test_node2_control_board.c
 * @brief Host-Native SIL Test for Node 2 (Control Board) Application Logic.
 * @organization Purdue ROV
 */

#include "app.h"
#include "dshot.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_sensors.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_timesync.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

static void setup(void) {
    mock_bsp_reset();
    mock_bsp_set_auto_advance_delay(false);
    mock_can_reset();
    mock_sensors_reset();
    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
}

static void
complete_esc_arming(void)  // this will simulate the ESC arming process by advancing time and calling node2_app_step
{
    mock_bsp_set_time_ms(3000U);
    node2_app_step();
}

void test_node2_boot_state(void) {
    setup();
    node2_app_init();

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }
    assert(mock_bsp_get_solenoid_mask() == 0);
    assert(!mock_bsp_is_emergency_brake_tripped());

    printf("[PASS] test_node2_boot_state\n");
}

void test_node2_esc_arming(void) {
    setup();
    node2_app_init();

    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = 600;
    }

    uint8_t buffer[64];
    size_t packed_len = 0;

    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    /* Thruster commands must be ignored before arming completes. */
    mock_bsp_set_time_ms(2999U);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);

    node2_app_step();

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }

    /* At exactly 3000 ms, the ESCs become active and may accept commands. */
    mock_bsp_set_time_ms(3000U);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
    node2_app_step();

    /* The accepted target should begin ramping on the next elapsed step. */
    mock_bsp_set_time_ms(3010U);
    node2_app_step();

    assert(mock_bsp_get_pwm_us(0) > ROV_PWM_STOP_US);

    printf("[PASS] test_node2_esc_arming\n");
}

void test_node2_thruster_ramping(void) {
    setup();
    node2_app_init();
    complete_esc_arming();  // simulate ESC arming completion

    /* Command Thruster 0 to +600 */
    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = (i == 0) ? 600 : 0;
    }

    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);

    /* Step 1: Receives command, time delta = 10 ms => ramps by 6 units -> equiv 1503 us */
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_pwm_us(0) == 1503);
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(6), false, false));

    /* Step across 990 ms more with continuous heartbeat (99 x 10 ms steps) */
    for (int step = 0; step < 99; step++) {
        mock_bsp_advance_time_ms(10);
        mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
        node2_app_step();
    }

    /* Total ramp: 1000 ms * 600 units/s = +600 target reached -> equiv 1800 us */
    assert(mock_bsp_get_pwm_us(0) == 1800);
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(600), false, false));

    printf("[PASS] test_node2_thruster_ramping\n");
}

void test_node2_1ms_slew_accumulator_and_reverse(void) {
    setup();
    node2_app_init();
    complete_esc_arming();

    /* Step at 1 ms resolution toward +60: 100 steps of 1 ms @ 600 units/s must reach +60 (no integer truncation stall)
     */
    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = (i == 0) ? 60 : 0;
    }
    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    for (int ms = 0; ms < 100; ms++) {
        mock_bsp_advance_time_ms(1);
        mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
        node2_app_step();
    }
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(60), false, false));

    /* Reverse through 0 to -60 over 200 ms at 1 ms steps */
    cmd.throttle[0] = -60;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);
    for (int ms = 0; ms < 200; ms++) {
        mock_bsp_advance_time_ms(1);
        mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
        node2_app_step();
    }
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(-60), false, false));

    printf("[PASS] test_node2_1ms_slew_accumulator_and_reverse\n");
}

void test_node2_heartbeat_timeout_failsafe(void) {
    setup();
    node2_app_init();
    complete_esc_arming();  // simulate ESC arming completion

    /* Ramp thruster 0 up to +60 */
    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = (i == 0) ? 60 : 0;
    }
    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    for (int step = 0; step < 10; step++) {
        mock_bsp_advance_time_ms(10);
        mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
        node2_app_step();
    }
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(60), false, false));

    /* Cease transmitting thruster commands. Advance 200 ms (< 250 ms): must stay active */
    mock_bsp_advance_time_ms(200);
    node2_app_step();
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(60), false, false));

    /* Advance another 60 ms (260 ms total > 250 ms timeout): immediate cut to 0 */
    mock_bsp_advance_time_ms(60);
    node2_app_step();
    assert(mock_bsp_get_pwm_us(0) == ROV_PWM_STOP_US);
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(DSHOT_CMD_MOTOR_STOP, false, false));

    /* Auto-recovery: resume sending 0x100 and verify smooth ramp from 0 */
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(6), false, false));

    mock_bsp_advance_time_ms(ROV_HEARTBEAT_TIMEOUT_MS + 1U);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
    node2_app_step();
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(DSHOT_CMD_MOTOR_STOP, false, false));
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_dshot_frame(0) == dshot_prepare_packet(dshot_from_signed_throttle(6), false, false));

    printf("[PASS] test_node2_heartbeat_timeout_failsafe\n");
}

void test_node2_emergency_break_cutoff(void) {
    setup();
    node2_app_init();
    complete_esc_arming();

    /* Command all thrusters to +60 */
    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = 60;
    }
    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    for (int step = 0; step < 10; step++) {
        mock_bsp_advance_time_ms(10);
        mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
        node2_app_step();
    }
    assert(mock_bsp_get_pwm_us(0) == 1530);

    /* Inject spoofed/invalid Emergency Break (wrong magic bytes) */
    uint8_t spoofed_alert[8] = {0xDE, 0xAD, 0x01, 0, 0, 0, 0, 0};
    mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, spoofed_alert, sizeof(spoofed_alert));
    mock_bsp_advance_time_ms(1);
    node2_app_step();

    /* Thrusters should remain active, emergency break not tripped */
    assert(mock_bsp_get_pwm_us(0) == 1530);
    assert(!mock_bsp_is_emergency_brake_tripped());

    /* Inject Valid Priority 0 Emergency Break (0x001) */
    uint8_t alert[8] = {0xAA, 0x55, 0x01, 0, 0, 0, 0, 0};
    mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, alert, sizeof(alert));

    mock_bsp_advance_time_ms(1);
    node2_app_step();

    /* Every thruster must immediately drop to 1500 us neutral */
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }
    assert(mock_bsp_is_emergency_brake_tripped());

    /* Further thruster commands must be ignored */
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(20);
    node2_app_step();
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }

    printf("[PASS] test_node2_emergency_break_cutoff\n");
}

void test_node2_solenoid_command(void) {
    setup();
    node2_app_init();

    rov_solenoid_cmd_t sol = {.solenoid_mask = 0x02A5};
    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_solenoid_cmd(&sol, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    /* Solenoids stay off throughout startup. */
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(1);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    /* Once ESC_STATE_ACTIVE (3000 ms) without heartbeat, solenoids must clear and stay blocked. */
    mock_bsp_set_time_ms(3000U);
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    /* Feed heartbeat via thruster command, then solenoid actuation is permitted. */
    rov_thruster_cmd_t hb = {.throttle = {0, 0, 0, 0, 0, 0, 0, 0}};
    uint8_t hb_buf[64];
    size_t hb_len = 0;
    assert(rov_can_pack_thruster_cmd(&hb, hb_buf, sizeof(hb_buf), &hb_len) == ROV_OK);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, hb_buf, (uint8_t)hb_len);
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0x02A5U);

    /* After heartbeat loss (> 250 ms), solenoids must clear and remain blocked. */
    mock_bsp_advance_time_ms(ROV_HEARTBEAT_TIMEOUT_MS + 10U);
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    /* Restore heartbeat, then trigger E-stop: solenoids must clear and remain blocked. */
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, hb_buf, (uint8_t)hb_len);
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0x02A5U);

    uint8_t estop_payload[8] = {0xAA, 0x55, 0x01, 0, 0, 0, 0, 0};
    mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, estop_payload, sizeof(estop_payload));
    mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, buffer, (uint8_t)packed_len);
    mock_bsp_advance_time_ms(10);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    printf("[PASS] test_node2_solenoid_command\n");
}

void test_node2_nav_telemetry_stream(void) {
    setup();

    /* Set synthetic IMU orientation and depth (12.5 meters in seawater) */
    imu_data_t imu_mock = {.q_w = 0.7071f,
                           .q_x = 0.0f,
                           .q_y = 0.7071f,
                           .q_z = 0.0f,
                           .gyro_x_dps = 2.86f,
                           .gyro_y_dps = -1.15f,
                           .gyro_z_dps = 5.73f,
                           .status = 3};
    mock_sensors_set_imu(&imu_mock);
    /* 12.5 meters in seawater (~1000 kg/m^3) corresponds to approx 2239 mbar absolute */
    mock_sensors_set_ms5837(2239.0f, 15.0f);

    node2_app_init();

    /* Advance time to allow the non-blocking MS5837 conversion to complete:
     * D1 conversion (~20 ms) + D2 conversion (~20 ms)
     */
    mock_bsp_advance_time_ms(10);
    node2_app_step(); /* Tick 1: starts D1 conversion (ROV_BUSY) */
    mock_bsp_advance_time_ms(20);
    node2_app_step(); /* Tick 2: finishes D1, starts D2 (ROV_BUSY) */
    mock_bsp_advance_time_ms(20);
    node2_app_step(); /* Tick 3: finishes D2, calculates depth (ROV_OK) */

    assert(mock_can_get_tx_count() >= 1);
    uint8_t tx_data[64];
    uint8_t tx_len = 0;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_NAV_TELEMETRY, tx_data, &tx_len));

    rov_nav_telemetry_t nav;
    assert(rov_can_unpack_nav_telemetry(tx_data, tx_len, &nav) == ROV_OK);
    assert(nav.q_w > 0.70f && nav.q_w < 0.71f);
    assert(nav.gyro_z_rad_s > 0.09f && nav.gyro_z_rad_s < 0.11f);
    assert(nav.depth_status == ROV_DEPTH_VALID);
    assert(nav.depth_meters > 12.0f && nav.depth_meters < 13.0f);
    assert(nav.imu_status == 3);

    /* Verify that during subsequent ROV_BUSY ticks, the depth reading does NOT drop to 0.0m! */
    mock_bsp_advance_time_ms(10);
    node2_app_step(); /* Starts new D1 conversion, returns ROV_BUSY */
    assert(mock_can_find_latest_tx(ROV_CAN_ID_NAV_TELEMETRY, tx_data, &tx_len));
    assert(rov_can_unpack_nav_telemetry(tx_data, tx_len, &nav) == ROV_OK);
    /* Depth must be preserved from previous reading (~12.5m), NOT 0.0m! */
    assert(nav.depth_status == ROV_DEPTH_VALID);
    assert(nav.depth_meters > 12.0f && nav.depth_meters < 13.0f);

    for (size_t i = 0; i < sizeof(nav.reserved); ++i) {
        assert(nav.reserved[i] == 0);
    }
    mock_sensors_set_ms5837(NAN, 15.0f);
    mock_bsp_advance_time_ms(20);
    node2_app_step();
    for (int tick = 0; tick < 2; ++tick) {
        mock_bsp_advance_time_ms(20);
        node2_app_step(); /* Invalid conversion, then ROV_BUSY */
        assert(mock_can_find_latest_tx(ROV_CAN_ID_NAV_TELEMETRY, tx_data, &tx_len));
        assert(rov_can_unpack_nav_telemetry(tx_data, tx_len, &nav) == ROV_OK);
        assert(nav.depth_status == ROV_DEPTH_UNAVAILABLE && nav.depth_meters == 0.0f);
    }

    printf("[PASS] test_node2_nav_telemetry_stream\n");
}

static rov_nav_telemetry_t read_nav_after(uint32_t elapsed_ms) {
    mock_bsp_advance_time_ms(elapsed_ms);
    uint32_t now = time_get_ms();
    node2_app_step();
    assert(time_get_ms() == now);
    uint8_t buf[64], len;
    rov_nav_telemetry_t nav;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_NAV_TELEMETRY, buf, &len));
    assert(rov_can_unpack_nav_telemetry(buf, len, &nav) == ROV_OK);
    return nav;
}

static void test_depth_at_surface_and_after_late_start(void) {
    setup();
    node2_app_init();
    assert(read_nav_after(10U).depth_status == ROV_DEPTH_PENDING);
    assert(read_nav_after(20U).depth_status == ROV_DEPTH_PENDING);
    rov_nav_telemetry_t nav = read_nav_after(20U);
    assert(nav.depth_status == ROV_DEPTH_VALID && nav.depth_meters == 0.0f);

    setup();
    mock_sensors_set_ms5837_valid(false);
    node2_app_init();
    mock_bsp_set_auto_advance_delay(true);
    nav = read_nav_after(10U);
    assert(nav.depth_status == ROV_DEPTH_UNAVAILABLE && nav.depth_meters == 0.0f);
    mock_sensors_set_ms5837(1993.915f, 15.0f);
    assert(read_nav_after(4990U).depth_status == ROV_DEPTH_UNAVAILABLE);
    for (unsigned i = 0; i < 8; ++i)
        assert(read_nav_after(10U).depth_status == ROV_DEPTH_UNAVAILABLE);
    assert(read_nav_after(20U).depth_status == ROV_DEPTH_UNAVAILABLE);
    nav = read_nav_after(20U);
    assert(nav.depth_status == ROV_DEPTH_VALID && fabsf(nav.depth_meters - 10.0f) < 0.01f);
}

void test_node2_time_sync_and_latency_response(void) {
    setup();
    node2_app_init();

    /* 1. Inject Master Time Sync Frame (0x010) */
    rov_time_sync_master_t master = {
        .master_time_us = 1726340000000000ULL, .sync_seq = 1, .flags = 0x03, .reserved = {0, 0, 0}};
    uint8_t sync_buf[64];
    size_t sync_len = 0;
    assert(rov_can_pack_time_sync_master(&master, sync_buf, sizeof(sync_buf), &sync_len) == ROV_OK);
    mock_can_inject_rx(ROV_CAN_ID_TIME_SYNC_MASTER, sync_buf, (uint8_t)sync_len);

    /* Advance 10 ms (10,000 us) to trigger step and 100 Hz Nav telemetry */
    mock_bsp_advance_time_ms(10);
    node2_app_step();

    /* Verify Navigation Telemetry contains synchronized timestamp */
    uint8_t tx_data[64];
    uint8_t tx_len = 0;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_NAV_TELEMETRY, tx_data, &tx_len));
    rov_nav_telemetry_t nav;
    assert(rov_can_unpack_nav_telemetry(tx_data, tx_len, &nav) == ROV_OK);
    assert(nav.timestamp_us >= 1726340000000000ULL);

    /* 2. Inject Delay Request Frame (0x011) to measure latency */
    rov_time_sync_req_t req = {
        .target_node_id = ROV_NODE_CONTROL_BOARD, .seq = 15, .reserved = 0, .flags = 0, .t1_us = 1726340000000500ULL};
    uint8_t req_buf[64];
    size_t req_len = 0;
    assert(rov_can_pack_time_sync_req(&req, req_buf, sizeof(req_buf), &req_len) == ROV_OK);
    mock_can_inject_rx(ROV_CAN_ID_TIME_SYNC_REQ, req_buf, (uint8_t)req_len);

    /* Advance time by 5 us for response processing */
    mock_bsp_advance_time_us(5);
    node2_app_step();

    /* Verify Node 2 transmitted Delay Response (0x012) */
    assert(mock_can_find_latest_tx(ROV_CAN_ID_TIME_SYNC_RESP, tx_data, &tx_len));
    rov_time_sync_resp_t resp;
    assert(rov_can_unpack_time_sync_resp(tx_data, tx_len, &resp) == ROV_OK);
    assert(resp.responder_node_id == ROV_NODE_CONTROL_BOARD);
    assert(resp.seq == 15);
    assert(resp.t1_us == req.t1_us);
    assert(resp.t2_us <= resp.t3_us);

    /* Verify latency calculation */
    uint64_t t4_us = 1726340000000600ULL;
    int64_t offset_us = 0;
    uint32_t rtt_us = 0;
    uint32_t one_way_delay_us = 0;
    assert(rov_timesync_calc_latency(resp.t1_us, resp.t2_us, resp.t3_us, t4_us, &offset_us, &rtt_us,
                                     &one_way_delay_us) == ROV_OK);
    assert(one_way_delay_us > 0);

    printf("[PASS] test_node2_time_sync_and_latency_response\n");
}

void test_node2_dshot_init_fails_closed(void) {
    setup();
    mock_bsp_set_dshot_init_ok(false);
    node2_app_init();

    assert(mock_bsp_is_emergency_brake_tripped());
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }

    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = 500;
    }
    uint8_t buffer[64];
    size_t packed_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &packed_len) == ROV_OK);

    mock_bsp_set_time_ms(3500U);
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, buffer, (uint8_t)packed_len);
    node2_app_step();

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }

    printf("[PASS] test_node2_dshot_init_fails_closed\n");
}

static void test_oversize_commands_cannot_feed_watchdog_or_select_a_valve(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    /* Both 20 and 8 are valid CAN FD lengths. The two commands use 16 and 2. */
    uint8_t thrust[20] = {0x58, 0x02}; /* +600 on channel 0 */
    uint8_t valve[8] = {1};
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(rov_thruster_cmd_t)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(rov_solenoid_cmd_t)));
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 1U);

    for (unsigned ms = 1; ms <= ROV_HEARTBEAT_TIMEOUT_MS; ++ms) {
        mock_bsp_advance_time_ms(1U);
        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
        node2_app_step();
    }
    assert(mock_bsp_get_pwm_us(0) > ROV_PWM_STOP_US);
    assert(mock_bsp_get_solenoid_mask() == 1U);
    mock_bsp_advance_time_ms(1U);
    node2_app_step();
    assert(mock_bsp_get_pwm_us(0) == ROV_PWM_STOP_US);
    assert(mock_bsp_get_solenoid_mask() == 0U);

    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(rov_thruster_cmd_t)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(rov_solenoid_cmd_t)));
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 1U);
    valve[0] = 4;
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);
}

static void test_heartbeat_recovery_cannot_hide_valve_release(void) {
    const uint32_t gaps[] = {250U, 251U, 260U, 500U};
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58U, 0x02U}; /* +600 */
    const uint8_t initial[sizeof(rov_solenoid_cmd_t)] = {2U};
    const uint8_t change[sizeof(rov_solenoid_cmd_t)] = {1U};
    for (unsigned wrap = 0; wrap < 2; ++wrap) {
        for (unsigned i = 0; i < sizeof(gaps) / sizeof(gaps[0]); ++i) {
            setup();
            node2_app_init();
            complete_esc_arming();
            if (wrap)
                mock_bsp_set_time_ms(UINT32_MAX - 120U);
            mock_bsp_advance_time_ms(10U);
            assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
            assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, initial, sizeof(initial)));
            node2_app_step();
            assert(mock_bsp_get_solenoid_mask() == 2U);

            /* A delayed loop sees a new heartbeat and both coil requests in
             * the same receive batch that must release the previous mask. */
            mock_bsp_advance_time_ms(gaps[i]);
            assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
            assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, initial, sizeof(initial)));
            assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, change, sizeof(change)));
            node2_app_step();
            if (gaps[i] <= ROV_HEARTBEAT_TIMEOUT_MS) {
                assert(mock_bsp_get_solenoid_mask() == 1U);
                continue;
            }
            assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US);
            assert(mock_bsp_get_solenoid_mask() == 0U);
            assert(mock_bsp_get_solenoid_history() == 2U);
            mock_bsp_advance_time_ms(10U);
            node2_app_step();
            assert(mock_bsp_get_pwm_us(0U) > ROV_PWM_STOP_US);
            assert(mock_bsp_get_solenoid_mask() == 0U);
            assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, change, sizeof(change)));
            mock_bsp_advance_time_ms(10U);
            node2_app_step();
            assert(mock_bsp_get_solenoid_mask() == 1U);
        }
    }
}

static void test_expired_heartbeat_cannot_reopen_valves_after_tick_wrap(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    uint8_t neutral[sizeof(rov_thruster_cmd_t)] = {0};
    uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1};
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, neutral, sizeof(neutral)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 1U);

    mock_bsp_advance_time_ms(ROV_HEARTBEAT_TIMEOUT_MS + 1U);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    /* The mock clock keeps advancing, but the 32-bit HAL tick repeats after 2^32 ms. */
    mock_bsp_advance_time_ms(UINT32_MAX - ROV_HEARTBEAT_TIMEOUT_MS - 1U);
    node2_app_step();
    for (unsigned i = 0; i <= ROV_HEARTBEAT_TIMEOUT_MS; ++i) {
        mock_bsp_advance_time_ms(1U);
        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, neutral, sizeof(neutral) - 1U));
        assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
        node2_app_step();
        assert(mock_bsp_get_solenoid_mask() == 0U);
    }

    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, neutral, sizeof(neutral)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 1U);
}

static void test_node2_dshot_runtime_failure_latches(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    mock_bsp_set_dshot_init_ok(false);
    node2_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());
    mock_bsp_set_dshot_init_ok(true);
    mock_bsp_advance_time_ms(3500U);
    uint8_t frame[16] = {100U};
    mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, frame, sizeof(frame));
    node2_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US);
    assert(mock_bsp_get_solenoid_mask() == 0U);
}

static void test_control_board_acceptance_filters(void) {
    setup();
    node2_app_init();
    uint8_t frame[64] = {0xAA, 0x55};
    uint32_t id;
    uint8_t len;

    /* Unrelated telemetry must not take queue space away from an emergency. */
    for (unsigned i = 0U; i < MOCK_CAN_QUEUE_SIZE * 2U; i++) {
        mock_can_set_current_node(ROV_NODE_POWER_SLAB);
        assert(can_send(ROV_CAN_ID_POWER_TELEMETRY, frame, 20U));
    }
    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, frame, 2U));
    node2_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());

    /* Exercise every 11-bit identifier, including neighbours of the allowed IDs. */
    for (uint32_t test_id = 0; test_id <= 0x7FFU; ++test_id) {
        bool expected = test_id == 1U || test_id == 5U || test_id == 0x10U || test_id == 0x11U || test_id == 0x100U ||
                        test_id == 0x110U || test_id == 0x700U || test_id == 0x701U;
        mock_can_inject_rx(test_id, frame, 2U);
        assert(can_receive(&id, frame, &len) == expected);
        if (expected)
            assert(id == test_id && len == 2U);
    }
}

static void check_queued_motion(bool bus_off, uint32_t start, unsigned ordinary, unsigned priority, uint32_t stop_id) {
    setup();
    mock_bsp_set_time_ms(start);
    node2_app_init();
    mock_bsp_advance_time_ms(bus_off ? 3000U : 2999U);
    if (bus_off)
        node2_app_step();

    /* Unrecognized signatures in the priority FIFO consume receive slots.
     * A full batch can strand the last thrust and valve requests. */
    const uint8_t other[] = {0U, 0U};
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58U, 0x02U}; /* +600 */
    const uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1U};
    for (unsigned i = 0U; i < priority; ++i)
        assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, other, sizeof(other)));
    for (unsigned i = 1U; i < ordinary; ++i)
        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    mock_can_set_bus_off(bus_off);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);

    mock_can_set_bus_off(false);
    if (stop_id) {
        const uint8_t emergency[] = {0xAA, 0x55};
        const uint8_t fault[] = {0xEF, 0x01};
        assert(mock_can_inject_rx(stop_id, stop_id == ROV_CAN_ID_EMERGENCY_BREAK ? emergency : fault, 2U));
    }
    mock_bsp_advance_time_ms(1U);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 0U);
    mock_bsp_advance_time_ms(10U);
    node2_app_step();
    assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US);
    assert(mock_bsp_is_emergency_brake_tripped() == (stop_id != 0U));

    /* Only fresh commands, after draining and without a stop, may act. */
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    mock_bsp_advance_time_ms(10U);
    node2_app_step();
    if (stop_id) {
        assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US && mock_bsp_get_solenoid_mask() == 0U);
    } else {
        assert(mock_bsp_get_pwm_us(0U) > ROV_PWM_STOP_US && mock_bsp_get_solenoid_mask() == 1U);
    }
}

static void test_inhibited_commands_cannot_survive_a_full_receive_batch(void) {
    const uint32_t stops[] = {0U, ROV_CAN_ID_EMERGENCY_BREAK, ROV_CAN_ID_EFUSE_FAULT_ALERT};
    for (unsigned n = 1U; n <= MOCK_CAN_QUEUE_SIZE; ++n) {
        for (unsigned high = 0U; high <= 3U; ++high) {
            for (unsigned s = 0U; s < sizeof(stops) / sizeof(stops[0]); ++s) {
                check_queued_motion(false, 0U, n, high, stops[s]);
                check_queued_motion(true, 0U, n, high, stops[s]);
                check_queued_motion(false, UINT32_MAX - 2999U, n, high, stops[s]);
                check_queued_motion(true, UINT32_MAX - 2999U, n, high, stops[s]);
            }
        }
    }
}

static void test_valve_writes_wait_for_the_receive_batch(void) {
    /* The final mask cannot reveal a short pulse on a superseded coil. */
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58, 0x02};
    const uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1U};
    const struct {
        uint8_t last_mask;
        uint8_t length;
        bool read_fault;
        bool dshot_fault;
        uint16_t expected;
    } cases[] = {
        {0U, 2U, false, false, 0U}, /* Release */
        {1U, 2U, false, false, 1U}, /* Held */
        {2U, 2U, false, false, 2U}, /* Opposite coil */
        {3U, 2U, false, false, 0U}, /* Conflicting pair */
        {2U, 1U, false, false, 0U}, /* Truncated */
        {2U, 2U, true, false, 0U},  /* Third read fails */
        {2U, 2U, false, true, 0U},  /* DShot service fails */
    };
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); ++i) {
        setup();
        node2_app_init();
        complete_esc_arming();
        const uint8_t last[sizeof(rov_solenoid_cmd_t)] = {cases[i].last_mask};
        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
        assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
        assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, last, cases[i].length));
        if (cases[i].read_fault)
            mock_can_fail_rx_after(2U);
        mock_bsp_set_dshot_init_ok(!cases[i].dshot_fault);
        mock_bsp_advance_time_ms(10U);
        node2_app_step();
        assert(mock_bsp_get_solenoid_mask() == cases[i].expected);
        assert(mock_bsp_get_solenoid_history() == cases[i].expected);
        assert(mock_bsp_is_emergency_brake_tripped() == cases[i].dshot_fault);
        if (cases[i].read_fault || cases[i].dshot_fault) {
            assert(mock_bsp_get_pwm_us(0) == ROV_PWM_STOP_US);
            mock_can_set_rx_fail(false);
            mock_bsp_set_dshot_init_ok(true);
            mock_bsp_advance_time_ms(10U);
            node2_app_step();
            assert(mock_bsp_get_solenoid_history() == 0U);
        }
    }
}

static void test_full_receive_budget_cannot_hide_a_release(void) {
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58, 0x02};
    const uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1U};
    const uint8_t zero[sizeof(thrust)] = {0};
    for (unsigned priority = 0; priority <= 3U; ++priority) {
        for (unsigned normal = 28U; normal <= MOCK_CAN_QUEUE_SIZE; ++normal) {
            for (unsigned release = 0; release <= 1U; ++release) {
                setup();
                node2_app_init();
                complete_esc_arming();
                for (unsigned i = 0; i < priority; ++i)
                    assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, zero, 2U));
                assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
                assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
                for (unsigned i = 4; i < normal; ++i)
                    assert(mock_can_inject_rx(ROV_CAN_ID_BOOTLOADER_DATA, zero, 8U));
                assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, release ? zero : thrust, sizeof(thrust)));
                assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, release ? zero : valve, sizeof(valve)));

                /* An empty read inside the 32-poll budget distinguishes
                 * a complete batch from one with a possible pending stop. */
                bool allowed = !release && normal + priority < 32U;
                for (unsigned tick = 0; tick < 2; ++tick) {
                    mock_bsp_advance_time_ms(10U);
                    node2_app_step();
                    assert(mock_bsp_get_pwm_us(0) == ROV_PWM_STOP_US + (allowed ? 3U * (tick + 1U) : 0U));
                    assert(mock_bsp_get_solenoid_mask() == (allowed ? 1U : 0U));
                    assert(mock_bsp_get_solenoid_history() == (allowed ? 1U : 0U));
                }
                assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
                assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
                mock_bsp_advance_time_ms(10U);
                node2_app_step();
                assert(mock_bsp_get_pwm_us(0) > ROV_PWM_STOP_US);
                assert(mock_bsp_get_solenoid_mask() == 1U);
            }
        }
    }
}

static void test_receive_failure_clears_motion_and_discards_backlog(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58, 0x02};
    const uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1U};
    for (unsigned attempt = 0; attempt < 2U; ++attempt) {
        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
        assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
        mock_bsp_advance_time_ms(10U);
        node2_app_step();
        assert(mock_bsp_get_pwm_us(0U) > ROV_PWM_STOP_US && mock_bsp_get_solenoid_mask() == 1U);

        assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
        assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
        if (attempt) {
            const uint8_t stop[] = {0xAA, 0x55};
            assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
        }
        mock_can_set_rx_fail(true);
        mock_bsp_advance_time_ms(10U);
        node2_app_step();
        assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US && mock_bsp_get_solenoid_mask() == 0U);
        assert(!mock_bsp_is_emergency_brake_tripped());
        mock_can_set_rx_fail(false);
        mock_bsp_advance_time_ms(10U);
        node2_app_step();
        assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US && mock_bsp_get_solenoid_mask() == 0U);
        assert(mock_bsp_is_emergency_brake_tripped() == (attempt != 0U));
    }
}

static void test_stop_has_space_even_when_the_command_fifo_is_full(void) {
    const uint32_t ids[] = {ROV_CAN_ID_EMERGENCY_BREAK, ROV_CAN_ID_EFUSE_FAULT_ALERT};
    const uint8_t stops[][2] = {{0xAA, 0x55}, {0xEF, 0x01}};
    for (unsigned n = 0; n < 2; ++n) {
        setup();
        node2_app_init();
        complete_esc_arming();
        rov_thruster_cmd_t cmd = {.throttle = {600}};
        uint8_t command[64];
        size_t length;
        assert(rov_can_pack_thruster_cmd(&cmd, command, sizeof(command), &length) == ROV_OK);
        for (unsigned i = 0; i < MOCK_CAN_QUEUE_SIZE; ++i)
            assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, command, (uint8_t)length));
        assert(!mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, command, (uint8_t)length));
        assert(mock_can_inject_rx(ids[n], stops[n], 2));
        node2_app_step();
        assert(mock_bsp_is_emergency_brake_tripped());
        assert(mock_bsp_get_solenoid_mask() == 0U);
        assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US);
    }
}

static void test_dropped_release_invalidates_the_batch(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    mock_can_use_fdcan_depth();
    const uint8_t thrust[sizeof(rov_thruster_cmd_t)] = {0x58U, 0x02U};
    const uint8_t valve[sizeof(rov_solenoid_cmd_t)] = {1U};
    const uint8_t release[sizeof(rov_solenoid_cmd_t)] = {0U};
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
    assert(!mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, release, sizeof(release)));
    mock_bsp_advance_time_ms(10U);
    node2_app_step();
    assert(mock_bsp_get_solenoid_history() == 0U);
    assert(mock_bsp_get_pwm_us(0U) == ROV_PWM_STOP_US);
    assert(!mock_bsp_is_emergency_brake_tripped());

    /* A clean drain, then a new heartbeat and command, can resume operation. */
    node2_app_step();
    assert(mock_can_inject_rx(ROV_CAN_ID_THRUSTER_CMD, thrust, sizeof(thrust)));
    assert(mock_can_inject_rx(ROV_CAN_ID_SOLENOID_CMD, valve, sizeof(valve)));
    mock_bsp_advance_time_ms(10U);
    node2_app_step();
    assert(mock_bsp_get_solenoid_mask() == 1U);
    assert(mock_bsp_get_pwm_us(0U) > ROV_PWM_STOP_US);
}

static void test_dropped_safety_frame_latches(void) {
    setup();
    node2_app_init();
    complete_esc_arming();
    const uint8_t invalid[] = {0U, 0U};
    const uint8_t stop[] = {0xAA, 0x55};
    for (unsigned i = 0; i < 3U; ++i)
        assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, invalid, sizeof(invalid)));
    assert(!mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
    node2_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());
    node2_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());
}

int main(void) {
    test_dropped_release_invalidates_the_batch();
    test_dropped_safety_frame_latches();
    test_full_receive_budget_cannot_hide_a_release();
    test_valve_writes_wait_for_the_receive_batch();
    test_receive_failure_clears_motion_and_discards_backlog();
    test_inhibited_commands_cannot_survive_a_full_receive_batch();
    test_stop_has_space_even_when_the_command_fifo_is_full();
    test_control_board_acceptance_filters();
    printf("Running Node 2 (Control Board) SIL Unit Tests...\n");
    test_node2_boot_state();
    test_node2_dshot_init_fails_closed();
    test_node2_dshot_runtime_failure_latches();
    test_node2_esc_arming();
    test_node2_thruster_ramping();
    test_node2_1ms_slew_accumulator_and_reverse();
    test_node2_heartbeat_timeout_failsafe();
    test_oversize_commands_cannot_feed_watchdog_or_select_a_valve();
    test_heartbeat_recovery_cannot_hide_valve_release();
    test_expired_heartbeat_cannot_reopen_valves_after_tick_wrap();
    test_node2_emergency_break_cutoff();
    test_node2_solenoid_command();
    test_node2_nav_telemetry_stream();
    test_depth_at_surface_and_after_late_start();
    test_node2_time_sync_and_latency_response();
    printf("All Node 2 SIL Tests Passed Successfully!\n");
    return 0;
}
