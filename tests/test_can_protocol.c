#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include <assert.h>
#include <stddef.h>
#include <stdio.h>
#include <string.h>

/* In Release builds, assert() is stripped by -DNDEBUG.
 * Variables only read inside assert() become unused.
 * Use (void)var after each test block to silence -Wunused-but-set-variable. */

void test_thruster_cmd_pack_unpack(void) {
    rov_thruster_cmd_t original;
    for (int i = 0; i < 8; i++) {
        original.throttle[i] = (int16_t)(-1000 + (i * 250));
    }

    uint8_t buffer[64];
    size_t len = 0;
    rov_status_t status = rov_can_pack_thruster_cmd(&original, buffer, sizeof(buffer), &len);
    assert(status == ROV_OK);
    assert(len == sizeof(rov_thruster_cmd_t));

    rov_thruster_cmd_t decoded;
    status = rov_can_unpack_thruster_cmd(buffer, len, &decoded);
    assert(status == ROV_OK);

    for (int i = 0; i < 8; i++) {
        assert(decoded.throttle[i] == original.throttle[i]);
    }
    (void)status;
    (void)len;
    (void)decoded;
    printf("[PASS] test_thruster_cmd_pack_unpack\n");
}

void test_nav_telemetry_pack_unpack(void) {
    rov_nav_telemetry_t original = {.timestamp_us = 1726340000123456ULL,
                                    .q_w = 0.7071f,
                                    .q_x = 0.0f,
                                    .q_y = 0.7071f,
                                    .q_z = 0.0f,
                                    .gyro_x_rad_s = 0.05f,
                                    .gyro_y_rad_s = -0.12f,
                                    .gyro_z_rad_s = 0.01f,
                                    .depth_meters = 12.45f,
                                    .imu_status = 3,
                                    .depth_status = ROV_DEPTH_VALID};

    uint8_t buffer[64];
    size_t len = 0;
    rov_status_t status = rov_can_pack_nav_telemetry(&original, buffer, sizeof(buffer), &len);
    assert(status == ROV_OK);
    assert(len == sizeof(rov_nav_telemetry_t));
    assert(len == 48);

    rov_nav_telemetry_t decoded;
    status = rov_can_unpack_nav_telemetry(buffer, len, &decoded);
    assert(status == ROV_OK);
    assert(decoded.timestamp_us == original.timestamp_us);
    assert(decoded.depth_meters == original.depth_meters);
    assert(decoded.imu_status == 3);
    assert(buffer[41] == 1U && decoded.depth_status == ROV_DEPTH_VALID);
    (void)status;
    (void)len;
    (void)decoded;
    printf("[PASS] test_nav_telemetry_pack_unpack\n");
}

void test_time_sync_pack_unpack(void) {
    /* 1. Master Time Sync frame (0x010) */
    rov_time_sync_master_t master_orig = {
        .master_time_us = 1726345000000000ULL, .sync_seq = 42, .flags = 0x03, .reserved = {0, 0, 0}};
    uint8_t buffer[64];
    size_t len = 0;
    assert(rov_can_pack_time_sync_master(&master_orig, buffer, sizeof(buffer), &len) == ROV_OK);
    assert(len == sizeof(rov_time_sync_master_t));
    assert(len == 16);

    rov_time_sync_master_t master_dec;
    assert(rov_can_unpack_time_sync_master(buffer, len, &master_dec) == ROV_OK);
    assert(master_dec.master_time_us == master_orig.master_time_us);
    assert(master_dec.sync_seq == 42);
    assert(master_dec.flags == 0x03);

    /* 2. Time Sync Delay Request frame (0x011) */
    rov_time_sync_req_t req_orig = {
        .target_node_id = ROV_NODE_CONTROL_BOARD, .seq = 7, .reserved = 0, .flags = 1, .t1_us = 1726345000000100ULL};
    assert(rov_can_pack_time_sync_req(&req_orig, buffer, sizeof(buffer), &len) == ROV_OK);
    assert(len == sizeof(rov_time_sync_req_t));
    assert(len == 16);

    rov_time_sync_req_t req_dec;
    assert(rov_can_unpack_time_sync_req(buffer, len, &req_dec) == ROV_OK);
    assert(req_dec.target_node_id == ROV_NODE_CONTROL_BOARD);
    assert(req_dec.seq == 7);
    assert(req_dec.t1_us == req_orig.t1_us);

    /* 3. Time Sync Delay Response frame (0x012) */
    rov_time_sync_resp_t resp_orig = {.responder_node_id = ROV_NODE_CONTROL_BOARD,
                                      .seq = 7,
                                      .reserved = 0,
                                      .status = 1,
                                      .t1_us = 1726345000000100ULL,
                                      .t2_us = 1726345000000145ULL,
                                      .t3_us = 1726345000000155ULL};
    assert(rov_can_pack_time_sync_resp(&resp_orig, buffer, sizeof(buffer), &len) == ROV_OK);
    assert(len == sizeof(rov_time_sync_resp_t));
    assert(len == 32);

    rov_time_sync_resp_t resp_dec;
    assert(rov_can_unpack_time_sync_resp(buffer, len, &resp_dec) == ROV_OK);
    assert(resp_dec.responder_node_id == ROV_NODE_CONTROL_BOARD);
    assert(resp_dec.seq == 7);
    assert(resp_dec.t1_us == resp_orig.t1_us);
    assert(resp_dec.t2_us == resp_orig.t2_us);
    assert(resp_dec.t3_us == resp_orig.t3_us);

    printf("[PASS] test_time_sync_pack_unpack\n");
}

void test_env_telemetry_pack_unpack(void) {
    _Static_assert(_Alignof(rov_env_telemetry_t) >= _Alignof(uint16_t), "struct alignment");
    _Static_assert(offsetof(rov_env_telemetry_t, rail_voltage_mv) % _Alignof(uint16_t) == 0U, "voltage alignment");
    _Static_assert(offsetof(rov_env_telemetry_t, rail_current_ma) % _Alignof(uint16_t) == 0U, "current alignment");
    rov_env_telemetry_t original = {.pressure_hpa = 1013.25f,
                                    .humidity_pct = 45.5f,
                                    .temperature_c = 22.1f,
                                    .leak_flags = 5,
                                    .vacuum_state = ROV_VAC_TESTING,
                                    .reserved = {0xFF, 0xFF},
                                    .rail_voltage_mv = 5210u,
                                    .rail_current_ma = 1350u};

    uint8_t buffer[64];
    size_t len = 0;
    rov_status_t status = rov_can_pack_env_telemetry(&original, buffer, sizeof(buffer), &len);
    assert(status == ROV_OK);
    assert(len == sizeof(rov_env_telemetry_t));
    assert(len == 20);
    const uint8_t expected[] = {5, 0x5A, 0x14, 0x46, 0x05, 2, 0, 0};
    assert(memcmp(&buffer[12], expected, sizeof(expected)) == 0);

    rov_env_telemetry_t decoded;
    status = rov_can_unpack_env_telemetry(buffer, len, &decoded);
    assert(status == ROV_OK);
    assert(decoded.pressure_hpa == original.pressure_hpa);
    assert(decoded.humidity_pct == original.humidity_pct);
    assert(decoded.temperature_c == original.temperature_c);
    assert(decoded.leak_flags == original.leak_flags);
    assert(decoded.vacuum_state == original.vacuum_state);
    assert(decoded.rail_voltage_mv == original.rail_voltage_mv);
    assert(decoded.rail_current_ma == original.rail_current_ma);
    (void)status;
    (void)len;
    (void)decoded;
    printf("[PASS] test_env_telemetry_pack_unpack\n");
}

void test_power_telemetry_pack_unpack(void) {
    rov_power_telemetry_t original = {.tether_voltage_mv = 48000,
                                      .tether_current_ma = 1500,
                                      .v5_voltage_mv = 5200,
                                      .v5_current_ma = 500,
                                      .v12_current_ma = {100, 200, 300, 400},
                                      .pcb_temp_c = 450,
                                      .status_flags = 0x01};

    uint8_t buffer[64];
    size_t len = 0;
    rov_status_t status = rov_can_pack_power_telemetry(&original, buffer, sizeof(buffer), &len);
    assert(status == ROV_OK);
    assert(len == sizeof(rov_power_telemetry_t));

    rov_power_telemetry_t decoded;
    status = rov_can_unpack_power_telemetry(buffer, len, &decoded);
    assert(status == ROV_OK);
    assert(decoded.tether_voltage_mv == original.tether_voltage_mv);
    assert(decoded.tether_current_ma == original.tether_current_ma);
    assert(decoded.v5_voltage_mv == original.v5_voltage_mv);
    assert(decoded.v5_current_ma == original.v5_current_ma);
    for (int i = 0; i < 4; i++) {
        assert(decoded.v12_current_ma[i] == original.v12_current_ma[i]);
    }
    assert(decoded.pcb_temp_c == original.pcb_temp_c);
    assert(decoded.status_flags == original.status_flags);
    (void)status;
    (void)len;
    (void)decoded;
    printf("[PASS] test_power_telemetry_pack_unpack\n");
}

void test_invalid_arguments(void) {
    uint8_t buffer[10];
    rov_thruster_cmd_t cmd = {0};
    size_t len = sizeof(buffer);

    assert(rov_can_pack_thruster_cmd(NULL, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(len == 0);
    assert(rov_can_unpack_thruster_cmd(buffer, 5, &cmd) == ROV_ERR_INVALID_ARG);
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), NULL) == ROV_ERR_INVALID_ARG);
    assert(rov_can_pack_thruster_cmd(&cmd, NULL, sizeof(cmd), &len) == ROV_ERR_INVALID_ARG);
    len = sizeof(buffer);

    /* Negative test cases: Buffer capacity too small */
    assert(rov_can_pack_thruster_cmd(&cmd, buffer, 5, &len) == ROV_ERR_INVALID_ARG);
    assert(len == 0);

    rov_solenoid_cmd_t sol = {0};
    len = sizeof(buffer);
    assert(rov_can_pack_solenoid_cmd(&sol, buffer, 1, &len) == ROV_ERR_INVALID_ARG);
    assert(len == 0);
    assert(rov_can_pack_solenoid_cmd(&sol, NULL, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(rov_can_pack_solenoid_cmd(NULL, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(rov_can_pack_solenoid_cmd(&sol, buffer, sizeof(buffer), NULL) == ROV_ERR_INVALID_ARG);

    /* Zero-initialised: the pack functions take a `const` pointer, so reading
       through one to an uninitialised object is undefined behaviour even when
       the buffer-size check returns before the memcpy. Clang's
       -Wuninitialized-const-pointer (fatal under -Werror) rejects it; gcc does
       not warn, which is why this only ever broke clang builds. */
    rov_nav_telemetry_t nav = {0};
    assert(rov_can_pack_nav_telemetry(&nav, buffer, 5, &len) == ROV_ERR_INVALID_ARG);

    rov_env_telemetry_t env = {0};
    assert(rov_can_pack_env_telemetry(&env, buffer, 5, &len) == ROV_ERR_INVALID_ARG);
    assert(rov_can_unpack_env_telemetry(buffer, 5, &env) == ROV_ERR_INVALID_ARG);
    /* A 13-byte frame is the old layout and must be rejected, not truncated. */
    assert(rov_can_unpack_env_telemetry(buffer, 13, &env) == ROV_ERR_INVALID_ARG);
    assert(rov_can_unpack_env_telemetry(NULL, sizeof(buffer), &env) == ROV_ERR_INVALID_ARG);
    assert(rov_can_unpack_env_telemetry(buffer, sizeof(buffer), NULL) == ROV_ERR_INVALID_ARG);

    rov_power_telemetry_t power;
    assert(rov_can_pack_power_telemetry(NULL, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(rov_can_unpack_power_telemetry(buffer, 5, &power) == ROV_ERR_INVALID_ARG);
    assert(rov_can_pack_power_telemetry(&power, buffer, 5, &len) == ROV_ERR_INVALID_ARG);
    assert(rov_can_unpack_power_telemetry(NULL, sizeof(buffer), &power) == ROV_ERR_INVALID_ARG);

    (void)buffer;
    (void)cmd;
    (void)len;
    (void)nav;
    (void)env;
    (void)power;
    printf("[PASS] test_invalid_arguments\n");
}

static void test_command_lengths(void) {
    /* A valid prefix is insufficient for a motion command. Check every
     * payload size the transport can hand to the decoder. */
    uint8_t raw[64] = {1};
    for (size_t len = 0; len <= sizeof(raw); ++len) {
        rov_thruster_cmd_t thrust = {.throttle = {500}};
        rov_solenoid_cmd_t sol = {.solenoid_mask = 2};
        bool allow_thrust = len == sizeof(thrust);
        bool allow_solenoid = len == sizeof(sol);
        assert(rov_can_unpack_thruster_cmd(raw, len, &thrust) == (allow_thrust ? ROV_OK : ROV_ERR_INVALID_ARG));
        assert(rov_can_unpack_solenoid_cmd(raw, len, &sol) == (allow_solenoid ? ROV_OK : ROV_ERR_INVALID_ARG));
        assert(thrust.throttle[0] == (allow_thrust ? 1 : 0));
        assert(sol.solenoid_mask == (allow_solenoid ? 1 : 0));
    }
    printf("[PASS] test_command_lengths\n");
}

static void test_throttle_bounds(void) {
    static const int16_t invalid[] = {INT16_MIN, ROV_THROTTLE_MIN - 1, ROV_THROTTLE_MAX + 1, INT16_MAX};
    uint8_t buffer[sizeof(rov_thruster_cmd_t)];
    for (size_t channel = 0; channel < ROV_NUM_THRUSTERS; ++channel) {
        for (size_t i = 0; i < sizeof(invalid) / sizeof(invalid[0]); ++i) {
            rov_thruster_cmd_t cmd = {.throttle = {100, -100}};
            cmd.throttle[channel] = invalid[i];
            size_t len = sizeof(buffer);
            memset(buffer, 0xA5, sizeof(buffer));
            assert(rov_can_pack_thruster_cmd(&cmd, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
            assert(len == 0);
            for (size_t b = 0; b < sizeof(buffer); ++b)
                assert(buffer[b] == 0xA5);

            /* A malformed peer can still put these bytes on the wire. */
            memcpy(buffer, &cmd, sizeof(cmd));
            rov_thruster_cmd_t decoded = cmd;
            assert(rov_can_unpack_thruster_cmd(buffer, sizeof(buffer), &decoded) == ROV_ERR_INVALID_ARG);
            for (size_t c = 0; c < ROV_NUM_THRUSTERS; ++c)
                assert(decoded.throttle[c] == 0);
        }
    }
    printf("[PASS] test_throttle_bounds\n");
}

void test_solenoid_cmd_pack_unpack(void) {
    rov_solenoid_cmd_t original = {.solenoid_mask = 0x0255};
    uint8_t buffer[64];
    size_t len = 0;
    assert(rov_can_pack_solenoid_cmd(&original, buffer, sizeof(buffer), &len) == ROV_OK);
    assert(len == sizeof(rov_solenoid_cmd_t));

    rov_solenoid_cmd_t decoded;
    assert(rov_can_unpack_solenoid_cmd(buffer, len, &decoded) == ROV_OK);
    assert(decoded.solenoid_mask == 0x0255);

    /* Never send reserved bits. Keep legacy receive masking for captured frames. */
    original.solenoid_mask = 0xFC01;
    assert(rov_can_pack_solenoid_cmd(&original, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(len == 0 && buffer[0] == 0x55 && buffer[1] == 0x02);
    uint8_t reserved[] = {0x01, 0xFC};
    assert(rov_can_unpack_solenoid_cmd(reserved, sizeof(reserved), &decoded) == ROV_OK);
    assert(decoded.solenoid_mask == 0x0001);

    /* The two coils for a valve are mutually exclusive at the protocol boundary. */
    original.solenoid_mask = 0x0003;
    len = sizeof(buffer);
    assert(rov_can_pack_solenoid_cmd(&original, buffer, sizeof(buffer), &len) == ROV_ERR_INVALID_ARG);
    assert(len == 0 && buffer[0] == 0x55 && buffer[1] == 0x02);
    uint8_t conflict[] = {0x03, 0x00};
    assert(rov_can_unpack_solenoid_cmd(conflict, sizeof(conflict), &decoded) == ROV_ERR_INVALID_ARG);
    assert(decoded.solenoid_mask == 0);

    (void)len;
    (void)decoded;
    (void)original;
    printf("[PASS] test_solenoid_cmd_pack_unpack\n");
}

int main(void) {
    printf("Running CAN Protocol Unit Tests...\n");
    test_thruster_cmd_pack_unpack();
    test_solenoid_cmd_pack_unpack();
    test_nav_telemetry_pack_unpack();
    test_time_sync_pack_unpack();
    test_env_telemetry_pack_unpack();
    test_power_telemetry_pack_unpack();
    test_invalid_arguments();
    test_command_lengths();
    test_throttle_bounds();
    printf("All CAN Protocol Tests Passed Successfully!\n");
    return 0;
}
