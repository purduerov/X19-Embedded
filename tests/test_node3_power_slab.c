/**
 * @file test_node3_power_slab.c
 * @brief Host-Native SIL Test for Node 3 (Power Slab) Application Logic.
 * @organization Purdue ROV
 */

#include "app.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_sensors.h"
#include "power_sequence.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"
#include "rov_safety.h"
#include "safety_service.h"
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

/* Four 12 V converter bricks; the 5.2 V logic rail is not one of them. */
#define TEST_NUM_POWER_BRICKS 4U

static void setup(void) {
    mock_bsp_reset();
    mock_can_reset();
    mock_sensors_reset();
    mock_can_set_current_node(ROV_NODE_POWER_SLAB);
}

void test_node3_nominal_telemetry(void) {
    setup();

    /* A non-contiguous board map must keep the same telemetry order. */
    mock_bsp_set_brick_address(0U, 0x33U);
    mock_bsp_set_brick_address(2U, 0x22U);
    for (uint8_t i = 0; i < 4; i++) {
        mock_sensors_set_brick(i, 48.0f, 12.0f, 5.0f + (float)i, 38.0f, 0);
    }
    mock_bsp_set_logic_voltage_mv(5175U);
    mock_bsp_set_logic_current_a(2.25f);

    node3_app_init();

    /* Step before 50 ms (20 Hz): no packet sent */
    node3_app_step();
    assert(mock_can_get_tx_count() == 0);

    /* Advance 50 ms to trigger 20 Hz power telemetry */
    mock_bsp_advance_time_ms(50);
    node3_app_step();

    assert(mock_can_get_tx_count() == 1);
    uint8_t tx_data[64];
    uint8_t tx_len = 0;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_POWER_TELEMETRY, tx_data, &tx_len));

    rov_power_telemetry_t pwr;
    assert(rov_can_unpack_power_telemetry(tx_data, tx_len, &pwr) == ROV_OK);
    assert(pwr.tether_voltage_mv == 48000);
    assert(pwr.v5_voltage_mv == 5175);
    assert(pwr.v5_current_ma == 2250);
    for (uint8_t i = 0; i < 4; ++i) {
        assert(pwr.v12_current_ma[i] == 5000U + i * 1000U);
    }
    assert(pwr.pcb_temp_c == 380); /* 38.0 C */
    assert((pwr.status_flags & 0x0001) == 0);

    printf("[PASS] test_node3_nominal_telemetry\n");
}

void test_node3_overcurrent_fault_alert(void) {
    setup();

    /* Set brick 2 to 28A (> 25A maximum rating) */
    mock_sensors_set_brick(2, 48.0f, 12.0f, 28.0f, 45.0f, 0);

    node3_app_init();
    mock_bsp_advance_time_ms(50);
    node3_app_step();

    /* Must broadcast Priority 0 eFuse Fault Alert (0x005) */
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) >= 1);
    uint32_t alert_count = mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT);

    /* A transiently nominal reading must not clear a latched shutdown. */
    mock_sensors_set_brick(2, 48.0f, 12.0f, 5.0f, 38.0f, 0);
    mock_bsp_advance_time_ms(50);
    node3_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == alert_count);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_EFUSE_FAULT_ALERT, alert_data, &alert_len));
    assert(alert_data[0] == 0xEF);

    printf("[PASS] test_node3_overcurrent_fault_alert\n");
}

void test_node3_overtemperature_fault_alert(void) {
    setup();

    /* The brick trip threshold itself must trigger shutdown */
    mock_sensors_set_brick(1, 48.0f, 12.0f, 10.0f, ROV_BRICK_MAX_SAFE_TEMP_C, 0);

    node3_app_init();
    mock_bsp_advance_time_ms(50);
    node3_app_step();

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) >= 1);

    printf("[PASS] test_node3_overtemperature_fault_alert\n");
}

/*
 * ==========================================================================
 * Power Sequencing SIL Tests
 * ==========================================================================
 */

/*
 * Drive the sequencer to PWR_SEQ_STAGGER_ENABLE, which is where the brick
 * enable lines start being asserted.
 */
static void advance_to_stagger_enable(void) {
    mock_bsp_set_logic_voltage_mv(5001U);
    mock_bsp_set_pcb_temperature_c(25.0f);
    mock_bsp_set_lm74700_ok(true);

    power_sequence_init();

    /* INIT -> WAIT_LOGIC_STABLE */
    power_sequence_step();

    /* First sample above 5.0 V starts the stability timer. */
    power_sequence_step();

    mock_bsp_advance_time_ms(500U);

    /* WAIT_LOGIC_STABLE -> DIAGNOSTICS */
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_DIAGNOSTICS);

    /* DIAGNOSTICS -> STAGGER_ENABLE */
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_STAGGER_ENABLE);
}

/**
 * Verify cold boot stays in PWR_SEQ_WAIT_LOGIC_STABLE until the logic rail has
 * been above 5.0 V continuously for 500 ms.
 */
void test_node3_power_sequence_logic_stability(void) {
    setup();

    power_sequence_init();
    assert(power_sequence_get_state() == PWR_SEQ_INIT);

    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_WAIT_LOGIC_STABLE);

    mock_bsp_set_logic_voltage_mv(5001U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_WAIT_LOGIC_STABLE);

    /* 499 ms is not enough. */
    mock_bsp_advance_time_ms(499U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_WAIT_LOGIC_STABLE);

    /* Exactly 500 ms allows the transition. */
    mock_bsp_advance_time_ms(1U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_DIAGNOSTICS);

    printf("[PASS] test_node3_power_sequence_logic_stability\n");
}

/**
 * Verify a logic-rail drop resets the 500 ms stability timer.
 *
 * The point is that the timer measures *continuous* stability. A rail that dips
 * to the threshold and recovers must restart the count, not resume it, or a rail
 * that browns out repeatedly would eventually pass a cumulative timer and enable
 * the converters while the rail is still unstable.
 */
void test_node3_power_sequence_voltage_drop_resets_timer(void) {
    setup();

    power_sequence_init();
    power_sequence_step();

    mock_bsp_set_logic_voltage_mv(5001U);
    power_sequence_step();

    mock_bsp_advance_time_ms(300U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_WAIT_LOGIC_STABLE);

    /* Rail falls back to the threshold: the timer must reset. */
    mock_bsp_set_logic_voltage_mv(5000U);
    power_sequence_step();

    mock_bsp_set_logic_voltage_mv(5001U);
    power_sequence_step();

    /* 499 ms after the new valid sample is still insufficient. */
    mock_bsp_advance_time_ms(499U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_WAIT_LOGIC_STABLE);

    mock_bsp_advance_time_ms(1U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_DIAGNOSTICS);

    printf("[PASS] test_node3_power_sequence_voltage_drop_resets_timer\n");
}

/* Standalone sequencer tests supply the successful protection result
 * normally provided by node3_app_step after the PMBus and CAN checks. */
static void step_with_healthy_sample(void) {
    power_sequence_step();
    power_sequence_on_healthy_sample();
}

/**
 * Verify bricks enable one at a time at 50 ms intervals.
 *
 * Sequential enable is the inrush limit: four converters switched together would
 * pull the tether down far enough to trip the undervoltage lockout.
 */
void test_node3_power_sequence_brick_stagger(void) {
    setup();

    advance_to_stagger_enable();

    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    mock_bsp_advance_time_ms(49U);
    step_with_healthy_sample();
    assert(!mock_bsp_is_power_brick_enabled(0U));

    mock_bsp_advance_time_ms(1U);
    power_sequence_step();
    assert(mock_bsp_power_brick_enable_count() == 0U); /* Delay alone is insufficient. */
    power_sequence_on_healthy_sample();
    assert(mock_bsp_is_power_brick_enabled(0U));
    assert(!mock_bsp_is_power_brick_enabled(1U));

    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    assert(mock_bsp_is_power_brick_enabled(1U));
    assert(!mock_bsp_is_power_brick_enabled(2U));

    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    assert(mock_bsp_is_power_brick_enabled(2U));
    assert(!mock_bsp_is_power_brick_enabled(3U));

    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    assert(mock_bsp_is_power_brick_enabled(3U));

    assert(power_sequence_get_state() == PWR_SEQ_RUNNING);

    printf("[PASS] test_node3_power_sequence_brick_stagger\n");
}

/**
 * Verify an emergency stop latches FAULT and drops every rail.
 *
 * Two rails are enabled first so the assertion is about shutting down something
 * that was actually on, rather than about a state change alone.
 */
void test_node3_power_sequence_emergency_fault(void) {
    setup();

    advance_to_stagger_enable();

    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();

    assert(mock_bsp_is_power_brick_enabled(0U));
    assert(mock_bsp_is_power_brick_enabled(1U));

    power_sequence_emergency_stop();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);

    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    /*
     * Latched, not momentary: further steps must not bring the rails back on
     * without a reset. A fault that cleared itself would re-energise the
     * converters with no operator action.
     */
    mock_bsp_advance_time_ms(1000U);
    step_with_healthy_sample();

    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    printf("[PASS] test_node3_power_sequence_emergency_fault\n");
}

/**
 * Verify a PCB temperature above the sequencer's 50 C threshold latches FAULT.
 */
void test_node3_power_sequence_high_temp_fault(void) {
    setup();

    advance_to_stagger_enable();

    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();

    assert(mock_bsp_is_power_brick_enabled(0U));
    assert(mock_bsp_is_power_brick_enabled(1U));

    mock_bsp_set_pcb_temperature_c(60.0f);
    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();

    assert(power_sequence_get_state() == PWR_SEQ_FAULT);

    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    printf("[PASS] test_node3_power_sequence_high_temp_fault\n");
}

static void app_reach_stagger(uint32_t start_ms) {
    setup();
    mock_bsp_set_time_ms(start_ms);
    node3_app_init();
    node3_app_step();
    node3_app_step();
    mock_bsp_advance_time_ms(500U);
    node3_app_step();
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_STAGGER_ENABLE);
    assert(mock_bsp_power_brick_enable_count() == 0U);
}

/* A protection fault must latch across future ticks, even when the overcurrent clears. */
void test_node3_app_fault_latches_the_sequencer(void) {
    app_reach_stagger(0U);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(mock_bsp_is_power_brick_enabled(0U));

    /* Brick 2 to 28 A, above ROV_BRICK_MAX_CURRENT_A. */
    assert(mock_bsp_power_brick_enable_count() == 1U);
    mock_sensors_set_brick(2, 48.0f, 12.0f, 28.0f, 45.0f, 0);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();

    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    /* Never issue a second enable and then undo it in the same app step. */
    assert(mock_bsp_power_brick_enable_count() == 1U);
    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    /*
     * The overcurrent clears, and the node's own fault latch holds. The
     * sequencer must not restart the stagger sequence on its own.
     */
    mock_sensors_set_brick(2, 48.0f, 12.0f, 5.0f, 38.0f, 0);
    for (int i = 0; i < 20; i++) {
        mock_bsp_advance_time_ms(50U);
        node3_app_step();
    }

    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    for (uint8_t i = 0U; i < TEST_NUM_POWER_BRICKS; i++) {
        assert(!mock_bsp_is_power_brick_enabled(i));
    }

    printf("[PASS] test_node3_app_fault_latches_the_sequencer\n");
}

static void test_logic_dip_during_diagnostics(void) {
    setup();
    power_sequence_init();
    power_sequence_step();
    power_sequence_step();
    mock_bsp_advance_time_ms(500U);
    power_sequence_step();
    assert(power_sequence_get_state() == PWR_SEQ_DIAGNOSTICS);

    mock_bsp_set_logic_voltage_mv(5000U);
    power_sequence_step();
    mock_bsp_set_logic_voltage_mv(5200U);
    mock_bsp_advance_time_ms(50U);
    step_with_healthy_sample();
    assert(mock_bsp_power_brick_enable_count() == 0U);
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
}

static void inject_stop(void) {
    const uint8_t stop[] = {0xAAU, 0x55U};
    assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
}

static void test_stop_arriving_during_power_sample(void) {
    app_reach_stagger(0U);
    mock_bsp_on_next_pmbus_read(inject_stop);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(mock_bsp_power_brick_enable_count() == 0U);
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1U);
    uint8_t data[64], len;
    rov_power_telemetry_t power;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_POWER_TELEMETRY, data, &len));
    assert(rov_can_unpack_power_telemetry(data, len, &power) == ROV_OK);
    assert((power.status_flags & 1U) != 0U);
}

static void lose_can_bus(void) {
    mock_can_set_bus_off(true);
}

static void test_stagger_waits_for_a_fresh_sample_after_bus_off(void) {
    app_reach_stagger(0U);
    mock_bsp_on_next_pmbus_read(lose_can_bus);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(can_is_bus_off());
    assert(mock_bsp_power_brick_enable_count() == 0U);
    node3_app_step(); /* Start recovery. */
    mock_bsp_advance_time_ms(1000U);
    node3_app_step();
    assert(!can_is_bus_off());
    node3_app_step();
    assert(mock_bsp_power_brick_enable_count() == 0U);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(mock_bsp_power_brick_enable_count() == 1U);
}

static void test_stagger_rechecks_supply(void) {
    const uint32_t invalid_mv[] = {0U, 5000U, UINT16_MAX + 1U, UINT32_MAX};
    for (size_t i = 0U; i < sizeof(invalid_mv) / sizeof(invalid_mv[0]); ++i) {
        app_reach_stagger(0U);
        mock_bsp_advance_time_ms(50U);
        power_sequence_step();
        mock_bsp_set_logic_voltage_mv(invalid_mv[i]);
        power_sequence_on_healthy_sample();
        assert(mock_bsp_power_brick_enable_count() == 0U);
        assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    }
}

static void test_app_stagger_across_rollover(void) {
    app_reach_stagger(UINT32_MAX - 524U);
    for (uint8_t i = 0U; i < ROV_NUM_12V_BRICKS; ++i) {
        mock_bsp_advance_time_ms(49U);
        node3_app_step();
        assert(mock_bsp_power_brick_enable_count() == i);
        mock_bsp_advance_time_ms(1U);
        node3_app_step();
        assert(mock_bsp_power_brick_enable_count() == i + 1U);
        assert(mock_bsp_is_power_brick_enabled(i));
    }
    assert(power_sequence_get_state() == PWR_SEQ_RUNNING);
}

static void test_received_stop(void) {
    const uint32_t ids[] = {ROV_CAN_ID_EMERGENCY_BREAK, ROV_CAN_ID_EFUSE_FAULT_ALERT};
    uint8_t frames[][2] = {{0xAA, 0x55}, {0xEF, 0x01}};
    for (unsigned i = 0; i < 2; ++i) {
        app_reach_stagger(0U);
        mock_bsp_advance_time_ms(50U);
        node3_app_step();
        assert(mock_bsp_is_power_brick_enabled(0));
        mock_can_inject_rx(ids[i], frames[i], 1);
        mock_can_inject_rx(ids[i], frames[1 - i], 2);
        node3_app_step();
        assert(mock_bsp_is_power_brick_enabled(0));
        uint8_t nav[48] = {0};
        for (unsigned frame = 0; frame < MOCK_CAN_QUEUE_SIZE; ++frame)
            assert(!mock_can_inject_rx(ROV_CAN_ID_NAV_TELEMETRY, nav, sizeof(nav)));
        assert(mock_can_inject_rx(ids[i], frames[i], 2));
        node3_app_step();
        assert(!mock_bsp_is_power_brick_enabled(0));
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
        assert(power_sequence_get_state() == PWR_SEQ_FAULT);
        mock_bsp_advance_time_ms(50);
        node3_app_step();
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
    }
}

static void test_missing_monitor_or_map(void) {
    const uint8_t invalid_addresses[] = {0U, 0x40U, 0xFFU};
    for (unsigned i = 0; i < sizeof(invalid_addresses); ++i) {
        setup();
        mock_bsp_set_brick_address(1U, invalid_addresses[i]);
        node3_app_init();
        node3_app_step();
        assert(power_sequence_get_state() == PWR_SEQ_FAULT);
        assert(!mock_bsp_is_power_brick_enabled(0));
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
    }
    setup();
    node3_app_init();
    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1U);
    mock_bsp_i2c_set_fault(ROV_OK);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);

    const float bad_currents[] = {NAN, -1.0f, ROV_LOGIC_RAIL_MAX_CURRENT_A + 0.1f};
    for (unsigned i = 0; i < sizeof(bad_currents) / sizeof(bad_currents[0]); ++i) {
        setup();
        mock_bsp_set_logic_current_a(bad_currents[i]);
        node3_app_init();
        mock_bsp_advance_time_ms(50U);
        node3_app_step();
        assert(power_sequence_get_state() == PWR_SEQ_FAULT);
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
    }
}

static void test_pmbus_dropped_reads(void) {
    for (uint8_t failed = 0; failed < ROV_NUM_12V_BRICKS; ++failed) {
        app_reach_stagger(0U);
        uint8_t addr = bsp_power_brick_address(failed);
        mock_bsp_pmbus_fail_reads(addr, 1U);
        mock_bsp_advance_time_ms(50U);
        node3_app_step();
        assert(mock_bsp_power_brick_enable_count() == 1U);
        assert(power_sequence_get_state() != PWR_SEQ_FAULT);
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 0);

        mock_bsp_pmbus_fail_reads(addr, 2U);
        mock_bsp_advance_time_ms(50U);
        node3_app_step();
        assert(mock_bsp_power_brick_enable_count() == 1U);
        assert(!mock_bsp_is_power_brick_enabled(0U));
        assert(power_sequence_get_state() == PWR_SEQ_FAULT);
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);

        uint8_t data[64], len;
        rov_power_telemetry_t pwr;
        assert(mock_can_find_latest_tx(ROV_CAN_ID_POWER_TELEMETRY, data, &len));
        assert(rov_can_unpack_power_telemetry(data, len, &pwr) == ROV_OK);
        assert(pwr.tether_voltage_mv == 48000U);
        assert(pwr.v5_voltage_mv == 5200U);
        assert(pwr.v5_current_ma == 2000U);
        for (uint8_t i = 0; i < 4; ++i) {
            assert(pwr.v12_current_ma[i] == (failed == i ? 0U : 2000U));
        }
    }
}

static void test_fast_fault_alert_and_retry(void) {
    setup();
    node3_app_init();
    mock_bsp_set_pcb_temperature_c(ROV_PCB_MAX_SAFE_TEMP_C);
    mock_can_set_tx_fail(true);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(safety_is_tripped());
    assert(mock_can_get_tx_count() == 0U);
    mock_bsp_set_pcb_temperature_c(20.0f);
    mock_can_set_tx_fail(false);
    node3_app_step();
    node3_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_POWER_TELEMETRY) == 0);
}

static rov_power_telemetry_t next_power_sample(void) {
    uint8_t data[64], len;
    rov_power_telemetry_t power;
    uint32_t before = mock_can_count_tx_by_id(ROV_CAN_ID_POWER_TELEMETRY);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_POWER_TELEMETRY) == before + 1U);
    assert(mock_can_find_latest_tx(ROV_CAN_ID_POWER_TELEMETRY, data, &len));
    assert(rov_can_unpack_power_telemetry(data, len, &power) == ROV_OK);
    return power;
}

static void test_peak_temperature_and_partial_samples(void) {
    setup();
    for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; ++i) {
        mock_sensors_set_brick(i, 48.0f, 12.0f, 1.0f, -10.5f, 0);
    }
    mock_sensors_set_brick(2U, 48.0f, 12.0f, 1.0f, -4.5625f, 0);
    mock_bsp_set_pcb_temperature_c(-12.0f);
    node3_app_init();
    rov_power_telemetry_t power = next_power_sample();
    assert(power.pcb_temp_c == -45 && power.status_flags == 0U);

    /* Exclude the failed converter from both the peak and the current readings. */
    mock_bsp_pmbus_fail_reads(bsp_power_brick_address(2U), 2U);
    power = next_power_sample();
    assert(power.pcb_temp_c == -105 && power.status_flags == 1U);
    assert(power.v12_current_ma[2] == 0U && power.v12_current_ma[3] == 1000U);

    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    power = next_power_sample();
    assert(power.pcb_temp_c == 0 && power.status_flags == 1U);
    assert(power.tether_voltage_mv == 0U && power.tether_current_ma == 0U);
}

static void test_unread_stop_blocks_converter_enable(void) {
    app_reach_stagger(0U);
    const uint8_t stop[] = {0xAA, 0x55};
    assert(mock_can_inject_rx(ROV_CAN_ID_EMERGENCY_BREAK, stop, sizeof(stop)));
    mock_can_set_rx_fail(true);
    next_power_sample();
    assert(mock_bsp_power_brick_enable_count() == 0U);
    mock_can_set_rx_fail(false);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_bsp_power_brick_enable_count() == 0U);
}

static void test_individual_power_limits(void) {
    app_reach_stagger(0U);
    /* Both channels are at their power limits with current to spare.
     * These synthetic readings test the arithmetic in the application. */
    mock_sensors_set_brick(1, 48.0f, 12.5f, 24.0f, 40.0f, 0);
    mock_bsp_set_logic_voltage_mv(6250U);
    mock_bsp_set_logic_current_a(8.0f);
    rov_power_telemetry_t power = next_power_sample();
    assert(power.status_flags == 0U);
    assert(power.v12_current_ma[1] == 24000U && power.v5_current_ma == 8000U);
    assert(mock_bsp_power_brick_enable_count() == 1U);

    /* 306.25 W on one converter. Neither the 25 A nor the aggregate
     * tether limit catches this overload. Never request the next enable. */
    mock_sensors_set_brick(1, 48.0f, 12.5f, 24.5f, 40.0f, 0);
    power = next_power_sample();
    assert(power.v12_current_ma[1] == 24500U && power.status_flags == 1U);
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1U);
    assert(mock_bsp_power_brick_enable_count() == 1U);
    assert(!mock_bsp_is_power_brick_enabled(0U));

    /* 50.6 W on the separate logic rail, still below 9.6 A. */
    app_reach_stagger(0U);
    mock_bsp_set_logic_voltage_mv(5500U);
    mock_bsp_set_logic_current_a(9.2f);
    power = next_power_sample();
    assert(power.v5_voltage_mv == 5500U && power.v5_current_ma == 9200U);
    assert(power.status_flags == 1U && power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1U);
    assert(mock_bsp_power_brick_enable_count() == 0U);
}

static void test_temperature_limits(void) {
    setup();
    for (uint8_t i = 0; i < ROV_NUM_12V_BRICKS; ++i) {
        mock_sensors_set_brick(i, 48.0f, 12.0f, 1.0f, 10.0f, 0);
    }
    node3_app_init();
    mock_bsp_set_pcb_temperature_c(12.0f);
    rov_power_telemetry_t pwr = next_power_sample();
    assert(pwr.pcb_temp_c == 120);
    mock_bsp_set_pcb_temperature_c(50.0f);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    mock_bsp_set_pcb_temperature_c(12.0f);
    mock_bsp_advance_time_ms(50);
    node3_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1);
}

static void test_power_fault_during_bus_off(void) {
    app_reach_stagger(0U);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(mock_bsp_is_power_brick_enabled(0U));

    mock_can_set_bus_off(true);
    mock_bsp_set_pcb_temperature_c(60.0f);
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(!mock_bsp_is_power_brick_enabled(0U));
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 0U);

    mock_bsp_set_pcb_temperature_c(25.0f);
    mock_bsp_advance_time_ms(1000U);
    node3_app_step();
    assert(!can_is_bus_off());
    node3_app_step();
    node3_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EFUSE_FAULT_ALERT) == 1U);
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
}

static void test_dropped_safety_frame_blocks_converter_enable(void) {
    app_reach_stagger(0U);
    const uint8_t invalid[] = {0U, 0U};
    const uint8_t stop[] = {0xEF, 0x01};
    for (unsigned i = 0; i < 3U; ++i)
        assert(mock_can_inject_rx(ROV_CAN_ID_EFUSE_FAULT_ALERT, invalid, sizeof(invalid)));
    assert(!mock_can_inject_rx(ROV_CAN_ID_EFUSE_FAULT_ALERT, stop, sizeof(stop)));
    mock_bsp_advance_time_ms(50U);
    node3_app_step();
    assert(power_sequence_get_state() == PWR_SEQ_FAULT);
    assert(mock_bsp_power_brick_enable_count() == 0U);
}

int main(void) {
    test_dropped_safety_frame_blocks_converter_enable();
    test_unread_stop_blocks_converter_enable();
    test_app_stagger_across_rollover();
    test_stop_arriving_during_power_sample();
    test_stagger_waits_for_a_fresh_sample_after_bus_off();
    test_stagger_rechecks_supply();
    test_power_fault_during_bus_off();
    test_received_stop();
    test_peak_temperature_and_partial_samples();
    test_individual_power_limits();
    test_temperature_limits();
    test_missing_monitor_or_map();
    test_pmbus_dropped_reads();
    test_fast_fault_alert_and_retry();
    printf("Running Node 3 (Power Slab) SIL Unit Tests...\n");
    test_node3_nominal_telemetry();
    test_node3_overcurrent_fault_alert();
    test_node3_overtemperature_fault_alert();
    test_node3_power_sequence_logic_stability();
    test_node3_power_sequence_voltage_drop_resets_timer();
    test_node3_power_sequence_brick_stagger();
    test_node3_power_sequence_emergency_fault();
    test_node3_power_sequence_high_temp_fault();
    test_node3_app_fault_latches_the_sequencer();
    test_logic_dip_during_diagnostics();
    printf("All Node 3 SIL Tests Passed Successfully!\n");
    return 0;
}
