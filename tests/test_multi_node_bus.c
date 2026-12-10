/**
 * @file test_multi_node_bus.c
 * @brief Multi-Node System SIL Simulation on In-Memory CAN FD Bus.
 * @organization Purdue ROV
 */

#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_sensors.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>

/* Forward declarations from each subsystem node application */
extern void node1_app_init(void);
extern void node1_app_step(void);

extern void node2_app_init(void);
extern void node2_app_step(void);

extern void node3_app_init(void);
extern void node3_app_step(void);

void test_full_system_simulation(void) {
    mock_bsp_reset();
    mock_bsp_set_auto_advance_delay(false);
    mock_can_reset();
    mock_sensors_reset();

    /* 1. Initialize Subsea Vehicle Nodes */
    mock_can_set_current_node(ROV_NODE_PI_SHIELD);
    node1_app_init();

    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    node2_app_init();

    mock_can_set_current_node(ROV_NODE_POWER_SLAB);
    node3_app_init();

    /* Complete Node 2's mandatory ESC neutral arming period */
    mock_bsp_set_time_ms(3000U);
    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    node2_app_step();

    /* Drain initial boot telemetry frames prior to mission start */
    uint32_t dummy_id;
    uint8_t dummy_data[64];
    uint8_t dummy_len;
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    while (can_receive(&dummy_id, dummy_data, &dummy_len)) {
    }

    /* 2. Pilot / Pi Core sends Thruster Command (0x100) commanding +400 throttle and Time Sync Master (0x010) */
    rov_thruster_cmd_t cmd;
    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        cmd.throttle[i] = 400;
    }
    uint8_t tx_buf[64];
    size_t tx_len = 0;
    assert(rov_can_pack_thruster_cmd(&cmd, tx_buf, sizeof(tx_buf), &tx_len) == ROV_OK);

    rov_time_sync_master_t master_sync = {
        .master_time_us = 1726340000000000ULL, .sync_seq = 1, .flags = 0x01, .reserved = {0, 0, 0}};
    uint8_t sync_buf[64];
    size_t sync_len = 0;
    assert(rov_can_pack_time_sync_master(&master_sync, sync_buf, sizeof(sync_buf), &sync_len) == ROV_OK);

    /* 3. Execute 5 mission simulation cycles (10 ms each = 50 ms total) */
    for (int cycle = 0; cycle < 5; cycle++) {
        mock_bsp_advance_time_ms(10);

        /* Pilot transmits 0x100 and periodic 0x010 on CAN bus */
        mock_can_set_current_node(ROV_NODE_PI_CORE);
        can_send(ROV_CAN_ID_THRUSTER_CMD, tx_buf, (uint8_t)tx_len);
        if (cycle == 0) {
            can_send(ROV_CAN_ID_TIME_SYNC_MASTER, sync_buf, (uint8_t)sync_len);
        }

        /* Step Node 2 (Control Board): receives 0x100 and 0x010, ramps PWMs, streams 100 Hz Nav (0x200) */
        mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
        node2_app_step();

        /* Step Node 1 (Pi Shield): evaluates leak state */
        mock_can_set_current_node(ROV_NODE_PI_SHIELD);
        node1_app_step();

        /* Step Node 3 (Power Slab): evaluates power */
        mock_can_set_current_node(ROV_NODE_POWER_SLAB);
        node3_app_step();
    }

    /* Verify Node 2 ramped: 50 ms * 600 units/s = +30 throttle -> equiv 1500 + 15 = 1515 us */
    assert(mock_bsp_get_pwm_us(0) == 1515);
    assert(mock_bsp_get_pwm_us(7) == 1515);

    /* Verify Pi Core received 0x200 Navigation Telemetry from Node 2 with synchronized timestamp */
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    uint32_t rx_id = 0;
    uint8_t rx_data[64];
    uint8_t rx_len = 0;
    bool found_nav = false;
    while (can_receive(&rx_id, rx_data, &rx_len)) {
        if (rx_id == ROV_CAN_ID_NAV_TELEMETRY) {
            found_nav = true;
            rov_nav_telemetry_t nav;
            assert(rov_can_unpack_nav_telemetry(rx_data, rx_len, &nav) == ROV_OK);
            assert(nav.imu_status == 3);
            assert(nav.timestamp_us >= 1726340000000000ULL);
        }
    }
    assert(found_nav);

    /* 4. EMERGENCY LEAK INGRESS EVENT: Ingress detected on Node 1 */
    mock_bsp_set_leak_probe(0, true);
    mock_bsp_advance_time_ms(100);

    /* Step Node 1: detects leak, fires Priority 0 Emergency Break (0x001) */
    mock_can_set_current_node(ROV_NODE_PI_SHIELD);
    node1_app_step();

    /* Step Node 2: receives 0x001 from CAN bus, cuts all thrusters to neutral 1500 us */
    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    node2_app_step();

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }
    assert(mock_bsp_is_emergency_brake_tripped());

    /* 5. Pilot attempts further thruster commands -> must be blocked */
    mock_can_set_current_node(ROV_NODE_PI_CORE);
    can_send(ROV_CAN_ID_THRUSTER_CMD, tx_buf, (uint8_t)tx_len);

    mock_can_set_current_node(ROV_NODE_CONTROL_BOARD);
    mock_bsp_advance_time_ms(20);
    node2_app_step();

    for (int i = 0; i < ROV_NUM_THRUSTERS; i++) {
        assert(mock_bsp_get_pwm_us((uint8_t)i) == ROV_PWM_STOP_US);
    }

    printf("[PASS] test_full_system_simulation\n");
}

int main(void) {
    printf("Running Multi-Node Full Vehicle SIL System Tests...\n");
    test_full_system_simulation();
    printf("All Multi-Node System Tests Passed Successfully!\n");
    return 0;
}
