/**
 * @file test_node1_pi_shield.c
 * @brief Host-Native SIL Test for Node 1 (Pi Shield) Application Logic.
 * @organization Purdue ROV
 */

#include "app.h"
#include "mocks/mock_bme280.h"
#include "mocks/mock_bsp.h"
#include "mocks/mock_can.h"
#include "mocks/mock_ina237.h"
#include "mocks/mock_sensors.h"
#include "rov_can_protocol.h"
#include "rov_parameters.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

/* The BME280's primary I2C address; the driver falls back to 0x77 if 0x76 is absent. */
#define BME280_TEST_ADDR 0x76u

/*
 * Place the BME280 at an engineering reading.
 *
 * This used to be mock_sensors_set_bme280(), which injected finished hPa / %RH /
 * C values straight into the driver through a test-only hook. The hook is gone:
 * the driver now reads a real I2C register file, so a test has to put the
 * *sensor* at a reading rather than the driver at a value. Going through the
 * device model is the point -- it means these leak-threshold tests exercise the
 * same init, the same register reads and the same compensation the firmware
 * runs, instead of bypassing all three.
 */
static void set_bme280_reading(float pressure_hpa, float humidity_pct, float temp_c) {
    mock_bme280_set_reading(BME280_TEST_ADDR, pressure_hpa, humidity_pct, temp_c);
}

static void setup(void) {
    mock_bsp_reset();
    mock_can_reset();
    mock_sensors_reset();

    /*
     * Put the sensor on the bus with a plausible trimming, then park it at the
     * nominal enclosure conditions. Without this the driver's probe for the
     * chip id fails, bme280_init() returns an error, and every assertion below
     * would be reading the zeroed struct instead of a measurement.
     */
    mock_bme280_present(BME280_TEST_ADDR);
    set_bme280_reading(1013.25f, 35.0f, 24.0f);

    mock_can_set_current_node(ROV_NODE_PI_SHIELD);
}

void test_node1_nominal_telemetry(void) {
    setup();

    set_bme280_reading(1013.25f, 42.0f, 26.5f);

    mock_ina237_set_reading(0x40u, 5.21f, 1.35f, 0.001f);

    node1_app_init();

    /*
     * Step before 100 ms interval:
     * no telemetry should have been sent yet.
     */
    node1_app_step();

    assert(mock_can_get_tx_count() == 0);

    /*
     * Advance 100 ms to trigger the 10 Hz telemetry path.
     */
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_can_get_tx_count() == 1);

    uint32_t tx_id = 0;
    uint8_t data[64];
    uint8_t len = 0;

    assert(mock_can_get_last_tx(&tx_id, data, &len));

    assert(tx_id == ROV_CAN_ID_ENV_TELEMETRY);

    rov_env_telemetry_t env;

    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);

    assert(env.pressure_hpa > 1013.0f && env.pressure_hpa < 1014.0f);

    assert(env.humidity_pct > 41.0f && env.humidity_pct < 43.0f);

    assert(env.leak_flags == 0);

    /*
     * The INA237 at 0x40 was placed at 5.21 V / 1.35 A. 5.21 V quantizes to
     * 1667 bus counts at 3.125 mV each -> 5209 mV; 1.35 A through 0.001 ohm is
     * exactly 270 shunt counts at 5 uV each -> 1350 mA.
     */
    assert(env.rail_voltage_mv >= 5208u && env.rail_voltage_mv <= 5210u);
    assert(env.rail_current_ma == 1350u);

    assert(mock_bsp_get_led_toggle_count() >= 1);

    assert(!mock_bsp_is_emergency_brake_tripped());

    printf("[PASS] test_node1_nominal_telemetry\n");
}

void test_node1_vacuum_loss_leak_trigger(void) {
    setup();

    /*
     * Start with a sealed enclosure pulled to
     * 750 hPa vacuum.
     */
    set_bme280_reading(750.0f, 30.0f, 22.0f);

    node1_app_init();

    /*
     * Establish baseline.
     */
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(!mock_bsp_is_emergency_brake_tripped());

    /*
     * Simulate vacuum loss:
     * pressure rises by 25 hPa.
     */
    set_bme280_reading(775.0f, 30.0f, 22.0f);

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    /*
     * Emergency break should have fired and
     * the local hardware brake should be tripped.
     */
    assert(mock_bsp_is_emergency_brake_tripped());

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Environmental leak = bit 0.
     */
    assert(alert_data[2] == 0x01);

    assert(alert_data[3] == 0x00);
    assert(alert_data[4] == 0x00);
    assert(alert_data[5] == 0x00);
    assert(alert_data[6] == 0x00);
    assert(alert_data[7] == 0x00);

    printf("[PASS] test_node1_vacuum_loss_leak_trigger\n");
}

void test_node1_humidity_spike_leak_trigger(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);

    node1_app_init();

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(!mock_bsp_is_emergency_brake_tripped());

    /*
     * Spike humidity to 85%.
     * Threshold is 80%.
     */
    set_bme280_reading(1013.25f, 85.0f, 24.0f);

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_bsp_is_emergency_brake_tripped());

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Environmental leak = bit 0.
     */
    assert(alert_data[2] == 0x01);

    printf("[PASS] test_node1_humidity_spike_leak_trigger\n");
}

void test_node1_floor_probe_leak_polling_backup(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);

    node1_app_init();

    /*
     * Establish nominal environmental telemetry.
     */
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(!mock_bsp_is_emergency_brake_tripped());

    /*
     * Simulate water on floor probe 0 without invoking
     * the EXTI handler.
     *
     * The 10 Hz application polling path must still
     * detect the leak as a redundant backup.
     */
    mock_bsp_set_leak_probe(0, true);

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_bsp_is_emergency_brake_tripped());

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Probe 0 = bit 1.
     */
    assert(alert_data[2] == 0x02);

    printf("[PASS] test_node1_floor_probe_leak_polling_backup\n");
}

void test_node1_floor_probe0_irq_emergency(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);

    node1_app_init();

    /*
     * Water appears on physical floor probe 0.
     */
    mock_bsp_set_leak_probe(0, true);

    /*
     * Simulate the EXTI callback immediately.
     *
     * Notice that time is NOT advanced by 100 ms.
     * The emergency must occur independently of the
     * periodic telemetry loop.
     */
    node1_leak_irq_handler();
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0);
    node1_app_step();

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Probe 0 = bit 1 = 0x02.
     */
    assert(alert_data[2] == 0x02);

    assert(alert_data[3] == 0x00);
    assert(alert_data[4] == 0x00);
    assert(alert_data[5] == 0x00);
    assert(alert_data[6] == 0x00);
    assert(alert_data[7] == 0x00);

    printf("[PASS] test_node1_floor_probe0_irq_emergency\n");
}

void test_node1_floor_probe1_irq_emergency(void) {
    setup();

    node1_app_init();

    /*
     * Water appears on physical floor probe 1.
     */
    mock_bsp_set_leak_probe(1, true);

    node1_leak_irq_handler();
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0);
    node1_app_step();

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Probe 1 = bit 2 = 0x04.
     */
    assert(alert_data[2] == 0x04);

    printf("[PASS] test_node1_floor_probe1_irq_emergency\n");
}

void test_node1_both_floor_probes_irq_emergency(void) {
    setup();

    node1_app_init();

    /*
     * Water detected by both floor probes.
     */
    mock_bsp_set_leak_probe(0, true);

    mock_bsp_set_leak_probe(1, true);

    node1_leak_irq_handler();
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0);
    node1_app_step();

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    uint8_t alert_data[64];
    uint8_t alert_len = 0;

    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, alert_data, &alert_len));

    assert(alert_len == 8);

    assert(alert_data[0] == 0xAA);
    assert(alert_data[1] == 0x55);

    /*
     * Probe 0 = 0x02
     * Probe 1 = 0x04
     *
     * Both = 0x06.
     */
    assert(alert_data[2] == 0x06);

    printf("[PASS] test_node1_both_floor_probes_irq_emergency\n");
}

void test_node1_irq_emergency_is_latched(void) {
    setup();

    node1_app_init();

    mock_bsp_set_leak_probe(0, true);

    /*
     * Simulate multiple interrupt callbacks caused by
     * noise/bouncing around the first wet transition.
     */
    node1_leak_irq_handler();
    node1_leak_irq_handler();
    node1_leak_irq_handler();

    mock_bsp_set_leak_probe(0, false);
    mock_can_set_tx_fail(true);
    node1_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0);
    mock_can_set_tx_fail(false);
    node1_app_step();
    uint8_t data[64], len;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, data, &len));
    assert(len == 8U && data[2] == 0x02U);
    mock_bsp_set_leak_probe(0, true);

    /*
     * Only one emergency frame should be transmitted.
     */
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    /*
     * Advance into the normal polling interval.
     *
     * The probe is still wet, but the polling backup
     * must not flood additional 0x001 frames.
     */
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1);

    printf("[PASS] test_node1_irq_emergency_is_latched\n");
}

void test_node1_rail_zero_when_absent(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);
    /* Leave the INA237 absent. Its writes must fail even though the BME280 responds. */

    node1_app_init();

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    uint32_t tx_id = 0;
    uint8_t data[64];
    uint8_t len = 0;

    assert(mock_can_get_last_tx(&tx_id, data, &len));
    assert(tx_id == ROV_CAN_ID_ENV_TELEMETRY);

    rov_env_telemetry_t env;

    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);
    assert(env.rail_voltage_mv == 0u);
    assert(env.rail_current_ma == 0u);

    printf("[PASS] test_node1_rail_zero_when_absent\n");
}

void test_node1_rail_saturates(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);
    /*
     * 100 A exceeds the signed CURRENT register range at 0.5 mA/LSB, so the
     * mock clamps the raw device result to INT16_MAX before publication.
     */
    mock_ina237_set_reading(0x40u, 5.0f, 100.0f, 0.001f);

    node1_app_init();

    mock_bsp_advance_time_ms(100);
    node1_app_step();

    uint32_t tx_id = 0;
    uint8_t data[64];
    uint8_t len = 0;

    assert(mock_can_get_last_tx(&tx_id, data, &len));
    assert(tx_id == ROV_CAN_ID_ENV_TELEMETRY);

    rov_env_telemetry_t env;

    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);
    assert(env.rail_voltage_mv == 5000u);
    assert(env.rail_current_ma == 16384u);

    printf("[PASS] test_node1_rail_saturates\n");
}

/*
 * A failed rail read must publish 0, not the last good value. This is the
 * branch a stale-value regression would break: the service returns an error
 * and leaves the caller's outputs untouched, and the app gates on that status.
 * The absent-device case cannot cover it, because an absent mock device still
 * answers with zeros and the read succeeds.
 */
void test_node1_rail_zero_on_fault(void) {
    setup();

    set_bme280_reading(1013.25f, 35.0f, 24.0f);
    mock_ina237_set_reading(0x40u, 5.2f, 1.5f, 0.001f);

    node1_app_init();

    uint32_t tx_id = 0;
    uint8_t data[64];
    uint8_t len = 0;
    rov_env_telemetry_t env;

    /* The first frame carries the live rail, so the fault below is a change. */
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_can_get_last_tx(&tx_id, data, &len));
    assert(tx_id == ROV_CAN_ID_ENV_TELEMETRY);
    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);
    assert(env.rail_voltage_mv != 0u);
    assert(env.rail_current_ma != 0u);

    /* Bus fault: the next frame must zero the rail rather than repeat it. */
    mock_bsp_i2c_set_fault(ROV_TIMEOUT);
    mock_bsp_advance_time_ms(100);
    node1_app_step();

    assert(mock_can_get_last_tx(&tx_id, data, &len));
    assert(tx_id == ROV_CAN_ID_ENV_TELEMETRY);
    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);
    assert(env.rail_voltage_mv == 0u);
    assert(env.rail_current_ma == 0u);

    mock_bsp_reset();
    printf("[PASS] test_node1_rail_zero_on_fault\n");
}

static void test_leak_during_bus_off(void) {
    setup();
    node1_app_init();
    mock_can_set_bus_off(true);
    mock_bsp_set_leak_probe(0, true);
    node1_leak_irq_handler();
    node1_app_step();
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0U);

    mock_bsp_set_leak_probe(0, false);
    mock_bsp_advance_time_ms(1000U);
    node1_app_step();
    assert(!can_is_bus_off());
    node1_app_step();
    node1_app_step();
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1U);
    uint8_t data[64], len;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, data, &len));
    assert(len == 8U && data[2] == 0x02U);
    assert(mock_bsp_is_emergency_brake_tripped());
}

/* Run Node 1 with its real 10 Hz sensor and CAN path, using the virtual clock. */
static rov_env_telemetry_t sample_enclosure(unsigned ticks) {
    for (unsigned i = 0; i < ticks; ++i) {
        mock_bsp_advance_time_ms(100U);
        node1_app_step();
    }
    uint8_t data[64], len;
    rov_env_telemetry_t env = {0};
    assert(mock_can_find_latest_tx(ROV_CAN_ID_ENV_TELEMETRY, data, &len));
    assert(len == 20U);
    assert(rov_can_unpack_env_telemetry(data, len, &env) == ROV_OK);
    return env;
}

static void test_later_probe_events_survive_without_repeating_the_alert(void) {
    for (uint8_t first = 0U; first < 2U; ++first) {
        setup();
        node1_app_init();
        mock_bsp_set_leak_probe(first, true);
        node1_leak_irq_handler();
        mock_bsp_set_leak_probe(first, false);
        node1_app_step();
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1U);

        /* The other probe dries before the next telemetry sample. */
        uint8_t second = 1U - first;
        mock_bsp_set_leak_probe(second, true);
        node1_leak_irq_handler();
        node1_leak_irq_handler();
        mock_bsp_set_leak_probe(second, false);
        node1_app_step();
        assert(sample_enclosure(1).leak_flags == 0x06U);
        assert(sample_enclosure(1).leak_flags == 0x06U);
        set_bme280_reading(1013.25f, 85.0f, 24.0f);
        assert(sample_enclosure(1).leak_flags == 0x07U);
        set_bme280_reading(1013.25f, 35.0f, 24.0f);
        assert(sample_enclosure(1).leak_flags == 0x07U);
        assert(mock_bsp_is_emergency_brake_tripped());
        assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1U);

        node1_app_init();
        assert(sample_enclosure(1).leak_flags == 0U);
    }
}

static void test_polling_accumulates_leaks_during_a_failed_alert(void) {
    setup();
    node1_app_init();
    mock_can_set_tx_fail(true);
    for (uint8_t probe = 0U; probe < 2U; ++probe) {
        mock_bsp_set_leak_probe(probe, true);
        mock_bsp_advance_time_ms(100U);
        node1_app_step();
        mock_bsp_set_leak_probe(probe, false);
    }
    assert(mock_bsp_is_emergency_brake_tripped());
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 0U);
    mock_can_set_tx_fail(false);
    node1_app_step();
    uint8_t data[64], len;
    assert(mock_can_find_latest_tx(ROV_CAN_ID_EMERGENCY_BREAK, data, &len));
    assert(len == 8U && data[2] == 0x06U);
    assert(sample_enclosure(2).leak_flags == 0x06U);
    assert(mock_can_count_tx_by_id(ROV_CAN_ID_EMERGENCY_BREAK) == 1U);
}

static void start_vacuum_test(void) {
    setup();
    node1_app_init();
    mock_bsp_set_time_ms(UINT32_MAX - 5000U);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_ATMOSPHERIC);
    set_bme280_reading(850.0f, 35.0f, 24.0f);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_PUMPING);
    assert(sample_enclosure(149).vacuum_state == ROV_VAC_PUMPING);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_TESTING);
}

static void test_enclosure_hold_and_microleak(void) {
    setup();
    node1_app_init();
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_ATMOSPHERIC);
    set_bme280_reading(850.0f, 35.0f, 24.0f);
    assert(sample_enclosure(141).vacuum_state == ROV_VAC_PUMPING);
    set_bme280_reading(849.5f, 35.0f, 24.0f);
    assert(sample_enclosure(10).vacuum_state == ROV_VAC_PUMPING);
    assert(sample_enclosure(149).vacuum_state == ROV_VAC_PUMPING);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_TESTING);

    start_vacuum_test();
    set_bme280_reading(850.2f, 35.0f, 24.0f); /* 120 Pa/min in the first window. */
    assert(sample_enclosure(5999).vacuum_state == ROV_VAC_TESTING);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_PASSED);
    assert(!mock_bsp_is_emergency_brake_tripped());
    set_bme280_reading(850.6f, 35.0f, 24.0f);
    assert(sample_enclosure(100).vacuum_state == ROV_VAC_FAILED);

    start_vacuum_test();
    set_bme280_reading(850.4f, 35.0f, 24.0f); /* 40 Pa in 10 s = 240 Pa/min. */
    assert(sample_enclosure(99).vacuum_state == ROV_VAC_TESTING);
    rov_env_telemetry_t env = sample_enclosure(1);
    assert(env.vacuum_state == ROV_VAC_FAILED);
    assert(env.leak_flags == 0);
    assert(!mock_bsp_is_emergency_brake_tripped());

    start_vacuum_test();
    mock_bsp_i2c_set_present(BME280_TEST_ADDR, false);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_FAILED);
    mock_bsp_i2c_set_present(BME280_TEST_ADDR, true);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_FAILED);

    start_vacuum_test();
    mock_bsp_advance_time_ms(600000U);
    assert(sample_enclosure(1).vacuum_state == ROV_VAC_FAILED);
}

static void test_rapid_humidity_rise_window(void) {
    for (unsigned elapsed = 600U; elapsed <= 601U; elapsed++) {
        setup();
        node1_app_init();
        mock_bsp_set_time_ms(UINT32_MAX - 1000U);
        sample_enclosure(1);
        set_bme280_reading(1013.25f, 42.0f, 24.0f);
        sample_enclosure(elapsed - 1U);
        set_bme280_reading(1013.25f, 52.0f, 24.0f);
        rov_env_telemetry_t env = sample_enclosure(1);
        assert((env.leak_flags == 1U) == (elapsed == 600U));
        assert(mock_bsp_is_emergency_brake_tripped() == (elapsed == 600U));
    }
}

int main(void) {
    test_later_probe_events_survive_without_repeating_the_alert();
    test_polling_accumulates_leaks_during_a_failed_alert();
    test_enclosure_hold_and_microleak();
    test_rapid_humidity_rise_window();
    test_leak_during_bus_off();
    printf("Running Node 1 (Pi Shield) SIL Unit Tests...\n");

    test_node1_nominal_telemetry();
    test_node1_rail_zero_when_absent();
    test_node1_rail_saturates();
    test_node1_rail_zero_on_fault();

    test_node1_vacuum_loss_leak_trigger();

    test_node1_humidity_spike_leak_trigger();

    test_node1_floor_probe_leak_polling_backup();

    test_node1_floor_probe0_irq_emergency();

    test_node1_floor_probe1_irq_emergency();

    test_node1_both_floor_probes_irq_emergency();

    test_node1_irq_emergency_is_latched();

    printf("All Node 1 SIL Tests Passed Successfully!\n");

    return 0;
}
