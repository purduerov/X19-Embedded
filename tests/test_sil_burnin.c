/**
 * @file test_sil_burnin.c
 * @brief Run all three SIL nodes and the bridge plant on a 100 Hz virtual clock.
 */

#include "harness/rov_test_main.h"
#include "harness/sil_vehicle.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include <inttypes.h>
#include <math.h>
#include <stdio.h>

typedef enum { RUNNING, CONTROL_STOPPED, BOTH_STOPPED } stop_state_t;
static uint8_t reverse_mask;
static unsigned fault_alerts;

void setUp(void) {
    reverse_mask = 0xAAU;
    fault_alerts = 0U;
    sil_vehicle_reset_all();
}

void tearDown(void) {
    printf("\nVirtual time %" PRIu32 " ms, %" PRIu32 " CAN frames\n", time_get_ms(), mock_can_get_tx_count());
}

static void send_thrust(int throttle, bool oversized) {
    rov_thruster_cmd_t cmd;
    for (unsigned i = 0; i < ROV_NUM_THRUSTERS; ++i)
        cmd.throttle[i] = (int16_t)((reverse_mask & (1U << i)) ? -throttle : throttle);
    uint8_t data[20] = {0};
    size_t len;
    TEST_ASSERT_EQUAL(ROV_OK, rov_can_pack_thruster_cmd(&cmd, data, sizeof(data), &len));
    TEST_ASSERT_EQUAL(16, len);
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    TEST_ASSERT_TRUE(can_send(ROV_CAN_ID_THRUSTER_CMD, data, oversized ? 20U : (uint8_t)len));
}

static void send_coils(uint16_t mask) {
    uint8_t data[] = {(uint8_t)mask, (uint8_t)(mask >> 8)};
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    TEST_ASSERT_TRUE(can_send(ROV_CAN_ID_SOLENOID_CMD, data, sizeof(data)));
}

/* Drain the Pi's inbox on every tick. Require each stream exactly when due
 * so a stalled node cannot hide behind another node's traffic. */
static void check_telemetry(uint32_t ms, bool power_stopped) {
    unsigned nav_count = 0, env_count = 0, power_count = 0;
    uint32_t id;
    uint8_t data[64], len;
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    while (can_receive(&id, data, &len)) {
        if (id == ROV_CAN_ID_NAV_TELEMETRY) {
            rov_nav_telemetry_t nav;
            ++nav_count;
            TEST_ASSERT_EQUAL(48, len);
            TEST_ASSERT_EQUAL(ROV_OK, rov_can_unpack_nav_telemetry(data, len, &nav));
            TEST_ASSERT_EQUAL_UINT64((uint64_t)ms * 1000U, nav.timestamp_us);
            TEST_ASSERT_EQUAL(3, nav.imu_status);
            if (ms >= 200U) {
                TEST_ASSERT_EQUAL(ROV_DEPTH_VALID, nav.depth_status);
                TEST_ASSERT_TRUE(isfinite(nav.depth_meters));
            }
        } else if (id == ROV_CAN_ID_ENV_TELEMETRY) {
            rov_env_telemetry_t env;
            ++env_count;
            TEST_ASSERT_EQUAL(20, len);
            TEST_ASSERT_EQUAL(ROV_OK, rov_can_unpack_env_telemetry(data, len, &env));
            TEST_ASSERT_EQUAL(0, env.leak_flags);
            TEST_ASSERT_TRUE(env.pressure_hpa > 1012.0f && env.pressure_hpa < 1015.0f);
        } else if (id == ROV_CAN_ID_POWER_TELEMETRY) {
            rov_power_telemetry_t power;
            ++power_count;
            TEST_ASSERT_EQUAL(20, len);
            TEST_ASSERT_EQUAL(ROV_OK, rov_can_unpack_power_telemetry(data, len, &power));
            TEST_ASSERT_EQUAL(power_stopped, power.status_flags);
            if (ms >= 1000U) {
                for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; ++i) {
                    TEST_ASSERT_EQUAL(!power_stopped, power.v12_current_ma[i] > 0);
                }
            }
        } else {
            TEST_ASSERT_EQUAL(ROV_CAN_ID_EFUSE_FAULT_ALERT, id);
            TEST_ASSERT_EQUAL(8, len);
            TEST_ASSERT_EQUAL_HEX8(0xEF, data[0]);
            TEST_ASSERT_EQUAL_HEX8(0x01, data[1]);
            ++fault_alerts;
        }
    }
    TEST_ASSERT_EQUAL(power_stopped, fault_alerts);
    TEST_ASSERT_EQUAL(1, nav_count);
    TEST_ASSERT_EQUAL(ms % 100U == 0, env_count);
    TEST_ASSERT_EQUAL(ms % 50U == 0, power_count);
}

static void tick(int offset_us, uint16_t coils, stop_state_t state) {
    uint32_t ms = time_get_ms() + 10U;
    mock_bsp_advance_time_ms(10);
    sil_vehicle_step_all();
    TEST_ASSERT_EQUAL_UINT32(ms, time_get_ms());
    TEST_ASSERT_EQUAL(state != RUNNING, mock_bsp_is_emergency_brake_tripped());
    TEST_ASSERT_EQUAL_HEX16(coils, mock_bsp_get_solenoid_mask());
    for (uint8_t i = 0; i < ROV_NUM_THRUSTERS; ++i) {
        int delta = (reverse_mask & (1U << i)) ? -offset_us : offset_us;
        TEST_ASSERT_EQUAL_UINT16(ROV_PWM_STOP_US + delta, mock_bsp_get_pwm_us(i));
        if (delta == 0)
            TEST_ASSERT_EQUAL_HEX16(0, mock_bsp_get_dshot_frame(i));
    }
    if (ms >= 1000U) {
        for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; ++i)
            TEST_ASSERT_EQUAL(state != BOTH_STOPPED, mock_bsp_is_power_brick_enabled(i));
    }
    check_telemetry(ms, state == BOTH_STOPPED);
}

static void test_burnin_neutral_100k(void) {
    for (unsigned i = 0; i < 100000U; ++i)
        tick(0, 0, RUNNING);
    TEST_ASSERT_EQUAL_UINT32(1000000, time_get_ms());
}

static void arm_at_neutral(void) {
    /* Attempt motion throughout the three second startup gate. */
    for (unsigned i = 0; i < 300U; ++i) {
        if (i % 5U == 0) {
            send_thrust(400, false);
            send_coils(1U);
        }
        tick(0, 0, RUNNING);
    }
}

static void test_burnin_ramp_alternating(void) {
    arm_at_neutral();
    /* 600 signed units/s is 6 units or 3 us per tick. Check both directions. */
    for (int i = 0; i < 10000; ++i) {
        int phase = i % 40;
        send_thrust(phase < 20 ? 400 : 0, false);
        tick(3 * (phase < 20 ? phase + 1 : 39 - phase), 0, RUNNING);
    }
}

static void test_burnin_drive_and_stop(void) {
    arm_at_neutral();
    /* One second per cycle, seven simulated hours without wall-clock waits.
     * Rotate through all ten coils. Exercise every combination of thruster
     * directions so swapped channels cannot pass by moving in lockstep. */
    const unsigned seconds = 7U * 3600U;
    for (unsigned cycle = 0; cycle < seconds; ++cycle) {
        reverse_mask = (uint8_t)cycle;
        uint16_t mask = (uint16_t)(1U << (cycle % ROV_NUM_SOLENOID_CHANNELS));
        for (int phase = 0; phase < 100; ++phase) {
            if (phase <= 50 && phase % 5 == 0)
                send_thrust(120, false);
            if (phase == 0 || phase == 25)
                send_coils(mask);
            if (phase == 20)
                send_coils(3U); /* Both coils of one valve must drop the mask. */
            if (phase == 55)
                send_thrust(120, true); /* Invalid DLC must not renew the watchdog. */

            /* Last command at tick 50. Keep motion at 250 ms, cut it at 260 ms. */
            int ramp = phase < 20 ? 3 * (phase + 1) : 60;
            bool expired = phase > 75;
            bool conflict = phase >= 20 && phase < 25;
            tick(expired ? 0 : ramp, expired || conflict ? 0 : mask, RUNNING);
        }
    }
    TEST_ASSERT_EQUAL_UINT32(3000U + seconds * 1000U, time_get_ms());

    /* Prove a stop interrupts actual motion and blocks later valid traffic. */
    send_thrust(120, false);
    send_coils(1U);
    tick(3, 1U, RUNNING);
    const uint8_t stop[] = {0xAA, 0x55};
    /* Deliver separately. Both nodes share one mock brake, so a broadcast
     * alone would let Node 3 conceal a missed stop on Node 2. */
    TEST_ASSERT_TRUE(mock_can_inject_node_rx(ROV_NODE_CONTROL_BOARD, ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
    tick(0, 0, CONTROL_STOPPED);
    send_thrust(120, false);
    send_coils(1U);
    tick(0, 0, CONTROL_STOPPED);
    TEST_ASSERT_TRUE(mock_can_inject_node_rx(ROV_NODE_POWER_SLAB, ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
    for (int i = 0; i < 100; ++i) {
        send_thrust(120, false);
        send_coils(1U);
        tick(0, 0, BOTH_STOPPED);
    }
}

ROV_TEST_MAIN() {
    UNITY_BEGIN();
    ROV_RUN_TEST(test_burnin_neutral_100k);
    ROV_RUN_TEST(test_burnin_ramp_alternating);
    ROV_RUN_TEST(test_burnin_drive_and_stop);
    return UNITY_END();
}
